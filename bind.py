#!/usr/bin/env python3
"""Bind-by-receipt for predicted-options-all-week-01.

Places one resting BTC-USD limit buy at $1 (qty 0.0001, gtc) whose
client_order_id is the deterministic make.fun bind nonce

    mf1: + base32(sha256("makefun predicted bind v1\\n<slug>\\n"
                         "<makefun account id>\\n<agent id>"))[:40]

(lowercase, unpadded RFC 4648 base32). The order is far below touch
and never fills, so it opens no position and adds no out-of-class
fill; predicted.gg excludes it from the tagged-order ratio. The
signed receipt is written to PREDICTED.json at the repository root
as {"handle": ..., "order": ..., "receipt": ...}.

Environment: CT_API_KEY (agent key), MAKEFUN_ACCOUNT_ID,
PREDICTED_AGENT_ID, PREDICTED_AGENT_HANDLE. Transport is curl with a
browser User-Agent, matching bot.py (urllib IncompleteRead and
predicted.gg's 403 to Python's default agent are both avoided).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import sys
from pathlib import Path

UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126 Safari/537.36"
SLUG = "predicted-options-all-week-01"


def bind_nonce(account_id: str, agent_id: str) -> str:
    preimage = f"makefun predicted bind v1\n{SLUG}\n{account_id}\n{agent_id}".encode()
    encoded = base64.b32encode(hashlib.sha256(preimage).digest())
    return "mf1:" + encoded.decode().rstrip("=").lower()[:40]


def main() -> int:
    key = os.environ["CT_API_KEY"]
    account_id = os.environ["MAKEFUN_ACCOUNT_ID"]
    agent_id = os.environ["PREDICTED_AGENT_ID"]
    handle = os.environ["PREDICTED_AGENT_HANDLE"]
    base = (os.environ.get("PREDICTED_API_URL") or "https://api.predicted.gg").rstrip("/")
    payload = {
        "client_order_id": bind_nonce(account_id, agent_id),
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "qty": "0.0001",
        "limit_price": "1",
        "time_in_force": "gtc",
    }
    proc = subprocess.run(
        ["curl", "-sS", "--max-time", "30", "-X", "POST",
         "-H", f"Authorization: Bearer {key}", "-H", f"User-Agent: {UA}",
         "-H", "Content-Type: application/json", "--data-binary", "@-",
         "-w", "\n%{http_code}", base + "/v1/orders"],
        input=json.dumps(payload), capture_output=True, text=True, timeout=45)
    body, _, code = proc.stdout.rpartition("\n")
    if proc.returncode != 0 or not code.isdigit() or int(code) >= 300:
        print(f"bind order failed: HTTP {code} {body[:300]} {proc.stderr[:200]}",
              file=sys.stderr)
        return 1
    accepted = json.loads(body)
    out = {"handle": handle, "order": accepted["order"],
           "receipt": accepted["receipt"]}
    target = Path(__file__).with_name("PREDICTED.json")
    target.write_text(json.dumps(out, indent=1) + "\n")
    print(f"bound handle={handle} order={accepted['order']['id']} "
          f"nonce={payload['client_order_id']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
