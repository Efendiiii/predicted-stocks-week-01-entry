"""Archipelago Week Equities - live bot for predicted-stocks-week-01.

Runs on the entrant's own machine against predicted.gg paper markets
(https://api.predicted.gg) across five NYSE sessions:
  23 Dec 14:30-21:00Z, 24 Dec 14:30-18:00Z (early close),
  28/29/30 Dec 14:30-21:00Z.  Deadline 30 Dec 22:13Z.
Python 3 standard library only; public Yahoo intraday bars (Stooq fallback)
supply quotes because predicted.gg serves no market data.

Scoring is MPPM gamma=10 over the five daily splits, paid places need
MPPM > 0.  Gamma=10 taxes variance hard and punishes losing days far more
than it rewards winning ones, so the design targets a *real but smooth*
positive drift every session instead of lottery exposure:

  * Exposure sized to matter: ~2.5% of equity per position, up to 6 open
    (gross <= ~15%).  A prior one-day race at ~1%/4-max was too small to
    overcome costs and drifted negative; 15% gross in strong names turns
    a +0.5% basket day into roughly +7bp of equity, while a bad day is
    still capped by the exits and the daily guard below.
  * Strong momentum filter only: price above the day open AND above the
    session mean price, trailing-30m slope > +0.08%, trailing-10m slope
    positive.  Entries ranked by 30m slope; the first 12 minutes of the
    session are skipped (opening noise), per-symbol cooldown after exits.
  * Market-regime throttle: when SPY is below its open with a negative
    slope, clip size halves and the slope bar doubles - fewer, only the
    strongest names, on down days.
  * Exits: take profit +0.45%, stop loss -0.30%, trailing stop (peak
    above +0.30%, give back 0.18%), 2-hour time stop, momentum flip.
  * Daily split guards (the gamma=10 core): if the session is up
    >= +0.35% of equity, bank it - flatten and stop for the day.  If the
    session is down <= -0.25%, flatten and stop - one contained red day
    is recoverable across five splits, a deep one is not.
  * Flat every session: entries stop 35m before the close, everything is
    sold from 15m before the close, residue retried extended-hours.
    No overnight gap risk ever enters a daily split.
  * Fill discipline: >=10 fills gate, target ~32 cumulative by the last
    session (8/14/20/26/32 per session).  If behind target in the last
    100 minutes, small SPY/QQQ insurance clips keep the gate safe.
  * Every race order tagged client_order_id=mf1.<commit8>.<n> with a
    persistent counter across restarts/sessions (>=80% tagged; the only
    untagged order is the mf1: bind receipt).

Environment (never commit keys):
  CT_API_KEY        predicted.gg agent Bearer key (required)
  RACE_COMMIT8      first 8 hex chars of the submitted commit SHA (required)
  PREDICTED_API_URL base URL, default https://api.predicted.gg
  BOT_STATE_DIR     state/log directory (default ./state)
  POLL_SEC          seconds between ticks (default 45)

`python3 bot.py --selftest` runs offline schedule/logic checks, no network.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36")
BASE = (os.environ.get("PREDICTED_API_URL") or "https://api.predicted.gg").rstrip("/")
API_KEY = os.environ.get("CT_API_KEY", "").strip()
COMMIT8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
STATE_DIR = Path(os.environ.get("BOT_STATE_DIR", "state"))
POLL_SEC = max(20, int(os.environ.get("POLL_SEC", "45")))

BASKET = ["SPY", "QQQ", "AAPL", "MSFT", "NVDA", "AMZN", "META", "GOOGL",
          "AVGO", "AMD"]
DEADLINE = datetime(2026, 12, 30, 22, 13, tzinfo=timezone.utc)
# (open, close, cumulative fill target by that session's end)
SESSIONS = [
    (datetime(2026, 12, 23, 14, 30, tzinfo=timezone.utc),
     datetime(2026, 12, 23, 21, 0, tzinfo=timezone.utc), 8),
    (datetime(2026, 12, 24, 14, 30, tzinfo=timezone.utc),
     datetime(2026, 12, 24, 18, 0, tzinfo=timezone.utc), 14),
    (datetime(2026, 12, 28, 14, 30, tzinfo=timezone.utc),
     datetime(2026, 12, 28, 21, 0, tzinfo=timezone.utc), 20),
    (datetime(2026, 12, 29, 14, 30, tzinfo=timezone.utc),
     datetime(2026, 12, 29, 21, 0, tzinfo=timezone.utc), 26),
    (datetime(2026, 12, 30, 14, 30, tzinfo=timezone.utc),
     datetime(2026, 12, 30, 21, 0, tzinfo=timezone.utc), 32),
]

CLIP_FRAC = 0.025          # ~2.5% of equity per position
INSURANCE_FRAC = 0.015
MAX_OPEN = 6               # gross <= ~15% of equity
TP = 0.0045
SL = -0.0030
TRAIL_ARM = 0.0030         # trailing stop arms above +0.30%
TRAIL_GIVEBACK = 0.0018
TIME_STOP_SEC = 120 * 60
SLOPE30_MIN = 0.0008       # +0.08% over trailing 30m
OPEN_SKIP_SEC = 12 * 60
COOLDOWN_SEC = 20 * 60
DAY_PROFIT_LOCK = 0.0035   # bank a +0.35% day
DAY_LOSS_STOP = -0.0025    # contain a -0.25% day
ENTRY_CUTOFF_MIN = 35      # no new entries inside final 35m
FLATTEN_MIN = 15           # sell everything from close-15m
INSURANCE_MIN = 100        # fill insurance inside final 100m


def log(msg: str) -> None:
    line = f"[{datetime.now(timezone.utc).isoformat()}] {msg}"
    print(line, flush=True)
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        with open(STATE_DIR / "bot.log", "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except OSError:
        pass


def http_json(url: str, method: str = "GET", payload=None, auth: bool = False,
              timeout: int = 45):
    data = None if payload is None else json.dumps(payload).encode()
    headers = {"Accept": "application/json", "User-Agent": UA}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if auth:
        headers["Authorization"] = "Bearer " + API_KEY
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", "replace")
    return json.loads(raw) if raw.strip() else {}


def api(path: str, method: str = "GET", payload=None):
    return http_json(BASE + path, method=method, payload=payload, auth=True)


# ---------------------------------------------------------------- quotes
def yahoo_bars(symbol: str):
    """(last, day_open, slope30, slope10, session_mean) or None."""
    url = ("https://query1.finance.yahoo.com/v8/finance/chart/"
           + urllib.parse.quote(symbol) + "?interval=1m&range=1d")
    try:
        doc = http_json(url, timeout=20)
        result = doc["chart"]["result"][0]
        closes = [float(c) for c in
                  result["indicators"]["quote"][0]["close"] if c]
        if len(closes) < 5:
            return None
        last, day_open = closes[-1], closes[0]
        ref30 = closes[-31] if len(closes) > 31 else closes[0]
        ref10 = closes[-11] if len(closes) > 11 else closes[0]
        return (last, day_open,
                last / ref30 - 1.0 if ref30 > 0 else 0.0,
                last / ref10 - 1.0 if ref10 > 0 else 0.0,
                sum(closes) / len(closes))
    except Exception:
        return None


def stooq_quote(symbol: str):
    """Fallback (last, day_open, slope, slope, day_open) or None."""
    url = ("https://stooq.com/q/l/?s=" + symbol.lower()
           + ".us&f=sd2t2ohlcv&h&e=csv")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA})
        with urllib.request.urlopen(req, timeout=20) as resp:
            lines = resp.read().decode("utf-8", "replace").strip().splitlines()
        if len(lines) < 2:
            return None
        parts = lines[1].split(",")
        day_open, last = float(parts[3]), float(parts[6])
        if last <= 0 or day_open <= 0:
            return None
        slope = last / day_open - 1.0
        return last, day_open, slope, slope, day_open
    except Exception:
        return None


def quote(symbol: str):
    return yahoo_bars(symbol) or stooq_quote(symbol)


# ---------------------------------------------------------------- state
class State:
    def __init__(self) -> None:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        self.path = STATE_DIR / "state.json"
        self.seq = 0
        self.entries: dict[str, dict] = {}    # sym -> {price, ts, peak}
        self.cooldowns: dict[str, float] = {}  # sym -> epoch until
        self.orders_sent = 0
        self.session_key = ""                  # ISO date of live session
        self.session_start_equity = 0.0
        self.day_done = False                  # guard tripped this session
        if self.path.is_file():
            try:
                saved = json.loads(self.path.read_text())
                self.seq = int(saved.get("seq", 0))
                self.entries = saved.get("entries", {})
                self.cooldowns = saved.get("cooldowns", {})
                self.orders_sent = int(saved.get("orders_sent", 0))
                self.session_key = saved.get("session_key", "")
                self.session_start_equity = float(
                    saved.get("session_start_equity", 0.0))
                self.day_done = bool(saved.get("day_done", False))
            except Exception:
                pass

    def save(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({
            "seq": self.seq, "entries": self.entries,
            "cooldowns": self.cooldowns, "orders_sent": self.orders_sent,
            "session_key": self.session_key,
            "session_start_equity": self.session_start_equity,
            "day_done": self.day_done}))
        tmp.replace(self.path)

    def next_tag(self) -> str:
        self.seq += 1
        self.save()
        return f"mf1.{COMMIT8}.{self.seq}"


# ---------------------------------------------------------------- trading
def place(state: State, symbol: str, side: str, notional: float | None = None,
          qty: float | None = None, extended: bool = False) -> dict | None:
    tag = state.next_tag()
    payload: dict = {
        "client_order_id": tag,
        "symbol": symbol,
        "asset_class": "stock",
        "side": side,
        "type": "market",
        "time_in_force": "day",
        "extended_hours": bool(extended),
    }
    if qty is not None:
        payload["qty"] = f"{qty:.6f}"
    else:
        payload["notional"] = f"{notional:.2f}"
    try:
        accepted = api("/v1/orders", method="POST", payload=payload)
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")[:300]
        log(f"ORDER REJECTED {side} {symbol} tag={tag} http={exc.code} {body}")
        return None
    except Exception as exc:  # network blip; tag counter already persisted
        log(f"ORDER ERROR {side} {symbol} tag={tag} {type(exc).__name__}: {exc}")
        return None
    state.orders_sent += 1
    state.save()
    order = accepted.get("order", {}) if isinstance(accepted, dict) else {}
    log(f"ORDER {side} {symbol} tag={tag} status={order.get('status')} "
        f"filled_qty={order.get('filled_qty')} avg={order.get('avg_fill_price')}")
    return accepted


def positions() -> dict[str, dict]:
    doc = api("/v1/positions")
    items = doc.get("items", doc if isinstance(doc, list) else [])
    out = {}
    for p in items or []:
        try:
            qty = float(p.get("qty") or 0)
        except (TypeError, ValueError):
            continue
        if qty != 0 and str(p.get("asset_class", "stock")) == "stock":
            out[str(p.get("symbol"))] = p
    return out


def fill_count() -> int:
    try:
        doc = api("/v1/fills")
        items = doc.get("items", doc if isinstance(doc, list) else [])
        return sum(1 for f in (items or [])
                   if f.get("asset_class") in (None, "stock"))
    except Exception as exc:
        log(f"fills read failed: {exc}")
        return -1


def equity() -> float:
    doc = api("/v1/account")
    return float(doc.get("equity") or 0)


def sell_all(state: State, extended: bool) -> None:
    for symbol, pos in positions().items():
        qty = float(pos.get("qty") or 0)
        if qty > 0:
            place(state, symbol, "sell", qty=qty, extended=extended)
            state.entries.pop(symbol, None)
    state.save()


def current_session(now: datetime):
    """(open, close, fill_target) for the live/next session, else None."""
    for open_, close, target in SESSIONS:
        if now < close + timedelta(hours=1):  # incl. extended flatten hour
            return open_, close, target
    return None


def tick(state: State, now: datetime) -> None:
    sess = current_session(now)
    if sess is None:
        return
    open_, close, fill_target = sess
    if now < open_:
        # between sessions: flat, wait (no stale extended fills);
        # heartbeat every ~30m so a live watchdog is visible in the log
        if int(now.timestamp()) % 1800 < POLL_SEC:
            log(f"waiting next session open={open_.isoformat()} "
                f"seq={state.seq} orders_sent={state.orders_sent}")
        return

    # new session bookkeeping
    key = open_.date().isoformat()
    if state.session_key != key:
        state.session_key = key
        state.day_done = False
        state.entries = {}
        try:
            state.session_start_equity = equity()
        except Exception:
            state.session_start_equity = 0.0
        state.save()
        log(f"session {key} open={open_.isoformat()} close={close.isoformat()} "
            f"start_equity={state.session_start_equity:.2f} "
            f"fill_target={fill_target}")

    flatten_from = close - timedelta(minutes=FLATTEN_MIN)
    if now >= flatten_from:
        held = positions()
        if held:
            log(f"flattening {sorted(held)} extended={now >= close}")
            sell_all(state, extended=now >= close)
        return
    if state.day_done:
        held = positions()
        if held:
            sell_all(state, extended=False)
        return

    eq = equity()
    if eq <= 0:
        log("equity unavailable")
        return
    if state.session_start_equity <= 0:
        state.session_start_equity = eq
        state.save()

    # daily split guards: bank a good day, contain a bad one
    day_ret = eq / state.session_start_equity - 1.0
    held = positions()
    if day_ret >= DAY_PROFIT_LOCK or day_ret <= DAY_LOSS_STOP:
        log(f"day guard tripped ret={day_ret:+.4%} equity={eq:.2f}; "
            f"flatten + stop for session")
        sell_all(state, extended=False)
        state.day_done = True
        state.save()
        return

    fills = fill_count()
    log(f"tick equity={eq:.2f} day_ret={day_ret:+.4%} held={sorted(held)} "
        f"fills={fills}/{fill_target} orders_sent={state.orders_sent}")

    quotes = {}
    for symbol in BASKET:
        q = quote(symbol)
        if q:
            quotes[symbol] = q
    if not quotes:
        log("no quotes this tick")
        return

    # exits first
    for symbol, pos in list(held.items()):
        entry = state.entries.get(symbol)
        mark = pos.get("mark_price")
        price = quotes.get(symbol, (float(mark) if mark else None,))[0]
        if not price:
            continue
        if not entry:  # adopted position (restart): anchor at mark
            entry = {"price": price, "ts": time.time(), "peak": 0.0}
            state.entries[symbol] = entry
            state.save()
        ret = price / float(entry["price"]) - 1.0
        entry["peak"] = max(float(entry.get("peak", 0.0)), ret)
        age = time.time() - float(entry["ts"])
        slope30 = quotes.get(symbol, (0, 0, 0, 0, 0))[2]
        reason = None
        if ret >= TP:
            reason = "tp"
        elif ret <= SL:
            reason = "sl"
        elif entry["peak"] >= TRAIL_ARM and ret <= entry["peak"] - TRAIL_GIVEBACK:
            reason = "trail"
        elif age > TIME_STOP_SEC:
            reason = "time"
        elif slope30 < -0.0015:
            reason = "flip"
        if reason:
            log(f"exit {symbol} {reason} ret={ret:+.4%} peak={entry['peak']:+.4%} "
                f"age={age/60:.0f}m slope30={slope30:+.4%}")
            place(state, symbol, "sell", qty=float(pos.get("qty") or 0))
            state.entries.pop(symbol, None)
            state.cooldowns[symbol] = time.time() + COOLDOWN_SEC
            state.save()
            held.pop(symbol, None)
        else:
            state.save()  # persist peak

    # entries
    if now < open_ + timedelta(seconds=OPEN_SKIP_SEC):
        return
    if now >= close - timedelta(minutes=ENTRY_CUTOFF_MIN):
        return
    spy = quotes.get("SPY")
    risk_off = bool(spy and spy[0] < spy[1] and spy[2] < 0)
    slope_bar = SLOPE30_MIN * (2.0 if risk_off else 1.0)
    clip_frac = CLIP_FRAC * (0.5 if risk_off else 1.0)
    insurance = (now >= close - timedelta(minutes=INSURANCE_MIN)
                 and 0 <= fills < fill_target)
    ranked = sorted(
        ((sym, q) for sym, q in quotes.items() if sym not in held),
        key=lambda kv: kv[1][2], reverse=True)
    for symbol, (last, day_open, slope30, slope10, mean_px) in ranked:
        if len(held) >= MAX_OPEN:
            break
        if state.cooldowns.get(symbol, 0) > time.time():
            continue
        momentum_ok = (last > day_open and last > mean_px
                       and slope30 > slope_bar and slope10 > 0)
        insurance_ok = insurance and symbol in ("SPY", "QQQ") and slope30 > -0.001
        if not (momentum_ok or insurance_ok):
            continue
        frac = clip_frac if momentum_ok else INSURANCE_FRAC
        notional = round(eq * frac, 2)
        if place(state, symbol, "buy", notional=notional):
            state.entries[symbol] = {"price": last, "ts": time.time(),
                                     "peak": 0.0}
            state.save()
            held[symbol] = {"qty": notional / last}
            log(f"entered {symbol} ~${notional} @~{last} slope30={slope30:+.4%} "
                f"risk_off={risk_off} insurance={insurance_ok and not momentum_ok}")


def selftest() -> int:
    assert len(SESSIONS) == 5
    assert SESSIONS[1][1].hour == 18  # 24 Dec early close 13:00 NY
    assert all(o < c for o, c, _ in SESSIONS)
    assert SESSIONS[-1][1] < DEADLINE
    assert [t for _, _, t in SESSIONS] == sorted(t for _, _, t in SESSIONS)
    assert CLIP_FRAC * MAX_OPEN <= 0.16
    probe = datetime(2026, 12, 24, 17, 0, tzinfo=timezone.utc)
    assert current_session(probe)[1] == SESSIONS[1][1]
    probe = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)  # weekend
    assert current_session(probe)[0] == SESSIONS[2][0]
    print("selftest OK: 5 sessions, early close, fill targets, gross cap")
    return 0


def main() -> int:
    if "--selftest" in sys.argv:
        return selftest()
    if not API_KEY:
        print("CT_API_KEY required", file=sys.stderr)
        return 2
    if len(COMMIT8) != 8:
        print("RACE_COMMIT8 must be 8 hex chars", file=sys.stderr)
        return 2
    state = State()
    log(f"bot start commit8={COMMIT8} seq={state.seq} basket={BASKET} "
        f"sessions={[o.date().isoformat() for o, _, _ in SESSIONS]}")
    while True:
        now = datetime.now(timezone.utc)
        if now >= DEADLINE:
            log("deadline reached; final flatten attempt then stop")
            try:
                sell_all(state, extended=True)
            except Exception as exc:
                log(f"final flatten failed: {exc}")
            return 0
        try:
            tick(state, now)
        except Exception as exc:
            log(f"tick error {type(exc).__name__}: {exc}")
        time.sleep(POLL_SEC)


if __name__ == "__main__":
    raise SystemExit(main())
