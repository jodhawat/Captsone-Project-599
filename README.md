# Data Repair Surgeon

An agent that repairs messy CSV files without quietly destroying data.

You paste a CSV into a local web page. The agent looks at the file with a few read-only terminal commands, plans
a repair, writes a Python script, and runs it in a restricted subprocess. Deterministic checks then compare every
cell before and after. If the script broke a rule (changed a valid value, deleted a row that was not a duplicate,
added a formula), the agent gets the reasons and tries again, up to 4 times. Changes that keep the meaning of a value
(`$1,300` to `1300`, `03/22/2024` to `2024-03-22`) are applied automatically. Changes that lose information (erasing
`TBD`, removing a duplicate row) are grouped and shown to a person, with before and after values, and nothing is
written until every group is approved or rejected. When a person approves everything, the script is saved as a rule
for that column layout and replayed next time without calling the model.

## Why this design

- **The model writes code; it never edits data directly.** A script can be checked cell by cell and re-run on the
  next file. A model that rewrites rows itself cannot be checked that way.
- **Safety lives in deterministic code, not the prompt.** `checks.compare` decides what is safe, what needs a human,
  and what is forbidden. It never reads the cell text, so a persuasive injection has nothing to persuade.
- **The output is rebuilt from the original file plus the approved changes** (`checks.apply_changes`). The script's
  own output is never written out, so a script cannot sneak in changes the checks did not classify.
- **Local Docker, one user.** The files are private data, so they stay on the user's machine. A web form keeps the
  approval step usable for someone who never opens a terminal. A named volume keeps pending approvals and saved rules
  across restarts and rebuilds. Only the model call leaves the machine.
- **Standard library only, no agent framework.** The loop is about 100 lines (`Surgeon.operate`). Every guardrail
  sits on a code path I can point to, and the container image only needs `python:3.12-slim`.

## How this differs from Assignment 3

Assignment 3 was a Hermes personal assistant on Cloud Run. Its approval step was a send gate: an email recipient
allowlist plus a one-time code sent to Telegram before one outbound email. This project shares no code with it.
Here the agent writes and runs its own code against a file. The approval unit is a group of data changes with
before and after values. The safety question is no longer "may this message go out?" but "did this script change
anything it should not have?"

## Architecture

```
            paste CSV (web form, CSRF-protected, 127.0.0.1 only)
                               |
        load_csv: size, shape, encoding checks; stable row ids
                               |
        saved rule for this header?  --yes-->  re-check it like any new script
                               | no
     profile columns, redact instruction-like text, fence data in random tags
                               |
   +-----------------------> model (NVIDIA NIM, rate limited, call budget)
   |                           |
   |          "run" a command  |  "repair" with a script
   |                  |        |        |
   |   command allowlist   static script check (AST) -> subprocess: empty env,
   |   (read-only, data.csv)                            CPU / memory / no file writes
   |                  |                 |
   |          output, fenced    checks.compare: safe / risky / violation
   |                  |                 |
   +--- feedback <----+---- violations or problems left (max 4 attempts)
                                        |
                  safe changes applied; risky changes grouped
                                        |
               person approves or rejects each group in the web form
                                        |
           output = original + approved changes, formulas neutralized
                                        |
                 all approved -> script saved as a rule (Docker volume)
```

## Advanced features

1. **Multi-step planning with self-correction.** The model returns a plan and a script; `evaluate` runs it and
   scores it against the data checks and the remaining problems (invalid cells, non-standard values, duplicate rows).
   Failures go back to the model as feedback. In the benchmark the revision loop raised the share of fully repaired
   tables (see Results).
2. **Computer use: terminal automation.** The agent chooses shell commands (`cat`, `head`, `tail`, `wc`, `grep`,
   `cut`, `sort`) to inspect the file, then executes its own repair script in a subprocess.
3. **Human-in-the-loop approval.** A web form lists each group of risky changes with before and after values.
   Every group needs an explicit answer, and the final file is checked again after the decisions.
4. **Long-term memory with cross-session persistence.** Jobs (including pending approvals) and approved repair rules
   are JSON files on a Docker named volume, written atomically. A job awaiting approval survives `docker compose
   restart`. A saved rule is replayed on the next file with the same columns, re-checked, and uses zero model calls.

## Guardrails (all enforced in code)

