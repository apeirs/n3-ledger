"""Command line interface: n3-ledger export ADDRESS --from DATE --to DATE [--csv FILE] [--json FILE]."""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sys
import traceback
from typing import Any

from . import __version__
from .codec import format_amount, to_address
from .compare import Comparison, compare
from .ledger import LOG_CHECK, NOT_COMPARED, RANGE_CHECK, Check, Ledger, LedgerError, Row, build, events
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
def _tid(tid: str) -> str:
    return f" #{tid}" if tid else ""


def _payer(r: Row, led: Ledger) -> str:
    if r.fee_payer is None:
        return "(block)"
    return "self" if r.fee_payer == led.address else r.fee_payer


def ledger_dict(led: Ledger, cmp: Comparison | None = None) -> dict[str, Any]:
    def amounts(d: dict[str, int]) -> dict[str, str]:
        return {led.assets[a].symbol: led.assets[a].fmt(v) for a, v in d.items()}

    return {
        "tool": f"n3-ledger {__version__}",
        "address": led.address,
        "from": when(led.lo_ms),
        "to": when(led.hi_ms),
        "first_block": led.first_block,
        "last_block": led.last_block,
        "last_block_time": when(led.last_time) if led.last_time is not None else None,
        "range_is_over": not led.unfinished,
        "assets": {a.symbol: {"hash": a.hash, "decimals": a.decimals, "standard": "NEP-11" if a.nep11 else "NEP-17"}
                   for a in led.assets.values()},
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
                "transfers": [{"asset": led.assets[a].symbol, "amount": led.assets[a].fmt(v), "counterparty": c,
                               **({"token_id": t} if t else {})} for a, v, c, t in r.legs],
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
                **({"token_id": e.token_id} if e.token_id else {}),
            }
            for e in events(led)
        ],
        "checks": [{"name": c.name, "ok": c.ok, "detail": c.detail} for c in led.checks],
        **({"compare": {
            "file": cmp.path,
            "differences": [{"txid": d.txid, "block": d.block, "time": d.time, "asset": d.symbol, "what": d.what,
                             "chain": str(d.chain), "export": str(d.export), "note": d.note} for d in cmp.diffs],
            "fee_differences": cmp.fee_diffs,
        }} if cmp else {}),
    }


def _cell(text: str) -> str:
    """Symbols and counterparties come from outside: one that starts like a spreadsheet formula gets a leading apostrophe."""
    return "'" + text if text[:1] in tuple("=+-@\t\r\n") else text


def write_csv(led: Ledger, path: str) -> None:
    syms = [a.symbol for a in led.assets.values()]
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["block", "time_utc", "txid", "kind", *map(_cell, syms), "gas_claimed", "fee_paid_gas", "fee_payer",
                    "fee_paid_by_this_account", "transfers", "notes"])
        for r in led.rows:
            w.writerow([
                r.block, when(r.time), r.txid, r.kind,
                *[a.fmt(r.deltas.get(h, 0)) for h, a in led.assets.items()],
                _gas(r.claimed), _gas(r.fee), r.fee_payer or "",
                "yes" if r.fee_payer == led.address else "no",
                _cell("; ".join(f"{c} {_signed(led.assets[a].fmt(v))} {led.assets[a].symbol}{_tid(t)}"
                                for a, v, c, t in r.legs)),
                "; ".join(r.notes),
            ])


EVENT_COLUMNS = ["block", "time_utc", "txid", "event", "from", "to", "amount", "asset", "fee_gas", "fee_paid_by",
                 "notes", "token_id"]


def write_events_csv(led: Ledger, path: str) -> None:
    """One line per event (SENT, RECEIVED, GAS CLAIMED, GAS CREDITED, VOTE, FEE, BLOCK REWARD)."""
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(EVENT_COLUMNS)
        for e in events(led):
            a = led.assets.get(e.asset) if e.asset else None
            w.writerow([e.block, when(e.time), e.txid, e.event, _cell(e.sender), _cell(e.receiver),
                        a.fmt(e.amount) if a else "0", _cell(a.symbol) if a else "", _gas(e.fee), e.fee_paid_by, e.notes,
                        e.token_id])


