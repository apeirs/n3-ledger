"""Command line interface: n3-ledger export ADDRESS --from DATE --to DATE [--csv FILE] [--json FILE]."""

from __future__ import annotations

import argparse
import csv
import json
import sys
from typing import Any

from . import __version__
from .codec import format_amount
from .ledger import Ledger, LedgerError, Row, build, events
from .rpc import RecordingRpc, ReplayRpc, Rpc, RpcError
from .timefind import when

EXIT_OK, EXIT_CHECK_FAILED, EXIT_ERROR = 0, 1, 2
GAS_DECIMALS = 8


def _gas(raw: int) -> str:
    return format_amount(raw, GAS_DECIMALS)


def _signed(s: str) -> str:
    return s if s.startswith("-") or s == "0" else "+" + s


def _stderr(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


# -- output ------------------------------------------------------------------------------
def _payer(r: Row, led: Ledger) -> str:
    if r.fee_payer is None:
        return "(block)"
    return "self" if r.fee_payer == led.address else r.fee_payer


def ledger_dict(led: Ledger) -> dict[str, Any]:
    def amounts(d: dict[str, int]) -> dict[str, str]:
        return {led.assets[a].symbol: led.assets[a].fmt(v) for a, v in d.items()}

    return {
        "tool": f"n3-ledger {__version__}",
        "address": led.address,
        "from": when(led.lo_ms),
        "to": when(led.hi_ms),
        "first_block": led.first_block,
        "last_block": led.last_block,
        "assets": {a.symbol: {"hash": a.hash, "decimals": a.decimals} for a in led.assets.values()},
        "opening": {led.assets[a].symbol: (None if v is None else led.assets[a].fmt(v)) for a, v in led.opening.items()},
        "closing": {led.assets[a].symbol: (None if v is None else led.assets[a].fmt(v)) for a, v in led.closing.items()},
        "rows": [
            {
                "block": r.block,
                "time": when(r.time),
                "txid": r.txid,
                "kind": r.kind,
                "deltas": amounts(r.deltas),
                "gas_claimed": _gas(r.claimed),
                "fee_paid": _gas(r.fee),
                "fee_payer": r.fee_payer,
                "fee_paid_by_this_account": r.fee_payer == led.address,
                "net": {led.assets[a].symbol: led.assets[a].fmt(r.net(a)) for a in led.assets if r.net(a)},
                "counterparties": r.counterparties,
                "transfers": [{"asset": led.assets[a].symbol, "amount": led.assets[a].fmt(v), "counterparty": c}
                              for a, v, c in r.legs],
                "vmstate": r.vmstate,
                "notes": r.notes,
            }
            for r in led.rows
        ],
        "events": [
            {
                "block": e.block,
                "time": when(e.time),
                "txid": e.txid,
                "event": e.event,
                "from": e.sender,
                "to": e.receiver,
                "amount": led.assets[e.asset].fmt(e.amount) if e.asset else "0",
                "asset": led.assets[e.asset].symbol if e.asset else "",
                "fee_gas": _gas(e.fee),
                "fee_paid_by": e.fee_paid_by,
                "notes": e.notes,
            }
            for e in events(led)
        ],
        "checks": [{"name": c.name, "ok": c.ok, "detail": c.detail} for c in led.checks],
    }


def write_csv(led: Ledger, path: str) -> None:
    syms = [a.symbol for a in led.assets.values()]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["block", "time_utc", "txid", "kind", *syms, "gas_claimed", "fee_paid_gas", "fee_payer",
                    "fee_paid_by_this_account", "transfers", "notes"])
        for r in led.rows:
            w.writerow([
                r.block, when(r.time), r.txid, r.kind,
                *[a.fmt(r.deltas.get(h, 0)) for h, a in led.assets.items()],
                _gas(r.claimed), _gas(r.fee), r.fee_payer or "",
                "yes" if r.fee_payer == led.address else "no",
                "; ".join(f"{c} {_signed(led.assets[a].fmt(v))} {led.assets[a].symbol}" for a, v, c in r.legs),
                "; ".join(r.notes),
            ])


EVENT_COLUMNS = ["block", "time_utc", "txid", "event", "from", "to", "amount", "asset", "fee_gas", "fee_paid_by",
                 "notes"]


def write_events_csv(led: Ledger, path: str) -> None:
    """One line per event (SENT, RECEIVED, GAS CLAIMED, GAS CREDITED, VOTE, FEE, BLOCK REWARD)."""
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(EVENT_COLUMNS)
        for e in events(led):
            a = led.assets.get(e.asset) if e.asset else None
            w.writerow([e.block, when(e.time), e.txid, e.event, e.sender, e.receiver,
                        a.fmt(e.amount) if a else "0", a.symbol if a else "", _gas(e.fee), e.fee_paid_by, e.notes])


