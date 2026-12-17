#!/usr/bin/env python3
"""Compatibility alias pointing to canonical tools/ps4_lan_bridge_server_v5_2.py (hardened ZIM + parity)."""
from pathlib import Path
import sys
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
if str(Path(__file__).resolve().parent.parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from ps4_lan_bridge_server_v5_2 import *  # noqa: F401,F403
from ps4_lan_bridge_server_v5_2 import main  # noqa: F401

if __name__ == "__main__":
    raise SystemExit(main())