def _check(c: Check) -> str:
    mark = {True: "ok  ", False: "FAIL", None: "skip"}[c.ok]
    return f"[{mark}] {c.name}: {c.detail}"


def _own_checks(led: Ledger) -> list[Check]:
    """The checks of the ledger itself: --compare is about the wallet's file."""
    return [c for c in led.checks if c.name != "compare"]


def _reconciles(led: Ledger) -> bool:
    own = _own_checks(led)
    return all(c.ok for c in own) and any(c.name.startswith("balance") for c in own)


def write_note(led: Ledger, path: str) -> str | None:
    """A CSV cannot say that its checks failed or were not made, so PATH.checks.txt beside it does. After a run that
    reconciles and whose last day is over there is none, but one that an earlier run left there is brought up to date."""
    note = path + ".checks.txt"
    if not os.path.isfile(path):  # /dev/stdout, a pipe
        return None
    if _reconciles(led) and not led.unfinished and not os.path.exists(note):
        return None
    own = _own_checks(led)
    if any(c.ok is False for c in own):
        verdict = "DOES NOT RECONCILE: this file does not match the chain. Do not use it as it is."
    elif _reconciles(led):
        verdict = "Checked: opening balance + rows = closing balance for every asset listed below."
    else:
        verdict = "UNVERIFIED: not everything was checked, so transfers may be missing or wrong in this file."
    lines = [f"{os.path.basename(path)}: Neo N3 account {led.address}, {when(led.lo_ms)} .. {when(led.hi_ms)}", "",
             verdict, "", *(" ".join(_check(c).splitlines()) for c in own)]
    if not any(c.name.startswith("balance") for c in own):
        lines.append("[skip] balances: not checked in this run")
    if led.unfinished and led.last_time is not None:
        lines.append(f"These dates were not over: complete at most up to {when(led.last_time)}.")
    with open(note, "w", encoding="utf-8", errors="backslashreplace") as fh:
        fh.write("\n".join([*lines, "", f"Written by n3-ledger {__version__}. Keep this note with the file.", ""]))
    return note


def print_comparison(cmp: Comparison, out: Any = None) -> None:
    p = lambda s="": print(s, file=out or sys.stdout)  # noqa: E731
    p(f"  compared with {cmp.path}: {cmp.lines} line(s), {cmp.txids} transaction(s)"
      + (f", {cmp.nep11} of them NEP-11" if cmp.nep11 else ""))
    block = [d for d in cmp.diffs if d.note == "block-level"]
    listed = [d for d in cmp.diffs if d.note != "block-level"]
    if listed:
        heads = ["block", "time (UTC)", "txid", "asset", "chain", "export", ""]
        table = [[f"{d.block:,}" if d.block else "", d.time, d.txid, d.symbol, _signed(f"{d.chain.normalize():f}"),
                  _signed(f"{d.export.normalize():f}"), " ".join(x for x in (d.what, d.note) if x)] for d in listed]
        widths = [max(len(str(x)) for x in col) for col in zip(heads, *table)]
        for line in [heads] + table:
            p("    " + "  ".join(str(x).rjust(w) if j in (0, 4, 5) else str(x).ljust(w)
                                for j, (x, w) in enumerate(zip(line, widths))).rstrip())
    for sym in sorted({d.symbol for d in block}):
        bs = [d for d in block if d.symbol == sym]
        total = _signed(f"{sum(d.chain for d in bs).normalize():f}")
        p(f"    missing: {len(bs)} block-level reward(s) or mint(s) of {sym}, {total} in total "
          f"(blocks {bs[0].block:,} .. {bs[-1].block:,}; listed in --json)")
    for f in cmp.fee_diffs:
        p(f"    fee differs: {f}")
    if cmp.fee_lines:
        p(f"  the export shows a network + system fee on {cmp.fee_lines} line(s); this account paid "
          f"{cmp.own_fees.normalize():f} GAS of it, once per transaction"
          + (f"; {cmp.other_fee_tx} transaction(s) ({cmp.other_fees.normalize():f} GAS) were paid by their sender, "
             f"not by this account" if cmp.other_fee_tx else ""))