def print_ledger(led: Ledger, out: Any = None) -> None:
    out = out or sys.stdout
    p = lambda s="": print(s, file=out)  # noqa: E731
    p(f"n3-ledger {led.address}  {when(led.lo_ms)} .. {when(led.hi_ms)}")
    if led.first_block is None:
        p("  no blocks in this range")
    else:
        p(f"  blocks {led.first_block:,} .. {led.last_block:,}, {len(led.rows)} row(s) from {led.entries} "
          f"transfer-log entries")
        p()
        moved = [h for h in led.assets if any(r.deltas.get(h) for r in led.rows)]
        heads = ["block", "time (UTC)", "txid", "kind"] + [led.assets[h].symbol for h in moved] + \
            ["GAS claimed", "fee paid", "fee payer", "counterparty"]
        table = []
        for r in led.rows:
            party = r.counterparties[0] if r.counterparties else ""
            if len(r.counterparties) > 1:
                party += f" +{len(r.counterparties) - 1}"
            party = "  ".join(x for x in (party, "; ".join(r.notes)) if x)
            table.append([f"{r.block:,}", when(r.time), r.txid[:12] + "…" + r.txid[-4:], r.kind]
                         + [_signed(led.assets[h].fmt(r.deltas.get(h, 0))) for h in moved]
                         + [_signed(_gas(r.claimed)), _gas(-r.fee) if r.fee else "0", _payer(r, led), party])
        widths = [max(len(str(x)) for x in col) for col in zip(heads, *table)]
        right = {0} | set(range(4, 4 + len(moved) + 2))
        for i, line in enumerate([heads] + table):
            cells = [str(x).rjust(w) if j in right else str(x).ljust(w)
                     for j, (x, w) in enumerate(zip(line, widths))]
            p("  " + "  ".join(cells).rstrip())
            legs = led.rows[i - 1].legs if i else []
            if len(legs) > 1:  # show each payment of a multi-transfer transaction
                indent = " " * (2 + sum(widths[:3]) + 6)
                for a, v, c in legs:
                    p(f"{indent}{_signed(led.assets[a].fmt(v)):>12} {led.assets[a].symbol:<5} {c}")
        p()
        fees = sum(r.fee for r in led.rows)
        claims = sum(r.claimed for r in led.rows)
        p(f"  fees paid by this account {_gas(fees)} GAS, GAS claimed {_gas(claims)}")
    for c in led.checks:
        mark = {True: "ok  ", False: "FAIL", None: "skip"}[c.ok]
        p(f"  [{mark}] {c.name}: {c.detail}")
    if led.checks and led.ok() and any(c.name.startswith("balance") for c in led.checks) and led.verified():
        p("  balances reconcile: opening + rows = closing for every asset")


# -- commands ------------------------------------------------------------------------------
def _rpc(args: argparse.Namespace) -> Any:
    if args.replay:
        return ReplayRpc.load(args.replay)
    inner = Rpc.for_network(args.network, args.rpc or [], timeout=args.timeout)
    return RecordingRpc(inner) if args.record else inner


def cmd_export(args: argparse.Namespace) -> int:
    rpc = _rpc(args)
    progress = (lambda _m: None) if args.quiet else _stderr
    try:
        led = build(rpc, args.address, args.start, args.end, check=not args.no_check, progress=progress)
    except (LedgerError, RpcError, KeyError) as exc:
        _stderr(f"error: {exc}")
        return EXIT_ERROR
    finally:
        if args.record and isinstance(rpc, RecordingRpc):
            rpc.save(args.record)
    if args.csv:
        write_csv(led, args.csv)
        progress(f"wrote {args.csv}")
    if args.events:
        write_events_csv(led, args.events)
        progress(f"wrote {args.events}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as fh:
            json.dump(ledger_dict(led), fh, indent=1)
            fh.write("\n")
        progress(f"wrote {args.json}")
    print_ledger(led)
    if not led.ok():
        _stderr("error: the ledger does not reconcile with the chain; do not use it as-is (see [FAIL] above)")
        return EXIT_CHECK_FAILED
    if not args.no_check and not led.verified():
        _stderr("warning: some balances could not be verified on this node (see [skip] above)")
        return EXIT_ERROR
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="n3-ledger", description="Per-account Neo N3 ledger export with fee payer, "
                                 "claimed GAS, votes and a balance check, from public RPC.")
    ap.add_argument("--version", action="version", version=f"n3-ledger {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ex = sub.add_parser("export", help="one row per transaction for an account and date range")
    ex.add_argument("address", help="N… address or 0x script hash")
    ex.add_argument("--from", dest="start", required=True, help="first day, YYYY-MM-DD (UTC)")
    ex.add_argument("--to", dest="end", required=True, help="last day, YYYY-MM-DD (UTC, inclusive)")
    ex.add_argument("--csv", help="write rows to this CSV file")
    ex.add_argument("--events", metavar="FILE", help="write one line per event (SENT, RECEIVED, GAS CLAIMED, "
                    "GAS CREDITED, VOTE, FEE) to this CSV file; fees only on the line of a transaction this "
                    "account paid for")
    ex.add_argument("--json", help="write rows, balances and checks to this JSON file")
    ex.add_argument("--no-check", action="store_true", help="skip the opening/closing balance check")
    ex.add_argument("--network", default="mainnet", help="mainnet (default) or testnet")
    ex.add_argument("--rpc", action="append", help="RPC URL (NeoGo node; repeat for failover)")
    ex.add_argument("--timeout", type=float, default=30.0)
    ex.add_argument("-q", "--quiet", action="store_true", help="no progress on stderr")
    ex.add_argument("--record", help=argparse.SUPPRESS)  # save every RPC answer as a test fixture
    ex.add_argument("--replay", help=argparse.SUPPRESS)  # answer from a recorded fixture, offline
    args = ap.parse_args(argv)
    try:
        return cmd_export(args)
    except KeyboardInterrupt:
        return 130