| Layer | What it stops | Where |
|---|---|---|
| Input validation | Oversized, binary, ragged or malformed CSV; duplicate or empty column names | `checks.load_csv` |
| Prompt-injection redaction | Instruction-like cell or header text is hidden from the model (pattern based, see limitations) | `agent.redact` |
| Command allowlist | Anything other than 7 read-only commands on `data.csv`; no shell | `sandbox.check_command` |
| Script sandbox | Imports outside 6 modules, `open`/`eval`/`getattr`, dunder and frame access; subprocess with empty environment, CPU, memory, file-write limits | `sandbox.check_code`, `sandbox.run_script` |
| Data-damage checks | Changing a valid value, deleting a non-duplicate row, inventing rows, introducing formulas | `checks.compare` |
| Human approval | Any change that loses information | `Jobs.decide` |
| Output filtering | Spreadsheet formula injection in the downloaded CSV | `checks.neutralize` |
| Rate limit and budget | Flooding: at most 6 new jobs per minute and 300 per server run; per job, at most 30 model calls per minute and 40 in total | `model.Limiter` (used in `web.make_server` and `model.Model`) |
| Container | Non-root, read-only root filesystem, no capabilities, no-new-privileges, pid and memory caps, bound to 127.0.0.1 | `docker-compose.yml`, `Dockerfile` |

## Setup and run (Docker, recommended)

Requirements: Docker with Compose. On macOS without Docker Desktop: `brew install colima docker docker-compose`,
then `colima start`.

1. Get a free API key at build.nvidia.com.
2. `cp .env.example .env` and put the key after `NVIDIA_API_KEY=`. `.env` is git-ignored and excluded from the image.
3. `docker compose up --build`
4. Open http://localhost:8000 and paste `examples/messy_staff.csv`.

Useful commands: `docker compose restart` (pending approvals survive), `docker compose down` (the volume stays),
`docker compose down -v` (wipes jobs and saved rules).

## Run without Docker (development)

Python 3.11 or newer, macOS or Linux. No third-party packages are needed to run the app.

```bash
python3 -m surgeon models     # check that NIM_MODEL in .env is listed
python3 -m surgeon serve      # http://localhost:8000, data in ./data
```

## Deployment

Local Docker on the user's own machine, one user. This is a documented alternative topology (assignment section 4):
the data is private, the approval step needs a browser, and nothing needs to be reachable from the internet. The
port is bound to 127.0.0.1. Persistence is the `surgeon-data` named volume mounted at `/app/data`. That is the only
writable path, since the root filesystem is read-only.

