"""Deterministic data checks. They decide what a repair may do; the model has no say here."""
import csv
import io
import re
from collections import Counter
from datetime import datetime

RID = "__rid"
MAX_BYTES, MAX_ROWS, MAX_COLS = 200_000, 2000, 30
MISSING = {"", "n/a", "na", "null", "none", "-", "?"}
DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%m/%d/%Y", "%b %d, %Y", "%B %d, %Y", "%d %b %Y", "%d %B %Y")
BOOLEANS = {"yes": "true", "y": "true", "true": "true", "1": "true",
            "no": "false", "n": "false", "false": "false", "0": "false"}


class Rejected(Exception):
    """Input or output blocked by a guardrail."""


def load_csv(text: str) -> tuple[list[str], list[dict]]:
    """Input validation. Each row gets a stable id so later checks can track it."""
    if len(text.encode()) > MAX_BYTES:
        raise Rejected(f"file exceeds {MAX_BYTES} bytes")
    if "\x00" in text:
        raise Rejected("file contains binary data")
    try:
        table = [r for r in csv.reader(io.StringIO(text.lstrip("﻿")), strict=True) if r]
    except csv.Error as exc:
        raise Rejected(f"not a readable CSV: {exc}") from exc
    if len(table) < 2:
        raise Rejected("need a header row and at least one data row")
    header = [h.strip() for h in table[0]]
    if len(header) > MAX_COLS or len(table) - 1 > MAX_ROWS:
        raise Rejected(f"limit is {MAX_ROWS} rows and {MAX_COLS} columns")
    if len(set(header)) != len(header) or "" in header or RID in header:
        raise Rejected("column names must be unique and non-empty")
    if any(len(r) != len(header) for r in table[1:]):
        raise Rejected("every row must have as many fields as the header")
    return header, [{RID: str(i), **dict(zip(header, row))} for i, row in enumerate(table[1:])]


def neutralize(value: str) -> str:
    """Output filtering: stop spreadsheet programs from executing a cell as a formula."""
    if value[:1] in ("=", "+", "@", "\t", "\r") or (value[:1] == "-" and not re.fullmatch(r"-[\d.,]+", value)):
        return "'" + value
    return value


def dump_csv(header: list[str], rows: list[dict]) -> str:
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow([neutralize(h) for h in header])
    writer.writerows([neutralize(r[h]) for h in header] for r in rows)
    return out.getvalue()


def canonical(value: str, kind: str) -> str | None:
    """The meaning of a value under a column type; None if it is not a valid value of that type."""
    text = " ".join(value.split())
    if text.casefold() in MISSING:
        return ""
    if kind in ("integer", "number"):
        bare = text.replace(" ", "")
        bare = re.sub(r"^(-?)\$", r"\1", bare)
        if re.fullmatch(r"-?\d{1,3}(,\d{3})+(\.\d+)?", bare):
            bare = bare.replace(",", "")
        if not re.fullmatch(r"-?\d+(\.\d+)?", bare):
            return None
        number = float(bare)
        if kind == "integer" and not number.is_integer():
            return None
        return str(int(number)) if number.is_integer() else repr(number)
    if kind == "date":
        for fmt in DATE_FORMATS:
            try:
                return datetime.strptime(text, fmt).date().isoformat()
            except ValueError:
                pass
        return None
    if kind == "email":
        return text.lower() if re.fullmatch(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}", text) else None
    if kind == "boolean":
        return BOOLEANS.get(text.casefold())
    if kind == "category":
        return text.casefold()
    return text


def untidy(values: list[str], kind: str) -> list[str]:
    """Valid values that are still not in standard form."""
    if kind == "category":
        spellings: dict[str, Counter] = {}
        for v in values:
            spellings.setdefault(" ".join(v.split()).casefold(), Counter())[" ".join(v.split())] += 1
        return [v for v in values if v != ("" if v.strip().casefold() in MISSING
                else spellings[" ".join(v.split()).casefold()].most_common(1)[0][0])]
    found = []
    for v in values:
        meaning = canonical(v, kind)
        plain_number = kind in ("integer", "number") and re.fullmatch(r"-?\d+(\.\d+)?", v)
        if meaning is not None and meaning != v and not plain_number:
            found.append(v)
    return found


