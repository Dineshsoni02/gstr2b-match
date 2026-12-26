"""Starts the program on this computer: gstr2b-match, or python -m gstr2b_match."""

import argparse
from pathlib import Path

import uvicorn

from .store import Store
from .web.app import create_app
from .workbench import Workbench


def main() -> None:
    parser = argparse.ArgumentParser(prog="gstr2b-match", description=__doc__)
    parser.add_argument("--port", type=int, default=8400)
    parser.add_argument("--data", type=Path, default=Path("data"), help="folder for the database")
    options = parser.parse_args()
    app = create_app(Workbench(Store(options.data / "gstr2b-match.sqlite3")))
    print(f"Open http://127.0.0.1:{options.port} in your browser. Ctrl+C stops the program.")
    # Only this computer can connect.
    uvicorn.run(app, host="127.0.0.1", port=options.port, log_level="warning")


if __name__ == "__main__":
    main()
