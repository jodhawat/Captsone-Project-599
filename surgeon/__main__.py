"""python -m surgeon serve | models"""
import os
import sys
from pathlib import Path

from .jobs import Jobs, default_surgeon
from .model import Model


def load_env(path=Path(".env")):
    if path.exists():
        for line in path.read_text().splitlines():
            key, sep, value = line.partition("=")
            if sep and not key.startswith("#") and value.strip():
                os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def main():
    load_env()
    command = sys.argv[1] if len(sys.argv) > 1 else "serve"
    if command == "models":
        print("\n".join(Model().list_models()))
    elif command == "serve":
        from .web import make_server
        host = os.environ.get("SURGEON_HOST", "127.0.0.1")
        jobs = Jobs(Path(os.environ.get("SURGEON_DATA", "data")), default_surgeon)
        print("Open http://localhost:8000")
        make_server(jobs, host, 8000).serve_forever()
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
