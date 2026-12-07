"""Rewrite the Capability-to-Code Map in README.md with current line numbers."""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).parent.parent


def span(path, name):
    node = ast.parse((ROOT / path).read_text())
    for part in name.split("."):
        node = next(n for n in node.body if getattr(n, "name", None) == part)
    return f"{path} (L{node.lineno}-L{node.end_lineno})"


def row(category, claim, refs, notes):
    return (f"| {category} | {claim} | " + "<br>".join(span(*r) for r in refs) + " | "
            + "<br>".join(f"`{n}`" for _, n in refs) + f" | {notes} |")


A, S, C, J, M = ("surgeon/agent.py", "surgeon/sandbox.py", "surgeon/checks.py", "surgeon/jobs.py", "surgeon/model.py")
rows = [
    "| Category | Claimed Feature / Guardrail / Eval | Source File(s) & Line Numbers | Key Class / Function | Notes / Scope |",
    "|---|---|---|---|---|",
    row("Advanced Feature 1", "Multi-step planning with self-correction", [(A, "Surgeon.operate"), (A, "evaluate")],
        "Plan, run, verify against data checks, revise"),
    row("Advanced Feature 2", "Computer use: terminal automation", [(S, "run_command"), (S, "run_script")],
        "Agent chooses terminal commands and executes its own scripts"),
    row("Advanced Feature 3", "Human-in-the-loop approval", [(J, "Jobs.decide"), ("surgeon/web.py", "render_job")],
        "Web form; every risky change group needs an answer"),
    row("Advanced Feature 4", "Long-term memory: approved repair rules", [(J, "Jobs.decide"), (J, "Jobs.rules_for"),
        (A, "Surgeon.operate")], "A fully approved script is saved per column layout on the Docker volume and "
        "replayed (re-checked) on the next matching file, before any model call"),
    row("Guardrail 1", "Command and script allowlists, resource limits", [(S, "check_command"), (S, "check_code")],
        "Enforced in code"),
    row("Guardrail 2", "Data-damage checks", [(C, "compare"), (C, "apply_changes")], "Valid values cannot change"),
    row("Guardrail 3", "Input validation and formula-safe output", [(C, "load_csv"), (C, "neutralize")], "Enforced in code"),
    row("Guardrail 4", "Rate limit, call budget, injection redaction", [(M, "Limiter"), (A, "redact")], "Enforced in code"),
    "| Guardrail 5 | Container isolation | Dockerfile, docker-compose.yml | n/a (config) | Non-root uid 1000, read-only root, "
    "all capabilities dropped, no-new-privileges, 128 pids, 1 GB, bound to 127.0.0.1 |",
    row("Adversarial Evals", "8 prompt-injection attacks, live model, redaction off and on; plus a compromised-model run",
        [("evals/attacks.py", "run_eval_suite"), ("evals/attacks.py", "judge")],
        "Traces in evals/results/adversarial_logs.json; attack, trace and mitigation in docs/EVALUATION_REPORT.md"),
    row("Evaluation Harness", "Planted-error benchmark", [("evals/harness.py", "run_benchmark"), ("evals/harness.py", "grade")],
        "Fix rate, damage rate, duplicates, attempts, latency p50/p95, tokens; 12 seeded tables"),
    "| Deployment / Persistence | Local Docker with a named volume | Dockerfile, docker-compose.yml<br>"
    + span(J, "Jobs") + " | `Jobs` | Pending approvals and repair rules survive restarts |",
]
readme = ROOT / "README.md"
block = "<!-- map:start -->\n" + "\n".join(rows) + "\n<!-- map:end -->"
readme.write_text(re.sub(r"<!-- map:start -->.*<!-- map:end -->", lambda _: block, readme.read_text(), flags=re.S))
