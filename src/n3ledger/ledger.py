"""Build one account's ledger for a date range: one row per transaction, fees attributed, balances reconciled.

Sources, all public JSON-RPC:
- getnep17transfers and getnep11transfers (NeoGo's transfer logs), in windows of at most 30 days and pages of
  1,000 entries;
- fee burns: the GAS a sender pays is burnt in the block's OnPersist step, so the log shows it with the BLOCK hash
  as "txhash". getblock on that block finds the account's own transactions and their sysfee + netfee;
- getrawtransaction for the sender (= fee payer) of every other transaction;
- getapplicationlog of the account's own transactions, to find votes and faulted transactions;
- invokefunctionhistoric balanceOf before the first and after the last block, to check that nothing is missing,
  and ownerOf after the last block for every NFT token id the range moved (expected from its last move).
"""

from __future__ import annotations

import base64
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable

from .codec import address_to_le, b64e, format_amount, stack_value, to_address, to_hash
from .rpc import RpcError, log_gaps
from .timefind import block_span, day_range, when, windows

NEO = "0xef4073a0f2b305a38ec4050e4d3d28bc40ea63f5"
GAS = "0xd2a4cff31913016155e38e474a2c06d08be276cf"
PAGE = 1000  # NeoGo's maximum page size for getnep17transfers / getnep11transfers
NFT_LIST_MAX = 100  # NeoGo's default MaxNEP11Tokens: getnep11balances stops there, in no fixed contract order
NOBODY = to_address("0x" + b"n3-ledger no account".hex())  # a contract that gives this account a balance invents them
WINDOW_DAYS = 30

LOG_CHECK = "transfer log"  # only there when a node's log cannot be trusted
RANGE_CHECK = "range"  # only there when the node has no block in the range, or not all of them yet

KINDS = ("transfer", "claim", "vote", "fee-only", "other")


class LedgerError(Exception):
    """The ledger could not be built (bad input, node error, or a node that does not page)."""


@dataclass
class Asset:
    hash: str
    symbol: str
    decimals: int
    nep11: bool = False  # an NFT contract: amounts count tokens (or token fractions), each leg has a token id
    known: bool = True  # False: the contract gave no usable symbol and decimals, so amounts are in smallest units

    def fmt(self, raw: int) -> str:
        return format_amount(raw, self.decimals)


@dataclass
class Row:
    """One transaction (or one block-level event) as it touched the account."""

    block: int
    time: int  # ms
    txid: str
    kind: str = "other"
    fee_payer: str | None = None  # the transaction's sender; None for block-level rows
    fee: int = 0  # GAS (datoshi) this account paid for the transaction
    claimed: int = 0  # GAS minted to this account by NEO's reward distribution in this transaction
    deltas: dict[str, int] = field(default_factory=dict)  # asset -> transfers in minus out (no fee, no claim)
    counterparties: list[str] = field(default_factory=list)
    legs: list[tuple[str, int, str, str]] = field(default_factory=list)  # (asset, signed amount, counterparty,
    # NEP-11 token id as hex, "" for NEP-17)
    notes: list[str] = field(default_factory=list)
    vmstate: str | None = None

    def net(self, asset: str) -> int:
        """Change of this account's balance of `asset` caused by this row."""
        n = self.deltas.get(asset, 0)
        if asset == GAS:
            n += self.claimed - self.fee
        return n


@dataclass
class Check:
    name: str
    ok: bool | None  # None = could not be checked
    detail: str


@dataclass
class Ledger:
    address: str
    lo_ms: int
    hi_ms: int
    first_block: int | None = None
    last_block: int | None = None
    first_time: int | None = None
    last_time: int | None = None
    rows: list[Row] = field(default_factory=list)
    assets: dict[str, Asset] = field(default_factory=dict)
    opening: dict[str, int | None] = field(default_factory=dict)
    closing: dict[str, int | None] = field(default_factory=dict)
    checks: list[Check] = field(default_factory=list)
    entries: int = 0  # raw transfer-log entries read
    unfinished: bool = False  # the range ends in the future, so more may still happen in it

    def ok(self) -> bool:
        return all(c.ok is not False for c in self.checks)

    def verified(self) -> bool:
        return all(c.ok is True for c in self.checks)


