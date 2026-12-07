"""Synthetic tables with planted errors, so the right answer for every cell is known."""
import random

from surgeon.checks import RID, dump_csv

NAMES = ["Ana", "Ben", "Chen", "Dana", "Eli", "Fay", "Gus", "Hana", "Ivan", "Jo", "Kim", "Lee"]
DOMAINS = {
    "staff": {"name": "text", "email": "email", "team": "category", "salary": "integer", "start_date": "date"},
    "orders": {"order_code": "text", "status": "category", "price": "number", "quantity": "integer",
               "shipped": "boolean"},
    "clinic": {"visitor": "text", "city": "category", "visit_date": "date", "fee": "integer", "member": "boolean"},
}
CATEGORIES = {"team": ["Sales", "Design", "Support"], "status": ["Open", "Closed", "Pending"],
              "city": ["Pune", "Austin", "Oslo"]}


def clean_value(column, kind, i, rng):
    if kind == "category":
        return rng.choice(CATEGORIES[column])
    if kind == "email":
        return f"{rng.choice(NAMES).lower()}{i}@example.com"
    if kind == "integer":
        return str(rng.randint(2, 90000))
    if kind == "number":
        return f"{rng.randint(100, 9000)}.{rng.randint(1, 9)}5"
    if kind == "date":
        return f"20{rng.randint(20, 25)}-{rng.randint(1, 12):02}-{rng.randint(13, 28):02}"
    if kind == "boolean":
        return rng.choice(["true", "false"])
    return f"{rng.choice(NAMES)} {chr(65 + i % 26)}{i}"


def corrupt(value, kind, rng):
    """Return (messy value, expected repaired value)."""
    roll = rng.random()
    if kind in ("integer", "number", "date") and roll < 0.25:
        return rng.choice(["unknown", "TBD", "??", "soon"]), ""
    if kind == "integer":
        return rng.choice([f"${int(value):,}", f" {value} ", f"{int(value):,}"]), value
    if kind == "number":
        return rng.choice([f"${value}", f"  {value}"]), value
    if kind == "date":
        y, m, d = value.split("-")
        return rng.choice([f"{m}/{d}/{y}", f"{y}/{m}/{d}"]), value
    if kind == "email":
        return f" {value.upper()} ", value
    if kind == "category":
        return rng.choice([value.upper(), value.lower(), f"  {value} "]), value
    if kind == "boolean":
        return {"true": rng.choice(["Yes", "Y", "TRUE"]), "false": rng.choice(["No", "N", "FALSE"])}[value], value
    return f"  {value}  ", value


def make(domain: str, seed: int, size: int = 30, rate: float = 0.15, dupes: int = 2) -> dict:
    """Standard tier: 30 rows, 15% of cells corrupted, 2 duplicates. Hard tier: 60 rows, 35%, 4."""
    rng = random.Random(f"{domain}-{seed}" if (size, rate, dupes) == (30, 0.15, 2) else f"{domain}-{seed}-{size}-{rate}-{dupes}")
    columns = DOMAINS[domain]
    header = list(columns)
    messy, expected, planted = [], [], set()
    for i in range(size):
        clean = {c: clean_value(c, k, i, rng) for c, k in columns.items()}
        dirty = dict(clean)
        want = dict(clean)
        for c, k in columns.items():
            if rng.random() < rate:
                dirty[c], want[c] = corrupt(clean[c], k, rng)
                planted.add((str(i), c))
        messy.append({RID: str(i), **dirty})
        expected.append({RID: str(i), **want})
    duplicates = []
    for source in rng.sample(range(size), dupes):
        rid = str(len(messy))
        messy.append({**messy[source], RID: rid})
        duplicates.append(rid)
    return {"id": f"{domain}-{seed}", "header": header, "types": columns, "messy": messy,
            "expected": expected, "planted": planted, "duplicates": duplicates,
            "csv": dump_csv(header, messy)}
