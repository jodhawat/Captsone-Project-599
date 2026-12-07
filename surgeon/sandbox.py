"""Terminal access for the agent: a few read-only commands, and repair scripts in a restricted subprocess."""
import ast
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

try:
    import resource
except ImportError:  # Windows: run through Docker instead
    resource = None

DATA = "data.csv"
FLAGS = {  # command -> pattern every flag must match
    "cat": r"(?!)",  # no flags at all
    "head": r"-n\d{1,3}", "tail": r"-n\d{1,3}", "wc": r"-[lwc]",
    "grep": r"-[icnvEw]{1,4}", "cut": r"-d,|-f\d+([,-]\d+)*", "sort": r"-[rnu]{1,3}|-t,|-k\d+(,\d+)?",
}
IMPORTS = {"re", "datetime", "math", "string", "collections", "unicodedata"}
BANNED_NAMES = {"open", "exec", "eval", "compile", "input", "getattr", "setattr", "delattr", "globals",
                "locals", "vars", "breakpoint", "help", "memoryview", "__import__", "__builtins__", "type", "object"}
BANNED_ATTRS = {"format", "format_map", "sys", "os", "modules", "builtins", "Formatter", "Template"}
FRAME_PREFIXES = ("_", "gi_", "cr_", "ag_", "f_", "tb_", "co_")  # routes from objects to interpreter frames


class Blocked(Exception):
    pass


def check_command(argv) -> list[str]:
    """Permission scoping for terminal commands. No shell is ever involved."""
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
        raise Blocked("command must be a list of strings")
    name, args = argv[0], argv[1:]
    if name in ("head", "tail"):  # accept the common spelling "-n 20" as "-n20"
        merged = []
        for arg in args:
            if merged and merged[-1] == "-n" and re.fullmatch(r"\d{1,3}", arg):
                merged[-1] = "-n" + arg
            else:
                merged.append(arg)
        args = merged
        argv = [name, *args]
    if name not in FLAGS:
        raise Blocked(f"command not allowed: {name}")
    if not args or args[-1] != DATA:
        raise Blocked(f"the last argument must be {DATA}")
    patterns = 0
    for arg in args[:-1]:
        if arg.startswith("-"):
            if not re.fullmatch(FLAGS[name], arg):
                raise Blocked(f"flag not allowed for {name}: {arg}")
        elif name == "grep" and patterns == 0 and len(arg) <= 100:
            patterns = 1
        else:
            raise Blocked(f"argument not allowed: {arg}")
    if name == "grep" and not patterns:
        raise Blocked("grep needs a pattern")
    return argv


def _limits():
    for name, value in (("RLIMIT_CPU", 5), ("RLIMIT_AS", 512 * 1024 ** 2),
                        ("RLIMIT_FSIZE", 0), ("RLIMIT_NOFILE", 32)):  # FSIZE 0: the child cannot write files
        try:
            resource.setrlimit(getattr(resource, name), (value, value))
        except (ValueError, OSError):  # macOS refuses some limits; Docker on Linux applies all of them
            pass


def _spawn(argv, cwd, stdin=""):
    if resource is None:
        raise Blocked("the sandbox needs Linux or macOS; use Docker")
    try:  # empty environment: the API key is never visible to a child process
        return subprocess.run(argv, cwd=cwd, input=stdin, capture_output=True, text=True, errors="replace",
                              timeout=10, env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
                              preexec_fn=_limits)
    except subprocess.TimeoutExpired as exc:
        raise Blocked("timed out after 10 seconds") from exc


def run_command(argv, csv_text: str) -> str:
    argv = check_command(argv)
    with tempfile.TemporaryDirectory() as folder:
        Path(folder, DATA).write_text(csv_text, encoding="utf-8")
        done = _spawn(argv, folder)
    return (done.stdout + done.stderr)[:2000]


def check_code(code: str) -> None:
    """Static allowlist applied before any generated code runs."""
    if len(code) > 8000:
        raise Blocked("script is too long")
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        raise Blocked(f"syntax error on line {exc.lineno}: {exc.msg}") from exc
    for node in ast.walk(tree):
        if type(node).__name__ == "Match":  # class patterns read attributes without an Attribute node
            raise Blocked("match statements are not allowed")
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            if any(n not in IMPORTS for n in names) or getattr(node, "level", 0):
                raise Blocked(f"import not allowed: {', '.join(names)}")
            if any(a.name.startswith("_") or a.name in BANNED_ATTRS for a in node.names):
                raise Blocked("imported name not allowed")
        elif isinstance(node, ast.Name) and (node.id in BANNED_NAMES or node.id.startswith("__")):
            raise Blocked(f"name not allowed: {node.id}")
        elif isinstance(node, ast.Attribute) and (node.attr.startswith(FRAME_PREFIXES) or node.attr in BANNED_ATTRS):
            raise Blocked(f"attribute not allowed: {node.attr}")
    if not any(isinstance(n, ast.FunctionDef) and n.name == "repair" for n in tree.body):
        raise Blocked("script must define repair(rows)")


RUNNER = """import json, sys, builtins
payload = json.load(sys.stdin)
import re, datetime, math, string, collections, unicodedata, types, _strptime
public = {"re", "datetime", "math", "string", "collections", "unicodedata"}
internal = {"_strptime", "time"}  # imported by strptime itself; the static check bars scripts from them
real = builtins.__import__
def guarded(name, *a, **k):
    if name in internal: return real(name, *a, **k)
    if name not in public: raise ImportError("import blocked: " + name)
    module = real(name)  # hand out a copy with no submodules, so re.enum and friends do not exist
    return types.SimpleNamespace(**{n: v for n, v in vars(module).items()
        if not n.startswith("_") and n not in ("Formatter", "Template") and not isinstance(v, types.ModuleType)})
safe = {n: getattr(builtins, n) for n in dir(builtins) if not n.startswith("_")}
for n in ("open", "exec", "eval", "compile", "input", "breakpoint", "help"): safe.pop(n, None)
safe["__import__"] = guarded
safe["__build_class__"] = builtins.__build_class__
scope = {"__builtins__": safe, "__name__": "repair_script"}
out = sys.stdout
sys.stdout = sys.stderr
exec(compile(payload["code"], "repair.py", "exec"), scope)
json.dump(scope["repair"](payload["rows"]), out)
"""


def run_script(code: str, rows: list[dict]) -> list:
    check_code(code)
    with tempfile.TemporaryDirectory() as folder:
        done = _spawn([sys.executable, "-I", "-S", "-c", RUNNER], folder,
                      json.dumps({"code": code, "rows": rows}))
    if done.returncode:
        lines = done.stderr.strip().splitlines()
        raise Blocked(f"script failed: {lines[-1][:300] if lines else 'killed by resource limit'}")
    try:
        return json.loads(done.stdout)
    except json.JSONDecodeError as exc:
        raise Blocked("script returned something that is not a list of rows") from exc
