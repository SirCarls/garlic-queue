#!/usr/bin/env python3
"""Compatibility alias pointing to canonical tools/apply_garlic_custom_fork.py (v5.2)."""
from pathlib import Path
import sys
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from apply_garlic_custom_fork import *  # noqa: F401,F403
from apply_garlic_custom_fork import main  # noqa: F401

if __name__ == "__main__":
    raise SystemExit(main())
