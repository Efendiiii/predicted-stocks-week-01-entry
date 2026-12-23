"""Sandbox entrypoint for predicted-stocks-week-01 (Python 3.13, stdlib only).

The make.fun sandbox is network-isolated and carries no secrets. This program
does exactly one thing: copy the committed PREDICTED.json bind receipt from
the repository root (/bot) to /output/PREDICTED.json, byte for byte, so the
house scorer can read the signed predicted.gg window for the bound agent.
The live trading bot (bot.py) runs outside the sandbox on the entrant's own
machine across the five NYSE sessions; nothing it does is executed here.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import sys

MAX_BIND_BYTES = 16384  # hard gate: bind_file size ceiling


def main() -> int:
    bot_dir = Path(os.environ.get("MAKEFUN_BOT_DIR", "/bot"))
    output_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    src = bot_dir / "PREDICTED.json"
    dst = output_dir / "PREDICTED.json"
    if not src.is_file():
        print(f"PREDICTED.json missing in {bot_dir}", file=sys.stderr)
        return 1
    if src.stat().st_size > MAX_BIND_BYTES:
        print("PREDICTED.json exceeds 16384 bytes", file=sys.stderr)
        return 1
    output_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)  # byte-identical copy; never re-serialise
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
