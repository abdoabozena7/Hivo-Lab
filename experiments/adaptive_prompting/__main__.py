"""Module entrypoint for `python -m experiments.adaptive_prompting <command>`."""

from __future__ import annotations

import sys

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
