#!/usr/bin/env python3
"""Thin shim so `python cli.py ...` also works from the project root."""

import sys

from sable.cli import main

if __name__ == "__main__":
    sys.exit(main())