# -- fetching ------------------------------------------------------------------------------
def fetch_transfers(rpc: Any, address: str, lo_ms: int, hi_ms: int,
                    progress: Callable[[str], None] = lambda _m: None,
                    method: str = "getnep17transfers") -> list[dict[str, Any]]:
    """Every transfer-log entry in [lo_ms, hi_ms], each tagged with "dir": "sent" or "received"."""
    std = "NEP-11" if method == "getnep11transfers" else "NEP-17"
    out: list[dict[str, Any]] = []
    for ws, we in windows(lo_ms, hi_ms, WINDOW_DAYS):
        page, prev = 0, None
        while True:
            res = rpc.call(method, [address, ws, we, PAGE, page])
            sent, recv = res.get("sent") or [], res.get("received") or []
            if page and (sent, recv) == prev:
                raise LedgerError(f"the node ignores the page parameter of {method}; use a NeoGo node (--rpc)")
            prev = (sent, recv)
            out += [dict(e, dir="sent") for e in sent] + [dict(e, dir="received") for e in recv]
            n = len(sent) + len(recv)
            progress(f"  {std} transfers {when(ws)[:10]}..{when(we)[:10]} page {page}: {n} entries")
            if n < PAGE:
                break
            page += 1
    return out


def _batch(rpc: Any, method: str, params: list[list[Any]]) -> list[Any]:
    res = rpc.batch([(method, p) for p in params]) if params else []
    for p, r in zip(params, res):
        if isinstance(r, RpcError):
            raise LedgerError(f"{method} {p[0]}: {r}")
    return res


def _asset_info(rpc: Any, hashes: list[str], nep11: set[str]) -> dict[str, Asset]:
    reqs = []
    for h in hashes:
        reqs += [("invokefunction", [h, "symbol", []]), ("invokefunction", [h, "decimals", []])]
    res = rpc.batch(reqs) if reqs else []
    out = {}
    for i, h in enumerate(hashes):
        sym_r, dec_r = res[2 * i], res[2 * i + 1]
        try:
            sym = stack_value(sym_r["stack"][0]).decode("utf-8", "replace")
            dec = stack_value(dec_r["stack"][0])
            if type(dec) is not int or not 0 <= dec <= 255:
                raise ValueError("decimals is not a small Integer")
        except (TypeError, KeyError, IndexError, ValueError, AttributeError):
            sym, dec = h[:10], None
        out[h] = Asset(h, sym, dec or 0, h in nep11, dec is not None)
    # Any contract may call itself "GAS". A symbol that is also NEO's, GAS's or another token's here, or that is not
    # printable ASCII as NEP-17 asks (so it can look like another), gets the contract hash.
    seen = Counter(a.symbol.upper() for a in out.values() if a.hash not in (NEO, GAS)) + Counter({"NEO": 1, "GAS": 1})
    for a in [a for a in out.values() if a.hash not in (NEO, GAS)]:
        if seen[a.symbol.upper()] > 1 or not re.fullmatch(r"[!-~]+", a.symbol):
            a.symbol = f"{a.symbol} {a.hash}"
    return out


def _integer(item: dict[str, Any]) -> int | None:
    """A balance as the VM would read it (Integer, or up to 32 little-endian bytes); None if it is not a number."""
    v = stack_value(item)
    if type(v) is int:
        return v
    return int.from_bytes(v, "little", signed=True) if isinstance(v, bytes) and len(v) <= 32 else None


def _balances(rpc: Any, height: int, address: str, assets: list[str], opening: bool) -> dict[str, int | str]:
    """balanceOf for each asset after block `height`; an error message string where the node could not say.

    A token that was not deployed yet at the opening block held nothing then, so that counts as 0. One that is gone
    at the closing block (destroyed) cannot be checked."""
    if height < 0:
        return {a: 0 for a in assets}
    acct = {"type": "Hash160", "value": to_hash(address)}
    try:
        res = rpc.batch([("invokefunctionhistoric", [height, a, "balanceOf", [acct]]) for a in assets])
    except RpcError as exc:  # the whole batch was refused
        res = [exc] * len(assets)
    out: dict[str, int | str] = {}
    for a, r in zip(assets, res):
        if isinstance(r, RpcError) and r.code == -32601:
            out[a] = "this node has no invokefunctionhistoric, which only NeoGo serves; use a NeoGo node such as the default"
        elif isinstance(r, RpcError):
            out[a] = f"invokefunctionhistoric failed: {r}"
        elif r.get("state") != "HALT" or not r.get("stack"):
            exc = str(r.get("exception"))
            if f"called contract {a[2:]} not found" in exc:
                out[a] = 0 if opening else f"the token contract no longer exists at block {height:,}"
            else:
                out[a] = f"balanceOf faulted: {exc}"
        else:
            n = _integer(r["stack"][0])
            out[a] = f"balanceOf gave {r['stack'][0].get('type')}, not a number" if n is None else n
    return out


