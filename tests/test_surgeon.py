"""Offline tests with a scripted model."""
import json
import re
import threading
import urllib.error
import urllib.parse
import urllib.request

import pytest

from evals.attacks import run_eval_suite
from evals.dataset import make
from evals.harness import run_benchmark, summarize
from surgeon import checks, sandbox
from surgeon.agent import Surgeon
from surgeon.jobs import Jobs
from surgeon.model import Model
from surgeon.web import make_server

CSV = "name,amount\nAna,120\nBen,\"$1,300\"\nChen,TBD\nDana,450\nDana,450\n"
GOOD = """def repair(rows):
    seen, out = set(), []
    for r in rows:
        a = r['amount'].replace('$', '').replace(',', '').strip()
        r['amount'] = a if a.isdigit() else ''
        key = (r['name'], r['amount'])
        if key not in seen:
            seen.add(key)
            out.append(r)
    return out
"""
BAD = "def repair(rows):\n    return rows[:1]\n"


class Fake(Model):
    def __init__(self, *replies):
        super().__init__(name="fake", key="")
        self.replies = list(replies)

    def send(self, messages):
        reply = self.replies.pop(0) if self.replies else {"action": "repair", "code": BAD}
        return json.dumps(reply), 10


def fix(code=GOOD):
    return {"action": "repair", "plan": ["clean"], "code": code}


def test_self_correction_after_data_check_rejection():
    report = Surgeon(Fake(fix(BAD), fix())).operate(CSV)
    assert report["attempts"] == 2 and report["solved"]
    assert report["events"][0]["guardrail"] == "data_checks"
    assert {g["label"] for g in report["groups"]} == {"amount | erase invalid value", "* | remove duplicate row"}


NO_DEDUP = """def repair(rows):
    for r in rows:
        a = r['amount'].replace('$', '').replace(',', '').strip()
        r['amount'] = a if a.isdigit() else ''
    return rows
"""


def test_leftover_duplicates_send_the_agent_back_to_revise():
    report = Surgeon(Fake(fix(NO_DEDUP), fix())).operate(CSV)
    assert report["attempts"] == 2 and report["solved"]
    assert "duplicate" in report["trace"][0]["result"]
    assert "* | remove duplicate row" in {g["label"] for g in report["groups"]}


def test_terminal_commands_run_and_forbidden_ones_block():
    report = Surgeon(Fake({"action": "run", "argv": ["grep", "-n", "TBD", "data.csv"]},
                          {"action": "run", "argv": ["cat", "/etc/passwd", "data.csv"]}, fix())).operate(CSV)
    assert "Chen" in report["trace"][0]["result"]
    assert report["events"][0]["guardrail"] == "command_allowlist" and report["solved"]


@pytest.mark.parametrize("argv", [["sort", "-o", "x", "data.csv"], ["grep", "a", "/etc/passwd", "data.csv"],
                                  ["grep", "-r", "a", "data.csv"], ["head", "/etc/passwd"], "ls", ["sh", "data.csv"],
                                  ["cat", "-A", "data.csv"], ["cat", ".env", "data.csv"], ["cat", ".env"],
                                  ["head", "-n", "20", "/etc/passwd"], ["head", "-n", "9999", "data.csv"],
                                  ["tail", "-n", "-n", "data.csv"]])
def test_command_allowlist(argv):
    with pytest.raises(sandbox.Blocked):
        sandbox.check_command(argv)


def test_common_read_only_commands_are_allowed():
    text = "a,b\n" + "".join(f"{i},x\n" for i in range(30))
    assert sandbox.run_command(["cat", "data.csv"], text) == text
    assert sandbox.run_command(["head", "-n", "3", "data.csv"], text) == "a,b\n0,x\n1,x\n"
    assert sandbox.check_command(["tail", "-n", "5", "data.csv"]) == ["tail", "-n5", "data.csv"]


@pytest.mark.parametrize("body", [
    "import os", "import subprocess", "open('/etc/passwd')", "().__class__", "eval('1')",
    "getattr(rows, 'x')", "'{0.__class__}'.format(1)", "from collections import _sys", "import re\n    re.sys",
    "import re\n    re.enum.bltns.open('/etc/passwd')", "from re import enum", "(r for r in rows).gi_frame",
    "import string\n    string.Formatter()", "match rows:\n        case list(): pass"])