def print_ledger(led: Ledger, out: Any = None, cmp: Comparison | None = None) -> None:
    out = out or sys.stdout
    p = lambda s="": print(s, file=out)  # noqa: E731
    # Windows writes cp1252 to a file or pipe, and PowerShell reads it with another code page
    dots = "…" if (getattr(out, "encoding", None) or "utf-8").lower().startswith("utf") else ".."
    p(f"n3-ledger {led.address}  {when(led.lo_ms)} .. {when(led.hi_ms)}")
    if led.first_block is None:
        p("  no blocks in this range")
    else:
        p(f"  blocks {led.first_block:,} .. {led.last_block:,}, {len(led.rows)} row(s) from {led.entries} "
          f"transfer-log entries")
        if led.unfinished:
            p(f"  these dates are not over: complete up to {when(led.last_time)}, the newest block")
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
            table.append([f"{r.block:,}", when(r.time), r.txid[:12] + dots + r.txid[-4:], r.kind]
                         + [_signed(led.assets[h].fmt(r.deltas.get(h, 0))) for h in moved]
                         + [_signed(_gas(r.claimed)), _gas(-r.fee) if r.fee else "0", _payer(r, led), party])
        widths = [max(len(str(x)) for x in col) for col in zip(heads, *table)]
        right = {0} | set(range(4, 4 + len(moved) + 2))
        for i, line in enumerate([heads] + table):
            cells = [str(x).rjust(w) if j in right else str(x).ljust(w)
                     for j, (x, w) in enumerate(zip(line, widths))]
            p("  " + "  ".join(cells).rstrip())
            legs = led.rows[i - 1].legs if i else []
            if len(legs) > 1 or any(leg[3] for leg in legs):  # each payment of a multi-transfer tx; NFT ids
                indent = " " * (2 + sum(widths[:3]) + 6)
                for a, v, c, t in legs:
                    p(f"{indent}{_signed(led.assets[a].fmt(v)):>12} {led.assets[a].symbol:<5} {c}{_tid(t)}")
        p()
        fees = sum(r.fee for r in led.rows)
        claims = sum(r.claimed for r in led.rows)
        p(f"  fees paid by this account {_gas(fees)} GAS, GAS claimed {_gas(claims)}")
    if cmp:
        p()
        print_comparison(cmp, out)
    for c in led.checks:
        p(f"  {_check(c)}")
    if _reconciles(led):
        p("  balances reconcile: opening + rows = closing for every asset listed above"
          + (", and every NFT moved is where the rows say"
             if any(c.name == "nft owners" and NOT_COMPARED not in c.detail for c in led.checks) else ""))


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
        address = to_address(args.address)
    except ValueError:
        pass  # build() says what is wrong with it
    else:
        if address != args.address.strip():  # an address of another chain also has 40 hex digits: say whose history this is
            _stderr(f"note: {args.address.strip()} was read as a script hash: this is the history of the Neo N3 account {address}")
    try:
        led = build(rpc, args.address, args.start, args.end, check=not args.no_check, progress=progress)
    except (LedgerError, RpcError) as exc:
        _stderr(f"error: {exc}")
        return EXIT_ERROR
    except (TypeError, ValueError, LookupError, AttributeError, ArithmeticError) as exc:  # an answer in a form no node gives
        at = traceback.extract_tb(exc.__traceback__)[-1]  # or a mistake in this program, so say where
        _stderr(f"error: a node's answer could not be read ({type(exc).__name__} in {os.path.basename(at.filename)} line "
                f"{at.lineno}: {exc}). No CSV or JSON was written. Try again later or with another node (--rpc URL); if it stays, "
                "it may be a mistake in n3-ledger: please report it with this message")
        return EXIT_ERROR
    finally:
        if args.record and isinstance(rpc, RecordingRpc):
            rpc.save(args.record)
    cmp = None
    gaps = [c.name for c in led.checks if c.name in (LOG_CHECK, RANGE_CHECK)]
    if args.compare and gaps:  # a transfer this node misses would look like a mistake in the wallet's export
        led.checks.append(Check("compare", None, f"not done on this node (see {gaps[-1]})"))
    elif args.compare:
        try:
            cmp = compare(led, args.compare)
        except (OSError, ValueError) as exc:
            _stderr(f"error: {exc}")
            return EXIT_ERROR
    for path, write in ((args.csv, write_csv), (args.events, write_events_csv)):
        if path:
            try:
                write(led, path)
            except OSError as exc:
                _stderr(f"error: could not write {path}: {exc}")
                return EXIT_ERROR
            progress(f"wrote {path}")
            try:
                note = write_note(led, path)
            except OSError as exc:
                _stderr(f"warning: could not write the check results beside {path}: {exc}")
            else:
                if note:
                    progress(f"wrote {note}: the result of the checks, keep it with {path}")
    if args.json:
        try:
            with open(args.json, "w", encoding="utf-8") as fh:
                json.dump(ledger_dict(led, cmp), fh, indent=1)
                fh.write("\n")
        except OSError as exc:
            _stderr(f"error: could not write {args.json}: {exc}")
            return EXIT_ERROR
        progress(f"wrote {args.json}")
    print_ledger(led, cmp=cmp)
    if cmp and (cmp.diffs or cmp.fee_diffs):
        _stderr(f"error: {args.compare} differs from the chain (see above)")
    if not all(c.ok is not False for c in led.checks if c.name != "compare"):
        _stderr("error: the ledger does not reconcile with the chain; do not use it as-is (see [FAIL] above)")
        return EXIT_CHECK_FAILED
    if not led.ok():
        return EXIT_CHECK_FAILED
    if (gaps or not args.no_check) and not led.verified():
        _stderr("warning: " + ("this node's transfer log can miss transfers" if LOG_CHECK in gaps
                               else "this node has not all blocks of these dates" if gaps
                               else "not everything could be verified on this node") + " (see [skip] above)")
        return EXIT_ERROR
    return EXIT_OK


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="n3-ledger", description="Per-account Neo N3 ledger export with fee payer, "
                                 "claimed GAS, votes and a balance check, from public RPC.")
    ap.add_argument("--version", action="version", version=f"n3-ledger {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)
    ex = sub.add_parser("export", help="one row per transaction for an account and date range")
    ex.add_argument("address", help="N... address or 0x script hash")
    ex.add_argument("--from", dest="start", required=True, help="first day, YYYY-MM-DD (UTC)")
    ex.add_argument("--to", dest="end", required=True, help="last day, YYYY-MM-DD (UTC, inclusive)")
    ex.add_argument("--csv", help="write rows to this CSV file; when a check failed or was not made, "
                    "FILE.checks.txt beside it says so (also for --events)")
    ex.add_argument("--events", metavar="FILE", help="write one line per event (SENT, RECEIVED, GAS CLAIMED, "
                    "GAS CREDITED, VOTE, FEE) to this CSV file; fees only on the line of a transaction this "
                    "account paid for")
    ex.add_argument("--json", help="write rows, balances and checks to this JSON file")
    ex.add_argument("--compare", metavar="FILE", help="check a Neon Wallet CSV export of the same account and "
                    "dates against the chain: transactions or amounts it misses or misstates (exit code 1)")
    ex.add_argument("--no-check", action="store_true", help="skip the opening/closing balance check")
    ex.add_argument("--network", default="mainnet", help="mainnet (default) or testnet")
    ex.add_argument("--rpc", action="append", help="RPC URL (NeoGo node; repeat for failover)")
    ex.add_argument("--timeout", type=float, default=30.0)
    ex.add_argument("-q", "--quiet", action="store_true", help="no progress on stderr")
    ex.add_argument("--record", help=argparse.SUPPRESS)  # save every RPC answer as a test fixture
    ex.add_argument("--replay", help=argparse.SUPPRESS)  # answer from a recorded fixture, offline
    args = ap.parse_args(argv)
    if isinstance(sys.stdout, io.TextIOWrapper):  # a token symbol that this output cannot show must not end the run
        sys.stdout.reconfigure(errors="backslashreplace")
    try:
        return cmd_export(args)
    except KeyboardInterrupt:
        return 130