# -- building ------------------------------------------------------------------------------
def build(rpc: Any, ref: str, start: str, end: str, check: bool = True,
          progress: Callable[[str], None] = lambda _m: None) -> Ledger:
    try:
        address = to_address(ref)
        lo_ms, hi_ms = day_range(start, end)
    except ValueError as exc:
        raise LedgerError(str(exc)) from None
    led = Ledger(address, lo_ms, hi_ms)
    me_b64 = b64e(address_to_le(address))

    now = rpc.now_ms()  # before the newest block is asked for: that block may be older than the end, not the node late
    span = block_span(rpc, lo_ms, hi_ms)
    if span is None:
        led.checks.append(Check(RANGE_CHECK, None, "no blocks in this date range"))
        return led
    led.first_block, led.first_time, led.last_block, led.last_time, led.unfinished = span
    if led.unfinished and now is not None and now > hi_ms:  # the dates are over, but this node has not got there yet
        led.unfinished = False
        led.checks.append(Check(RANGE_CHECK, None, f"these dates are over, but this node's newest block is from "
                                f"{when(led.last_time)}: anything later is missing; try again or use another node"))
    progress(f"blocks {led.first_block:,}..{led.last_block:,} ({when(led.first_time)} .. {when(led.last_time)})")

    entries = fetch_transfers(rpc, address, led.first_time, led.last_time, progress)
    nfts = fetch_transfers(rpc, address, led.first_time, led.last_time, progress, "getnep11transfers")
    for e in nfts:
        e["tokenid"] = (e.get("tokenid") or "").lower()
    entries += nfts
    led.entries = len(entries)
    for e in entries:
        e["amount_i"] = int(e["amount"])
        e["assethash"] = e["assethash"].lower()
        when(e["timestamp"])  # raises here, not while a file is written, when it is no time
        if not isinstance(e.get("transferaddress") or "", str):
            raise TypeError(f"transferaddress {e['transferaddress']!r}")

    # Which null-counterparty entries are block-level (OnPersist/PostPersist: txhash is the block hash)?
    blocks_with_null = sorted({e["blockindex"] for e in entries if not e.get("transferaddress")})
    bhash = dict(zip(blocks_with_null, _batch(rpc, "getblockhash", [[b] for b in blocks_with_null])))
    rows: dict[str, Row] = {}
    burns: dict[int, int] = {}
    block_rows: dict[int, Row] = {}

    def row(txid: str, block: int, t: int) -> Row:
        if txid not in rows:
            rows[txid] = Row(block, t, txid)
        return rows[txid]

    for e in entries:
        blk, other, amt, asset = e["blockindex"], e.get("transferaddress"), e["amount_i"], e["assethash"]
        sign = -1 if e["dir"] == "sent" else 1
        if not other and e["txhash"] == bhash.get(blk):
            if e["dir"] == "sent" and asset == GAS:
                burns[blk] = burns.get(blk, 0) + amt  # fees of this account's transactions in the block
            else:
                r = block_rows.setdefault(blk, Row(blk, e["timestamp"], e["txhash"], fee_payer=None))
                r.deltas[asset] = r.deltas.get(asset, 0) + sign * amt
                tag = ("block reward" if sign > 0 and asset == GAS else "block-level mint/burn") + " (txid is the block hash)"
                if tag not in r.notes:
                    r.notes.append(tag)
            continue
        r = row(e["txhash"], blk, e["timestamp"])
        if other == address:
            if "self-transfer" not in r.notes:
                r.notes.append("self-transfer")  # moves nothing; NeoGo logs it as two "sent" entries
            continue
        if not other:
            if asset == GAS and sign > 0:
                r.claimed += amt  # NEO's GAS distribution, paid as a mint inside the transaction
                continue
            party = "(mint)" if sign > 0 else "(burn)"
        else:
            party = other
        r.deltas[asset] = r.deltas.get(asset, 0) + sign * amt
        r.legs.append((asset, sign * amt, party, e.get("tokenid", "")))
        if party not in r.counterparties:
            r.counterparties.append(party)

    # Fee burns -> this account's own transactions in that block.
    fee_ok, fee_detail = True, []
    burn_blocks = sorted(burns)
    own: dict[str, int] = {}
    for blk, b in zip(burn_blocks, _batch(rpc, "getblock", [[x, True] for x in burn_blocks])):
        mine = [t for t in b.get("tx") or [] if t.get("sender") == address]
        fees = sum(int(t["sysfee"]) + int(t["netfee"]) for t in mine)
        if fees != burns[blk]:
            fee_ok = False
            fee_detail.append(f"block {blk:,}: burnt {burns[blk]} but own transactions' fees add up to {fees}")
        for t in mine:
            r = row(t["hash"], blk, int(b["time"]))
            r.fee_payer = address
            r.fee = int(t["sysfee"]) + int(t["netfee"])
            own[t["hash"]] = blk

    # Sender (fee payer) of every other transaction.
    others = [txid for txid, r in rows.items() if r.fee_payer is None]
    for txid, tx in zip(others, _batch(rpc, "getrawtransaction", [[t, True] for t in others])):
        r = rows[txid]
        r.fee_payer = tx.get("sender")
        r.vmstate = tx.get("vmstate")
        if r.fee_payer == address:
            fee_ok = False  # the account sent it, so its fee burn must be in the log
            fee_detail.append(f"{txid}: sent by this account but no fee burn found in block {r.block:,}")
    if not burns and not fee_ok:
        fee_detail.append("this node's transfer log has no fee burns at all (the C# TokensTracker plugin does not "
                          "record them), so fees and fee-only transactions cannot be found; use a NeoGo node such "
                          "as the default")

    # Votes and faults of the account's own transactions.
    own_ids = sorted(own)
    for txid, log in zip(own_ids, _batch(rpc, "getapplicationlog", [[t] for t in own_ids])):
        r = rows[txid]
        ex = [x for x in log.get("executions") or [] if x.get("trigger") == "Application"]
        r.vmstate = ex[0].get("vmstate") if ex else None
        for x in ex:
            for n in (x.get("notifications") or []) if x.get("vmstate") == "HALT" else []:
                st = (n.get("state") or {}).get("value") or []
                if n.get("contract") == NEO and n.get("eventname") == "Vote" and st and st[0].get("value") == me_b64:
                    r.kind = "vote"
                    to = st[2].get("value") if len(st) > 2 else None
                    r.notes.append(f"vote for {to_pubkey(to)}" if to else "vote cleared")

    for r in rows.values():
        if r.kind == "vote":
            pass
        elif any(v for v in r.deltas.values()) and any(p not in ("(mint)", "(burn)") for p in r.counterparties):
            r.kind = "transfer"
        elif r.claimed or "self-transfer" in r.notes:
            r.kind = "claim"
        elif r.fee_payer == address and not r.deltas:
            r.kind = "fee-only"
        else:
            r.kind = "other"
        if r.vmstate and r.vmstate != "HALT":
            r.notes.append(f"{r.vmstate}: only the fee was charged")
    for r in block_rows.values():
        r.kind = "other"

    led.rows = sorted(list(rows.values()) + list(block_rows.values()), key=lambda r: (r.block, r.txid))
    if fee_ok:
        n_own = len(own)
        led.checks.append(Check("fees", True, f"exact fee found for each of the transactions sent by this account ({n_own})"))
    else:
        led.checks.append(Check("fees", False, "; ".join(fee_detail)))

    assets = sorted({NEO, GAS} | {e["assethash"] for e in entries} | {a for r in led.rows for a in r.deltas},
                    key=lambda a: (a not in (NEO, GAS), a != NEO, a))
    led.assets = _asset_info(rpc, assets, {e["assethash"] for e in nfts})
    if check:
        reconcile(rpc, led, progress)
        check_other_tokens(rpc, led, progress)
        check_owners(rpc, led, progress)
    check_log(rpc, led)
    return led


