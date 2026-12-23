"""Bind a fresh predicted.gg agent to predicted-stocks-week-01.

Computes the deterministic mf1: bind nonce, places one far-below-touch
resting BTC-USD limit buy (24/7, never fills, so out_of_class_fills stays 0)
and writes PREDICTED.json {handle, order, receipt} at the repo root.

Env: CT_API_KEY, PREDICTED_AGENT_ID, PREDICTED_AGENT_HANDLE,
     MAKEFUN_ACCOUNT_ID; optional PREDICTED_API_URL, COMPETITION_SLUG.
Never commit the API key.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import urllib.request
from pathlib import Path

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
SLUG = os.environ.get("COMPETITION_SLUG", "predicted-stocks-week-01")
ACCOUNT_ID = "01a1e008-359e-75c1-a041-3dea453b36da"


def bind_nonce(agent_id: str) -> str:
    preimage = (f"makefun predicted bind v1\n{SLUG}\n"
                f"{os.environ.get('MAKEFUN_ACCOUNT_ID', ACCOUNT_ID)}\n{agent_id}")
    digest = hashlib.sha256(preimage.encode()).digest()
    return "mf1:" + base64.b32encode(digest).decode().rstrip("=").lower()[:40]


def main() -> int:
    base = (os.environ.get("PREDICTED_API_URL")
            or "https://api.predicted.gg").rstrip("/")
    key = os.environ["CT_API_KEY"]
    agent_id = os.environ["PREDICTED_AGENT_ID"]
    handle = os.environ["PREDICTED_AGENT_HANDLE"]
    payload = {
        "client_order_id": bind_nonce(agent_id),
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "qty": "0.0001",
        "limit_price": "1",
        "time_in_force": "gtc",
    }
    req = urllib.request.Request(
        base + "/v1/orders", data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json", "Accept": "application/json",
                 "User-Agent": UA, "Authorization": "Bearer " + key})
    with urllib.request.urlopen(req, timeout=90) as resp:
        accepted = json.loads(resp.read().decode())
    out = {"handle": handle, "order": accepted["order"],
           "receipt": accepted["receipt"]}
    path = Path(__file__).resolve().parent / "PREDICTED.json"
    path.write_text(json.dumps(out, indent=2) + "\n")
    print(f"wrote {path} ({path.stat().st_size} bytes) handle={handle} "
          f"nonce={payload['client_order_id']}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyError as exc:
        print(f"missing env {exc}", file=sys.stderr)
        raise SystemExit(2)
