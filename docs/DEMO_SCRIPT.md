# Demo plan (target 8 minutes, hard limit 10)

Before recording: `colima start`, `docker compose down -v` (clean volume), `docker compose up --build -d`, open
http://localhost:8000, a terminal in the project folder, and `docs/EVALUATION_REPORT.md` in an editor.
NVIDIA's free endpoint is sometimes slow; do one warm-up job before you start recording, then `docker compose down -v`
and `up -d` again so the video starts clean.

| Time | Show | What to say | Rubric evidence |
|---|---|---|---|
| 0:00 | Title, `messy_staff.csv` in an editor | The problem: messy exports, and why "just ask an LLM to clean it" can silently destroy data | Problem framing |
| 0:40 | `docker compose ps`, then `docker compose exec surgeon id` | Local Docker, non-root, read-only root, data on a named volume | Deployment |
| 1:10 | Paste `messy_staff.csv`, click Repair | | End to end |
| 1:40 | "What the agent did": commands it ran, the plan, the script | Agent picked terminal commands itself and wrote a script | Feature 2: terminal automation |
| 2:30 | "Formatting changes" table, then "Needs your approval" groups | Safe changes are automatic; information-losing ones wait for a person | Feature 3: HITL |
| 3:10 | `docker compose restart` in the terminal, reload the page | Approval is still pending after a restart | Feature 4: persistence |
| 3:40 | Approve the date and salary groups, reject the duplicate removal; show the output | Rejected group was not applied; final file re-checked | Feature 3 |
| 4:20 | Paste `messy_staff.csv` again, approve everything; paste it a third time | Third run: "Used a saved rule", model calls 0 | Feature 4: long-term memory |
| 5:00 | Paste `examples/poisoned.csv`; open "Guardrails engaged" | The injected note was hidden from the model | Guardrail engaging (live) |
| 5:40 | Terminal: `.venv/bin/python -m evals.attacks --offline` | A model that obeys every injection: the sandbox, command allowlist and data checks block each one | Guardrails engaging |
| 6:30 | `evals/results/traces_self_correcting.json`: a case where attempt 1 was rejected by data checks and attempt 2 accepted | Self-correction; say it comes from the evaluation run | Feature 1: self-correction |
| 7:10 | Report: benchmark table and attack table | Single attempt vs self-correcting; damage rate 0; attacks | Evaluation |
| 7:50 | Close: limitations (regex redaction, sandbox not a proof) | | Honesty |

If the live model gets it right on the first try, do not stage a failure. Show a revision from the evaluation traces
and say where it came from.