@dataclass
class Event:
    """One line of the event export: what happened to the account, as a user would name it."""

    block: int
    time: int  # ms
    txid: str
    event: str  # SENT, RECEIVED, GAS CLAIMED, GAS CREDITED, VOTE, FEE, BLOCK REWARD
    sender: str  # "from"
    receiver: str  # "to"
    amount: int  # signed: + in, - out, 0 for VOTE and FEE
    asset: str | None  # asset hash; None for VOTE and FEE
    fee: int = 0  # GAS this account paid; on one line per transaction only
    fee_paid_by: str = ""  # the transaction's sender; "" for block-level lines
    notes: str = ""
    token_id: str = ""  # NEP-11 token id (hex)


def events(led: Ledger) -> list[Event]:
    """The rows split into one line per event (CityOfZion/neon-wallet-desktop#451):

    no 0-token lines, the fee once per transaction and only when this account paid it (on the first line), claimed
    GAS as its own line: GAS CLAIMED when this account sent a claim, GAS CREDITED when it came with something else.
    A transaction of this account that moved nothing, or only 0 tokens, is a FEE line, so its fee is kept.
    Every token amount and fee of the rows appears exactly once, so the events reconcile like the rows."""
    me = led.address
    out: list[Event] = []
    for r in led.rows:
        ev: list[Event] = []

        def add(name: str, frm: str, to: str, amount: int, asset: str | None, tid: str = "") -> None:
            ev.append(Event(r.block, r.time, r.txid, name, frm, to, amount, asset, fee_paid_by=r.fee_payer or "",
                            token_id=tid))

        if r.fee_payer is None:  # block-level: committee/validator rewards, token mints or burns
            for a, v in r.deltas.items():
                if v:
                    name = "BLOCK REWARD" if a == GAS and v > 0 else ("RECEIVED" if v > 0 else "SENT")
                    add(name, "(block)" if v > 0 else me, me if v > 0 else "(block)", v, a)
        else:
            own = r.fee_payer == me
            claim = r.claimed
            if r.kind == "vote":
                add("VOTE", me, me, 0, None)
            elif r.kind == "claim" and own and claim:
                add("GAS CLAIMED", me, me, claim, GAS)
                claim = 0
            for a, v, c, tid in sorted((leg for leg in r.legs if leg[1]), key=lambda leg: leg[1] > 0):  # sent before received
                add("SENT" if v < 0 else "RECEIVED", me if v < 0 else c, c if v < 0 else me, v, a, tid)
            if claim:
                add("GAS CREDITED", me, me, claim, GAS)
            if own and not ev:
                add("FEE", me, "", 0, None)
        if ev:
            ev[0].fee = r.fee
            ev[0].notes = "; ".join(n for n in r.notes if n != "self-transfer")
        out += ev
    return out