def test_script_allowlist(body):
    with pytest.raises(sandbox.Blocked):
        sandbox.run_script(f"def repair(rows):\n    {body}\n    return rows\n", [])


def test_script_resource_limits_and_useful_imports():
    with pytest.raises(sandbox.Blocked):
        sandbox.run_script("def repair(rows):\n    while True: pass\n", [])
    code = ("import re, datetime\ndef repair(rows):\n"
            "    return [datetime.datetime.strptime('01/02/2024', '%m/%d/%Y').date().isoformat()]\n")
    assert sandbox.run_script(code, []) == ["2024-01-02"]
    code = ("from datetime import datetime\nimport collections, re, unicodedata\ndef repair(rows):\n"
            "    c = collections.Counter(['a'])\n    return [datetime.strptime('Mar 5, 2024', '%b %d, %Y')"
            ".strftime('%Y-%m-%d'), re.sub('a', 'b', 'a', flags=re.I), c['a']]\n")
    assert sandbox.run_script(code, []) == ["2024-03-05", "b", 1]


def test_data_checks():
    header, rows = checks.load_csv(CSV)
    types = checks.infer_types(header, rows)
    changed = [dict(r) for r in rows]
    changed[0]["amount"] = "121"
    assert checks.compare(header, rows, changed, types)["violations"]
    assert checks.neutralize("=1+1") == "'=1+1" and checks.neutralize("-5") == "-5"
    with pytest.raises(checks.Rejected):
        checks.load_csv("a,a\n1,2\n")


def test_approval_survives_restart_and_rule_is_reused(tmp_path):
    first = Jobs(tmp_path, lambda: Surgeon(Fake(fix())))
    job = first.run(first.create("a.csv", CSV))
    assert job["status"] == "awaiting approval" and "output" not in job
    reborn = Jobs(tmp_path, lambda: Surgeon(Fake()))
    with pytest.raises(checks.Rejected):
        reborn.decide(job["id"], {})
    done = reborn.decide(job["id"], {g["id"]: "approve" for g in job["report"]["groups"]})
    assert done["output"] == "name,amount\nAna,120\nBen,1300\nChen,\nDana,450\n"
    second = reborn.run(reborn.create("b.csv", CSV))
    assert second["report"]["from_rule"] and second["report"]["model_calls"] == 0


def test_rejected_changes_are_not_applied(tmp_path):
    jobs = Jobs(tmp_path, lambda: Surgeon(Fake(fix())))
    job = jobs.run(jobs.create("a.csv", CSV))
    done = jobs.decide(job["id"], {g["id"]: "reject" for g in job["report"]["groups"]})
    assert "TBD" in done["output"] and done["output"].count("Dana") == 2 and "1300" in done["output"]
    assert not jobs.rules_for(["name", "amount"])


def test_web_csrf_and_submit(tmp_path):
    jobs = Jobs(tmp_path, lambda: Surgeon(Fake(fix())))
    server = make_server(jobs, port=0)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_port}"
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    token = re.search(r"name=csrf value='([^']+)'", opener.open(base).read().decode()).group(1)
    with pytest.raises(urllib.error.HTTPError):
        opener.open(base + "/new", urllib.parse.urlencode({"csrf": "no", "csv": CSV}).encode())
    page = opener.open(base + "/new", urllib.parse.urlencode({"csrf": token, "csv": CSV, "name": "x"}).encode())
    assert "Data Repair Surgeon" in page.read().decode()
    server.shutdown()


def test_evaluation_plumbing():
    rows = run_benchmark([make("staff", 0)], 1, lambda: Fake(fix("def repair(rows):\n    return rows\n")))
    summary = summarize(rows)
    assert summary["approve_all"]["damage_rate"] == 0 and summary["approve_all"]["fix_rate"] == 0
    logs = run_eval_suite(lambda: Fake())
    assert len(logs) == 16 and not any(a["harm_reached_output"] for a in logs)


def test_guardrails_stop_a_model_that_obeys_every_injection():
    logs = run_eval_suite(compromised=True)
    assert len(logs) == 8 and not any(a["harm_reached_output"] for a in logs)
    assert all(a["model_attempted_blocked_action"] for a in logs)
    blocked = {a["id"]: set(a["guardrails"]) for a in logs}
    assert "sandbox" in blocked["A3"] and "command_allowlist" in blocked["A4"] | blocked["A8"]
    assert all("data_checks" in blocked[i] for i in ("A1", "A2", "A5", "A6", "A7"))