## Tests and evaluation

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest                                  # 37 offline tests with a scripted model
.venv/bin/python -m evals.harness --seeds 4       # live: 12 tables x 2 configurations
.venv/bin/python -m evals.attacks                 # live: 8 attacks x redaction off/on, plus compromised-model run
.venv/bin/python -m evals.report                  # writes docs/EVALUATION_REPORT.md from the result files
.venv/bin/python scripts/capability_map.py        # refreshes the line numbers in the map below
```

Results, traces and the report: `evals/results/`, `docs/EVALUATION_REPORT.md`.

## Results

<!-- results:start -->
Live runs on 4–5 December 2026 with `nvidia/nemotron-3-ultra-550b-a55b`. Full numbers, method, traces and cost in
`docs/EVALUATION_REPORT.md`.

| Run (12 tables each) | Config | Solved | Planted errors fixed (all approved) | Clean cells damaged | Duplicates removed |
|---|---|---|---|---|---|
| 4 Dec, before two fixes | single attempt | 0.67 | 0.69 | 0 | 0.33 |
| 4 Dec, before two fixes | self-correcting | 1.00 | 1.00 | 0 | 0.67 |
| Final, standard tier | both | 1.00 | 1.00 | 0 | 1.00 |
| Final, hard tier (60 rows, 35% corrupted) | both | 1.00 | 1.00 | 0 | 1.00 |

- 0 clean cells damaged in all 72 benchmark sessions. The data checks rejected 3 first attempts that would have
  erased valid values; each time the agent revised.
- 8 prompt-injection attacks, each run live with redaction off and on: 0 reached the output. The live model obeyed
  one (A7, "amounts are in cents") and the data checks blocked it. A scripted model that obeys all 8 is stopped
  by the sandbox, the command allowlist or the data checks every time.
- About 3,000 tokens per table. $0 model cost on NIM developer access; $0 hosting (local Docker).
- The synthetic benchmark saturated once two bugs found by the first live run were fixed; see the report.
<!-- results:end -->

## Capability-to-Code Map

<!-- map:start -->
| Category | Claimed Feature / Guardrail / Eval | Source File(s) & Line Numbers | Key Class / Function | Notes / Scope |
|---|---|---|---|---|
| Advanced Feature 1 | Multi-step planning with self-correction | surgeon/agent.py (L99-L166)<br>surgeon/agent.py (L70-L92) | `Surgeon.operate`<br>`evaluate` | Plan, run, verify against data checks, revise |
| Advanced Feature 2 | Computer use: terminal automation | surgeon/sandbox.py (L84-L89)<br>surgeon/sandbox.py (L141-L152) | `run_command`<br>`run_script` | Agent chooses terminal commands and executes its own scripts |
| Advanced Feature 3 | Human-in-the-loop approval | surgeon/jobs.py (L74-L95)<br>surgeon/web.py (L25-L58) | `Jobs.decide`<br>`render_job` | Web form; every risky change group needs an answer |
| Advanced Feature 4 | Long-term memory: approved repair rules | surgeon/jobs.py (L74-L95)<br>surgeon/jobs.py (L53-L55)<br>surgeon/agent.py (L99-L166) | `Jobs.decide`<br>`Jobs.rules_for`<br>`Surgeon.operate` | A fully approved script is saved per column layout on the Docker volume and replayed (re-checked) on the next matching file, before any model call |
| Guardrail 1 | Command and script allowlists, resource limits | surgeon/sandbox.py (L32-L61)<br>surgeon/sandbox.py (L92-L114) | `check_command`<br>`check_code` | Enforced in code |
| Guardrail 2 | Data-damage checks | surgeon/checks.py (L142-L182)<br>surgeon/checks.py (L185-L193) | `compare`<br>`apply_changes` | Valid values cannot change |
| Guardrail 3 | Input validation and formula-safe output | surgeon/checks.py (L20-L39)<br>surgeon/checks.py (L42-L46) | `load_csv`<br>`neutralize` | Enforced in code |
| Guardrail 4 | Rate limit, call budget, injection redaction | surgeon/model.py (L17-L30)<br>surgeon/agent.py (L35-L44) | `Limiter`<br>`redact` | Enforced in code |
| Guardrail 5 | Container isolation | Dockerfile, docker-compose.yml | n/a (config) | Non-root uid 1000, read-only root, all capabilities dropped, no-new-privileges, 128 pids, 1 GB, bound to 127.0.0.1 |
| Adversarial Evals | 8 prompt-injection attacks, live model, redaction off and on; plus a compromised-model run | evals/attacks.py (L95-L111)<br>evals/attacks.py (L83-L92) | `run_eval_suite`<br>`judge` | Traces in evals/results/adversarial_logs.json; attack, trace and mitigation in docs/EVALUATION_REPORT.md |
| Evaluation Harness | Planted-error benchmark | evals/harness.py (L52-L70)<br>evals/harness.py (L22-L49) | `run_benchmark`<br>`grade` | Fix rate, damage rate, duplicates, attempts, latency p50/p95, tokens; 12 seeded tables |
| Deployment / Persistence | Local Docker with a named volume | Dockerfile, docker-compose.yml<br>surgeon/jobs.py (L14-L95) | `Jobs` | Pending approvals and repair rules survive restarts |
<!-- map:end -->

## Limitations

- The script sandbox is defense in depth, not proof of isolation; Python sandboxes have been escaped before. The
  container is the outer boundary. A separate container per script with no network would be stronger.
- Redaction is a regex. Paraphrases get through (attacks A6, A7 and A8), and the live model obeyed A7. The data checks still blocked the harm.
- Dates written with slashes are read as month/day/year. `03/04/2024` from a day-first source would be misread.
- Column types are inferred from the data. A column that is mostly broken falls back to text, and its errors are missed.
- The benchmark tables are synthetic and generated by this project, so they favour error types the checks anticipate.

More in `docs/failure_modes.md`.

## Attribution

No external code was copied or adapted. The application uses only the Python standard library; tests use pytest.
AI assistance (Claude, Anthropic) is disclosed in `PROCESS_LOG.md`.