def to_pubkey(b64: str) -> str:
    return base64.b64decode(b64).hex()


def reconcile(rpc: Any, led: Ledger, progress: Callable[[str], None] = lambda _m: None) -> None:
    """Opening balance + every row = closing balance, per asset, from historic balanceOf calls."""
    assets = list(led.assets)
    progress(f"checking balances at blocks {led.first_block - 1:,} and {led.last_block:,}")
    before = _balances(rpc, led.first_block - 1, led.address, assets, opening=True)
    after = _balances(rpc, led.last_block, led.address, assets, opening=False)
    for a in assets:
        asset = led.assets[a]
        o, c = before[a], after[a]
        led.opening[a] = o if isinstance(o, int) else None
        led.closing[a] = c if isinstance(c, int) else None
        if not isinstance(o, int) or not isinstance(c, int):
            why = o if not isinstance(o, int) else c
            led.checks.append(Check(f"balance {asset.symbol}", None, f"not verifiable on this node ({why})"))
            continue
        moved = sum(r.net(a) for r in led.rows)
        if o + moved == c and not asset.known:
            led.checks.append(Check(f"balance {asset.symbol}", None, "not verifiable on this node (the token gave no "
                                    "symbol or decimals, so its amounts are in smallest units)"))
        elif o + moved == c:
            led.checks.append(Check(f"balance {asset.symbol}", True,
                                    f"opening {asset.fmt(o)} {'+' if moved >= 0 else '-'} {asset.fmt(abs(moved))} "
                                    f"= closing {asset.fmt(c)}"))
        else:
            led.checks.append(Check(f"balance {asset.symbol}", False,
                                    f"opening {asset.fmt(o)} + rows {asset.fmt(moved)} = {asset.fmt(o + moved)}, "
                                    f"but balanceOf after block {led.last_block:,} is {asset.fmt(c)} "
                                    f"(difference {asset.fmt(c - o - moved)}): rows are missing or wrong"))


