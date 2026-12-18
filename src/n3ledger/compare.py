"""Compare a wallet's CSV export with the chain ledger: which transactions or amounts it misses or misstates.

The input is the CSV that Neon Wallet's "Export CSV" writes (the COZ activity-history export, `;`-separated:
Date;Block;Transaction ID;Transaction Sender;Network fee;System fee;Contract name;Contract hash;From;To;Amount;
Token ID;Standards). Each line is one token movement with an unsigned amount; From/To give the direction. Amounts
are compared per transaction and token, as the change of this account's balance without fees
(CityOfZion/neon-wallet-desktop#440: transactions and parts of transactions missing depending on the window).
NEP-11 lines are also compared by token id: per transaction and contract, the export's (token id, direction) pairs
must be the chain's.
"""

from __future__ import annotations

import base64
import binascii
import csv
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from .ledger import GAS, Check, Ledger
from .timefind import parse_day, when

NEON_COLUMNS = ("Date", "Transaction ID", "Transaction Sender", "Network fee", "System fee", "Contract hash",
                "From", "To", "Amount")


@dataclass
class Diff:
    txid: str
    block: int | None
    time: str
    symbol: str
    chain: Decimal  # change of this account's balance in the ledger (transfers + claimed GAS, no fee)
    export: Decimal  # the same, summed from the export's lines
    what: str  # "missing" (transaction not in the export), "differs", "extra" (not in the ledger)
    note: str = ""


@dataclass
class Comparison:
    path: str
    lines: int = 0
    txids: int = 0
    nep11: int = 0  # NEP-11 lines (compared per contract by amount, and by token id and direction)
    diffs: list[Diff] = field(default_factory=list)
    fee_lines: int = 0  # export lines that show a fee
    own_fees: Decimal = Decimal(0)  # fees shown for transactions this account sent
    other_fee_tx: int = 0  # transactions with a fee in the export that someone else paid
    other_fees: Decimal = Decimal(0)
    fee_diffs: list[str] = field(default_factory=list)


def _dec(s: str, what: str, n: int) -> Decimal:
    try:
        return Decimal(s or "0")
    except InvalidOperation:
        raise ValueError(f"line {n}: {what} is not a number: {s!r}") from None


def read_neon_csv(path: str) -> list[dict[str, str]]:
    with open(path, newline="", encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh, delimiter=";")
        cols = reader.fieldnames or []
        # a short line (fields cut off) gets "" for what it lacks, so it is compared, not dropped
        rows = [{k: (v or "").strip() for k, v in r.items() if k is not None} for r in reader]
    missing = [c for c in NEON_COLUMNS if c not in cols]
    if missing:
        raise ValueError(f"{path}: not a Neon Wallet CSV export (no column {', '.join(missing)})")
    return rows


