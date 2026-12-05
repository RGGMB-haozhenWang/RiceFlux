#!/usr/bin/env python3
"""Shared RiceFlux entry point for the repository and the offline deployment."""

from pathlib import Path
import sys


def main():
    root = Path(__file__).resolve().parent
    installed = root / "private_deploy"
    app = installed if (installed / "server.py").is_file() else root
    sys.path.insert(0, str(app))
    from server import main as run

    data = root / "data"
    return run(default_data_dir=data)


if __name__ == "__main__":
    raise SystemExit(main())
