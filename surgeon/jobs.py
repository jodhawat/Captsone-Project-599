"""Job records on disk: pending approvals and saved repair rules survive a restart."""
import hashlib
import json
import os
import re
import threading
import uuid
from pathlib import Path

from . import checks
from .agent import Surgeon


class Jobs:
    def __init__(self, root: Path, make_surgeon):
        self.root, self.make_surgeon = Path(root), make_surgeon
        (self.root / "jobs").mkdir(parents=True, exist_ok=True)
        (self.root / "rules").mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()

    def _path(self, job_id: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{12}", job_id):
            raise checks.Rejected("unknown job")
        return self.root / "jobs" / f"{job_id}.json"

    @staticmethod
    def _write(path: Path, value) -> None:
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(value, indent=1), encoding="utf-8")
        os.replace(temporary, path)  # a crash never leaves a half-written record

    def load(self, job_id: str) -> dict:
        path = self._path(job_id)
        if not path.exists():
            raise checks.Rejected("unknown job")
        return json.loads(path.read_text(encoding="utf-8"))

    def listing(self) -> list[dict]:
        records = [json.loads(p.read_text(encoding="utf-8")) for p in (self.root / "jobs").glob("*.json")]
        return sorted(records, key=lambda j: j["order"], reverse=True)

    def create(self, name: str, text: str) -> str:
        checks.load_csv(text)  # reject bad input before storing it
        job_id = uuid.uuid4().hex[:12]
        order = len(list((self.root / "jobs").glob("*.json")))
        self._write(self._path(job_id), {"id": job_id, "name": name[:80], "status": "queued",
                                         "input": text, "order": order})
        return job_id

    def _rule_path(self, header) -> Path:
        return self.root / "rules" / (hashlib.sha256(json.dumps(header).encode()).hexdigest()[:16] + ".json")

    def rules_for(self, header) -> list[str]:
        path = self._rule_path(header)
        return json.loads(path.read_text()) if path.exists() else []

    def run(self, job_id: str) -> dict:
        job = self.load(job_id)
        if job["status"] in ("awaiting approval", "done"):
            return job
        self._write(self._path(job_id), {**job, "status": "working"})
        try:
            header, _ = checks.load_csv(job["input"])
            report = self.make_surgeon().operate(job["input"], self.rules_for(header))
        except Exception as exc:
            job.update(status="failed", error=str(exc)[:500])
        else:
            job.update(status="awaiting approval", report=report)
        self._write(self._path(job_id), job)
        if job["status"] == "awaiting approval" and not job["report"]["groups"]:
            return self.decide(job_id, {})
        return job

    def decide(self, job_id: str, decisions: dict[str, str]) -> dict:
        """Human approval. Every risky group needs an explicit answer before any output exists."""
        with self.lock:
            job = self.load(job_id)
            if job["status"] != "awaiting approval":
                raise checks.Rejected("this job is not waiting for approval")
            report = job["report"]
            if set(decisions) != {g["id"] for g in report["groups"]} or \
                    any(v not in ("approve", "reject") for v in decisions.values()):
                raise checks.Rejected("answer approve or reject for every change group")
            approved = [c for g in report["groups"] if decisions[g["id"]] == "approve" for c in g["changes"]]
            rows = checks.apply_changes(report["rows"], report["safe"] + approved)
            final = checks.compare(report["header"], report["rows"], rows, report["types"])
            if final["violations"]:
                raise checks.Rejected("final check failed: " + final["violations"][0])
            job.update(status="done", decisions=decisions, output=checks.dump_csv(report["header"], rows))
            if report["solved"] and not report["from_rule"] and report["code"] \
                    and all(v == "approve" for v in decisions.values()):
                saved = self.rules_for(report["header"])
                self._write(self._rule_path(report["header"]), [report["code"], *saved][:3])
            self._write(self._path(job_id), job)
            return job


def default_surgeon():
    from .model import Model
    return Surgeon(Model())