def compare(led: Ledger, path: str) -> Comparison:
    """Diff the export at `path` against the ledger and append a "compare" check to it."""
    me = led.address
    cmp = Comparison(path)
    export: dict[tuple[str, str], Decimal] = {}  # (txid, asset) -> signed change for this account
    export_ids: dict[tuple[str, str], Counter] = {}  # (txid, NEP-11 asset) -> (token id hex, +1 in / -1 out)
    meta: dict[str, tuple[str, str]] = {}  # txid -> (time, block)
    fees: dict[str, tuple[str, Decimal]] = {}  # txid -> (sender, network + system fee)
    for n, line in enumerate(read_neon_csv(path), start=2):
        cmp.lines += 1
        txid = line["Transaction ID"].lower()
        tid = line.get("Token ID")
        if tid:
            cmp.nep11 += 1
        meta.setdefault(txid, (line["Date"], line.get("Block", "")))
        fee = _dec(line["Network fee"], "Network fee", n) + _dec(line["System fee"], "System fee", n)
        if fee:
            cmp.fee_lines += 1
            fees[txid] = (line["Transaction Sender"], fee)
        amount = _dec(line["Amount"], "Amount", n)
        sign = (line["To"] == me) - (line["From"] == me)
        key = (txid, line["Contract hash"].lower())
        export[key] = export.get(key, Decimal(0)) + sign * amount
        if tid and sign:
            export_ids.setdefault(key, Counter())[(_hex_id(tid), sign)] += 1
    cmp.txids = len(meta)

    sym = {h: a.symbol for h, a in led.assets.items()}
    rows = {r.txid: r for r in led.rows}

    def diff(r, a: str, c: Decimal, e: Decimal, what: str, note: str = "") -> None:
        cmp.diffs.append(Diff(r.txid, r.block, when(r.time), sym.get(a, a), c, e, what, note))

    for r in led.rows:
        amounts = {a: Decimal(r.deltas.get(a, 0) + (r.claimed if a == GAS else 0)).scaleb(-x.decimals)
                   for a, x in led.assets.items()}
        if r.txid not in meta:
            note = "block-level" if r.fee_payer is None else ""
            for a, c in amounts.items():
                if c:
                    diff(r, a, c, Decimal(0), "missing", note)
            if r.fee and not any(amounts.values()):  # moved no token, but the fee left the account
                diff(r, GAS, Decimal(-r.fee).scaleb(-led.assets[GAS].decimals), Decimal(0), "missing", "fee only")
            continue
        for a in list(amounts) + sorted(k[1] for k in export if k[0] == r.txid and k[1] not in amounts):
            c, e = amounts.get(a, Decimal(0)), export.pop((r.txid, a), Decimal(0))
            if c != e:
                diff(r, a, c, e, "differs")
                continue
            chain_ids = Counter((t, 1 if v > 0 else -1) for x, v, _p, t in r.legs if x == a and t)
            got = export_ids.get((r.txid, a), Counter())
            if (chain_ids or got) and chain_ids != got:
                diff(r, a, c, e, "differs", f"token id: chain {_ids(chain_ids)}, export {_ids(got)}")
    for (txid, a), e in export.items():  # transactions the ledger does not have
        if e:
            t, b = meta[txid]
            cmp.diffs.append(Diff(txid, int(b) if b.isdigit() else None, t, sym.get(a, a), Decimal(0), e, "extra",
                                  "" if _inside(t, led) else "outside --from/--to"))
    cmp.diffs.sort(key=lambda d: (d.block or 0, d.txid))

    gas = led.assets[GAS]
    for txid, (sender, fee) in fees.items():
        r = rows.get(txid)
        if sender == me:
            cmp.own_fees += fee
            if r is not None and Decimal(r.fee).scaleb(-gas.decimals) != fee:
                cmp.fee_diffs.append(f"{txid}: export shows fee {fee}, chain {gas.fmt(r.fee)}")
        else:
            cmp.other_fee_tx += 1
            cmp.other_fees += fee

    missing = len({d.txid for d in cmp.diffs if d.what == "missing"})
    differs = len({d.txid for d in cmp.diffs if d.what == "differs"})
    extra = len({d.txid for d in cmp.diffs if d.what == "extra"})
    outside = len({d.txid for d in cmp.diffs if d.note == "outside --from/--to"})
    if cmp.diffs or cmp.fee_diffs:
        detail = (f"{missing} transaction(s) of the chain missing from the export, {differs} with a different "
                  f"amount{' or NFT token id' if cmp.nep11 else ''}, {extra} in the export but not in the ledger"
                  + (f" ({outside} outside --from/--to)" if outside else "")
                  + (f", {len(cmp.fee_diffs)} own fee(s) differ" if cmp.fee_diffs else ""))
        led.checks.append(Check("compare", False, detail))
    else:
        led.checks.append(Check("compare", True, f"{cmp.txids} transaction(s), {cmp.lines} line(s): "
                                                 "every amount" + (" and NFT token id" if cmp.nep11 else "")
                                                 + " matches the chain"))
    return cmp


def _ids(ids: Counter) -> str:
    return " ".join(f"{'+' if d > 0 else '-'}#{t}" for t, d in sorted(ids.elements())) or "none"


def _hex_id(tid: str) -> str:
    """Neon's Token ID (base64, as the RPC gives it) as hex, like the ledger; an undecodable one stays as it is."""
    try:
        return base64.b64decode(tid, validate=True).hex()
    except (binascii.Error, ValueError):
        return tid


def _inside(t: str, led: Ledger) -> bool:
    try:
        ms = parse_day(t)
    except ValueError:
        return True
    return led.lo_ms <= ms <= led.hi_ms