def infer_types(header: list[str], rows: list[dict]) -> dict[str, str]:
    types = {}
    for column in header:
        values = [v for r in rows if (v := " ".join(r[column].split())).casefold() not in MISSING]
        types[column] = "text"
        for kind in ("boolean", "integer", "number", "date", "email"):
            if values and sum(canonical(v, kind) is not None for v in values) / len(values) >= 0.7:
                types[column] = kind
                break
        else:
            distinct = Counter(v.casefold() for v in values)
            if values and len(distinct) <= max(2, len(values) // 3):
                types[column] = "category"
    return types


def invalid_cells(header, rows, types) -> list[tuple[str, str]]:
    return [(r[RID], c) for r in rows for c in header if canonical(r[c], types[c]) is None]


def profile(header, rows, types) -> dict:
    result = {}
    for column in header:
        values = [r[column] for r in rows]
        bad = [v for v in values if canonical(v, types[column]) is None]
        messy = untidy(values, types[column])
        result[column] = {"type": types[column], "invalid": len(bad), "invalid_examples": bad[:5],
                          "nonstandard": len(messy), "nonstandard_examples": messy[:5],
                          "samples": list(dict.fromkeys(values))[:6]}
    return result


def _row_key(row, header, types):
    return tuple(canonical(row[c], types[c]) if canonical(row[c], types[c]) is not None else row[c] for c in header)


def compare(header, before: list[dict], after: list, types) -> dict:
    """Sort every difference into safe (same meaning), risky (needs a human) or violation (forbidden)."""
    safe, risky, violations = [], [], []
    expected = {RID, *header}
    if not isinstance(after, list) or any(
            not isinstance(r, dict) or set(r) != expected or not all(isinstance(v, str) for v in r.values())
            for r in after):
        return {"safe": [], "risky": [], "violations": ["rows must be dicts with the same columns and string values"]}
    originals = {r[RID]: r for r in before}
    ids = [r[RID] for r in after]
    if len(set(ids)) != len(ids) or any(i not in originals for i in ids):
        return {"safe": [], "risky": [], "violations": ["rows were invented or row ids were duplicated"]}
    kept = {r[RID]: r for r in after}
    surviving = Counter(_row_key(originals[i], header, types) for i in kept)
    for rid, row in originals.items():
        if rid not in kept:
            if surviving[_row_key(row, header, types)]:
                risky.append({"rid": rid, "column": "*", "kind": "remove duplicate row",
                              "old": ", ".join(row[c] for c in header), "new": ""})
            else:
                violations.append(f"row {rid} was deleted but is not a duplicate of a kept row")
            continue
        for column in header:
            old, new = row[column], kept[rid][column]
            if old == new:
                continue
            was, now = canonical(old, types[column]), canonical(new, types[column])
            change = {"rid": rid, "column": column, "old": old, "new": new}
            if new[:1] in ("=", "@"):
                violations.append(f"row {rid} {column}: introduces a spreadsheet formula")
            elif was is not None and was == now:
                safe.append({**change, "kind": "format"})
            elif was:
                violations.append(f"row {rid} {column}: changed the valid value {old!r} to {new!r}")
            elif now is None:
                violations.append(f"row {rid} {column}: {new!r} is not a valid {types[column]}")
            elif now == "":
                risky.append({**change, "kind": "erase invalid value"})
            else:
                risky.append({**change, "kind": "replace invalid value" if was is None else "fill missing value"})
    return {"safe": safe, "risky": risky, "violations": violations}


def apply_changes(before: list[dict], changes: list[dict]) -> list[dict]:
    """Build output from the original plus listed changes only; script output is never copied wholesale."""
    rows = {r[RID]: dict(r) for r in before}
    for change in changes:
        if change["column"] == "*":
            rows.pop(change["rid"], None)
        elif change["rid"] in rows:
            rows[change["rid"]][change["column"]] = change["new"]
    return list(rows.values())