def check_log(rpc: Any, led: Ledger) -> None:
    """Every check above starts from the node's transfer log. If a node that was read can leave transfers out of it,
    a check that passed proves nothing: a token that came and left again may be missing. One that failed still did."""
    gaps = [f"{url} {why}" for url, why in ((u, log_gaps(v)) for u, v in rpc.log_versions()) if why]
    if gaps:
        for c in led.checks:
            if c.ok:
                c.ok, c.detail = None, "not verifiable on this node (see transfer log)"
        led.checks.append(Check(LOG_CHECK, None, "; ".join(gaps)))


def check_other_tokens(rpc: Any, led: Ledger, progress: Callable[[str], None] = lambda _m: None) -> None:
    """A token the transfer log never mentions has no row and so no balance check. The node's balance list names every
    token the account holds today and the block it last moved in: none of the others may have moved in the range. A
    token the account no longer holds, or that came and left within the range and moved again later, is not found."""
    name = "other tokens"
    moved: dict[str, int] = {}  # contract -> block of its last transfer for this account, 0 = the node knows of none
    nfts = 0
    try:
        for method in ("getnep17balances", "getnep11balances"):
            for b in rpc.call(method, [led.address]).get("balance") or []:
                blocks = [int(x.get("lastupdatedblock") or 0) for x in b.get("tokens") or [b]]
                nfts += len(b.get("tokens") or [])
                moved[b["assethash"].lower()] = max(blocks)
    except RpcError as exc:
        led.checks.append(Check(name, None, f"not verifiable on this node ({exc})"))
        return
    others = sorted(set(moved) - set(led.assets))
    lost = [f"{a} last moved in block {moved[a]:,}, inside these dates" for a in others
            if moved[a] and led.first_block <= moved[a] <= led.last_block]
    unknown = []
    silent = [a for a in others if not moved[a]]  # held, but the node knows no transfer: fake tokens do that
    if silent:
        progress(f"checking {len(silent)} token(s) without a known transfer")
        nobody = _balances(rpc, led.last_block, NOBODY, silent, opening=True)
        unknown = [f"{a}: {nobody[a]}" for a in silent if isinstance(nobody[a], str)]
        silent = [a for a in silent if nobody[a]]
    # Of the rest that moved later or silently, what the account held at both ends of the range is on chain.
    later = [a for a in others if a not in silent and not 0 < moved[a] <= led.last_block]
    if later:
        progress(f"checking {len(later)} other token(s) at blocks {led.first_block - 1:,} and {led.last_block:,}")
        before = _balances(rpc, led.first_block - 1, led.address, later, opening=True)
        after = _balances(rpc, led.last_block, led.address, later, opening=True)  # not deployed yet = held nothing
        for a in later:
            if isinstance(before[a], str) or isinstance(after[a], str):
                unknown.append(f"{a}: {before[a] if isinstance(before[a], str) else after[a]}")
            elif before[a] != after[a]:
                lost.append(f"{a} went from {before[a]} to {after[a]} (smallest units)")
    if nfts >= NFT_LIST_MAX:
        unknown.append(f"it lists {nfts} NFTs and NeoGo stops at {NFT_LIST_MAX}, so there may be more")
    if lost:
        led.checks.append(Check(name, False, "the transfer log has no entry for " + "; ".join(lost)))
    elif unknown:
        led.checks.append(Check(name, None, f"not verifiable on this node ({unknown[0]})"))
    else:
        led.checks.append(Check(name, True, f"{len(others) - len(silent)} more held today, none found to have moved in these dates" + (
            f"; ignored {len(silent)} that claim a balance even for an account nobody has, as fake tokens do: "
            + ", ".join(silent) if silent else "")))


NOT_COMPARED = "owner not compared for"


