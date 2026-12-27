#!/usr/bin/env python3
"""Sandbox entrypoint for predicted-options-all-week-01.

Grading is offline and network-isolated: the house reads the agent's
signed window snapshot from predicted.gg itself. This program's only
job is to copy the bind receipt, PREDICTED.json, from the repository
(/bot) into the output directory (/output), byte for byte, contents
only. It never touches the output directory itself, reads no secrets,
and opens no network connection. The live trading bot is bot.py,
which runs outside the sandbox on the entrant's own infrastructure.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path


def main() -> int:
    bot_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    source = bot_dir / "PREDICTED.json"
    target = output_dir / "PREDICTED.json"
    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    except OSError as exc:
        print(f"PREDICTED.json copy failed: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
