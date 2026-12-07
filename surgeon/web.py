"""Review screen for non-developers, built on the standard library."""
import secrets
import threading
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs

from .checks import MAX_BYTES, Rejected
from .jobs import Jobs
from .model import Limiter, ModelError

STYLE = ("body{font:15px/1.5 system-ui;max-width:900px;margin:2rem auto;padding:0 1rem}textarea{width:100%}"
         "table{border-collapse:collapse;width:100%}td,th{border:1px solid #ccc;padding:4px 8px;text-align:left}"
         ".box{border:1px solid #bbb;border-radius:8px;padding:1rem;margin:1rem 0}del{color:#b3261e}ins{color:#137333}"
         "button{padding:.4rem 1rem}pre{background:#f4f4f4;padding:.8rem;overflow:auto;color:#111}")


def table(changes, limit=15):
    rows = "".join(f"<tr><td>{escape(c['rid'])}</td><td>{escape(c['column'])}</td><td><del>{escape(c['old'])}</del></td>"
                   f"<td><ins>{escape(c['new']) or '(empty or removed)'}</ins></td></tr>" for c in changes[:limit])
    more = f"<p>and {len(changes) - limit} more</p>" if len(changes) > limit else ""
    return f"<table><tr><th>Row</th><th>Column</th><th>Before</th><th>After</th></tr>{rows}</table>{more}"


def render_job(job, token, busy):
    html = f"<h2>{escape(job['name'])}</h2><p>Status: <b>{escape(job['status'])}</b></p>"
    hidden = f"<input type=hidden name=csrf value='{token}'>"
    if job["status"] == "failed":
        html += f"<div class=box>{escape(job['error'])}</div>"
    if not busy and job["status"] in ("queued", "working", "failed"):
        html += f"<form method=post action='/job/{job['id']}/run'>{hidden}<button>Run again</button></form>"
    report = job.get("report")
    if not report:
        return html
    html += (f"<p>Problems: {report['problems_before']} before, {report['problems_after']} after. "
             f"Repair attempts: {report['attempts']}. Model calls: {report['model_calls']}. "
             f"{'Used a saved rule.' if report['from_rule'] else ''}</p><h3>Plan</h3><ol>"
             + "".join(f"<li>{escape(s)}</li>" for s in report["plan"]) + "</ol>")
    if report["trace"]:
        html += "<h3>What the agent did</h3>"
        for step in report["trace"]:
            title = f"ran {step['command']}" if "command" in step else f"repair attempt {step.get('attempt', '?')}"
            html += (f"<details><summary>{escape(title)}</summary><pre>"
                     f"{escape(step.get('code', ''))}\n--- result ---\n{escape(step.get('result', ''))}</pre></details>")
    if report["events"]:
        html += "<div class=box><b>Guardrails engaged</b><ul>" + "".join(
            f"<li>{escape(e['guardrail'])}: {escape(e['detail'])}</li>" for e in report["events"]) + "</ul></div>"
    html += f"<h3>Formatting changes ({len(report['safe'])}, same meaning, applied automatically)</h3>{table(report['safe'])}"
    if job["status"] == "awaiting approval":
        html += f"<h3>Needs your approval</h3><form method=post action='/job/{job['id']}/decide'>{hidden}"
        for group in report["groups"]:
            html += (f"<div class=box><b>{escape(group['label'])}</b> ({len(group['changes'])}){table(group['changes'], 50)}"
                     f"<label><input type=radio name=g{group['id']} value=approve required> Approve</label> "
                     f"<label><input type=radio name=g{group['id']} value=reject> Reject</label></div>")
        html += "<button>Apply my decisions</button></form>"
    if job["status"] == "done":
        html += f"<h3>Repaired file</h3><textarea rows=14 readonly>{escape(job['output'])}</textarea>"
    return html


def make_server(jobs: Jobs, host="127.0.0.1", port=8000):
    token = secrets.token_urlsafe(24)
    running, limiter = set(), Limiter(per_minute=6, budget=300)

    def start(job_id):
        if job_id in running:
            return
        running.add(job_id)

        def work():
            try:
                jobs.run(job_id)
            finally:
                running.discard(job_id)

        threading.Thread(target=work, daemon=True).start()

    class Handler(BaseHTTPRequestHandler):
        def reply(self, status, body, refresh=False, location=None):
            meta = "<meta http-equiv=refresh content=3>" if refresh else ""
            page = (f"<!doctype html><meta charset=utf-8>{meta}<title>Data Repair Surgeon</title><style>{STYLE}</style>"
                    f"<h1><a href=/>Data Repair Surgeon</a></h1>{body}").encode()
            self.send_response(status)
            if location:
                self.send_header("Location", location)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'")
            self.send_header("Content-Length", str(len(page)))
            self.end_headers()
            self.wfile.write(page)

        def local(self):
            return self.headers.get("Host", "").rsplit(":", 1)[0] in ("localhost", "127.0.0.1")

        def do_GET(self):
            if not self.local():
                return self.reply(403, "forbidden host")
            if self.path == "/":
                items = "".join(f"<li><a href='/job/{j['id']}'>{escape(j['name'])}</a> ({escape(j['status'])})</li>"
                                for j in jobs.listing())
                return self.reply(200, f"<form method=post action=/new><input type=hidden name=csrf value='{token}'>"
                                  "<p>Name <input name=name value=myfile.csv></p><textarea name=csv rows=14 required "
                                  "placeholder='Paste CSV here'></textarea><p><button>Repair</button></p></form>"
                                  f"<h2>Jobs</h2><ul>{items or '<li>none yet</li>'}</ul>")
            try:
                job = jobs.load(self.path.removeprefix("/job/"))
            except Rejected:
                return self.reply(404, "not found")
            busy = job["id"] in running
            return self.reply(200, render_job(job, token, busy), refresh=busy)

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            if not self.local() or not 0 < length <= MAX_BYTES * 4:
                return self.reply(403, "blocked: wrong host or request too large")
            form = {k: v[0] for k, v in parse_qs(self.rfile.read(length).decode(errors="replace"),
                                                 keep_blank_values=True).items()}
            if not secrets.compare_digest(form.get("csrf", "").encode(), token.encode()):
                return self.reply(403, "stale or forged form; reload the page")
            parts = self.path.strip("/").split("/")
            try:
                if parts == ["new"]:
                    limiter.acquire()
                    job_id = jobs.create(form.get("name", "file.csv"), form.get("csv", "").replace("\r\n", "\n"))
                    start(job_id)
                elif len(parts) == 3 and parts[0] == "job" and parts[2] == "run":
                    job_id = jobs.load(parts[1])["id"]
                    start(job_id)
                elif len(parts) == 3 and parts[0] == "job" and parts[2] == "decide":
                    job_id = parts[1]
                    jobs.decide(job_id, {k[1:]: v for k, v in form.items() if k.startswith("g")})
                else:
                    return self.reply(404, "not found")
            except (Rejected, ModelError) as exc:
                return self.reply(400, f"<div class=box><b>Blocked by guardrail:</b> {escape(str(exc))}</div>")
            return self.reply(303, "", location=f"/job/{job_id}")

        def log_message(self, *args):
            pass

    return ThreadingHTTPServer((host, port), Handler)