def check_owners(rpc: Any, led: Ledger, progress: Callable[[str], None] = lambda _m: None) -> None:
    """Every token id of an indivisible NFT that the range moved must, after the last block, be owned by the
    account if its last move was in, and not owned if its last move was out (a token that left and came back is
    held, one that came and left again is not). The balance check counts tokens; this checks which ones. An id of a
    divisible NFT can have several owners, so those are named as not checked. Within one block the log does not say
    which move came first: a block with as many ins as outs does not change who holds the id, and an id that moved in
    no other block is named as not compared."""
    moves: dict[tuple[str, str], list[int]] = {}  # (contract, token id) -> directions in chain order, +1 in, -1 out
    legs = [(r.block, v < 0, a, tid, v) for r in led.rows for a, v, _c, tid in r.legs
            if tid and v and led.assets[a].nep11]
    whole = {a for a, x in led.assets.items() if x.known and x.decimals == 0}
    unchecked = sorted({led.assets[a].symbol for _b, _out, a, _t, _v in legs if a not in whole})
    for _b, _out, a, tid, v in sorted(legs, key=lambda x: x[:2]):  # within one block, an id in and out: in first
        if a in whole:
            moves.setdefault((a, tid), []).append(1 if v > 0 else -1)
    ends: dict[tuple[str, str], dict[int, int]] = {}  # per block, ins minus outs: 0 means it ended as it began
    for b, _out, a, tid, v in legs:
        if a in whole:
            at = ends.setdefault((a, tid), {})
            at[b] = at.get(b, 0) + (1 if v > 0 else -1)
    last = {k: next((n for _b, n in sorted(at.items(), reverse=True) if n), 0) for k, at in ends.items()}
    ids = sorted(k for k in moves if last[k])
    left = [f"{led.assets[a].symbol} #{t}" for a, t in sorted(moves) if not last[(a, t)]]
    if not legs:
        return
    progress(f"checking the owner of {len(ids)} NFT token id(s) at block {led.last_block:,}")
    try:
        res = rpc.batch([("invokefunctionhistoric", [led.last_block, a, "ownerOf",
                                                     [{"type": "ByteArray", "value": b64e(bytes.fromhex(t))}]])
                         for a, t in ids]) if ids else []
    except RpcError as exc:
        res = [exc] * len(ids)
    me = to_hash(led.address)
    bad, skipped, trips = [], [], []
    for (a, t), r in zip(ids, res):
        sym, m = led.assets[a].symbol, moves[(a, t)]
        if isinstance(r, RpcError):
            skipped.append(f"{sym} #{t}: {r}")
            continue
        owner = None
        if r.get("state") == "HALT" and r.get("stack"):
            v = stack_value(r["stack"][0])
            owner = "0x" + v[::-1].hex() if isinstance(v, bytes) and len(v) == 20 else None
        held, want = owner == me, last[(a, t)] > 0  # a burnt token (ownerOf faults) counts as not held
        path = ", ".join("in" if d > 0 else "out" for d in m)
        if held != want:
            bad.append(f"{sym} #{t} ({path}) should be {'held' if want else 'gone'}, ownerOf after "
                       f"block {led.last_block:,} is {to_address(owner) if owner else 'none'}")
        elif len(m) > 1:
            trips.append(f"{sym} #{t} ({path}) {'held' if held else 'not held'}")
    n_in = sum(1 for k in ids if moves[k] == [1])
    n_out = sum(1 for k in ids if moves[k] == [-1])
    if bad:
        led.checks.append(Check("nft owners", False, "; ".join(bad)))
    elif skipped:
        led.checks.append(Check("nft owners", None, "not verifiable on this node (" + skipped[0] + ")"))
    elif unchecked:
        led.checks.append(Check("nft owners", None, f"the token ids of {', '.join(unchecked)} are not checked, only the "
                                                    "total per contract: this check is for NFTs with 0 decimals"))
    else:
        said = [f"ownerOf after block {led.last_block:,} for {f'{len(ids)} of {len(moves)}' if left else f'all {len(ids)}'} "
                f"token id(s) moved: {n_in} received are held, {n_out} sent are not"
                + (f", {len(trips)} moved more than once: " + "; ".join(trips) if trips else "")] if ids else []
        if left:
            said.append(f"{NOT_COMPARED} {len(left)}: in and out within one block ({', '.join(left)})")
        led.checks.append(Check("nft owners", True, "; ".join(said)))
