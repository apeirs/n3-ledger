"""Shared test helpers: recorded mainnet fixtures and ways to tamper with them."""

from __future__ import annotations

import copy
import io
import json
import os
from contextlib import redirect_stderr, redirect_stdout

from n3ledger.cli import main
from n3ledger.rpc import ReplayRpc

HERE = os.path.dirname(os.path.abspath(__file__))
FIX = os.path.join(HERE, "fixtures")

ME = "NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p"  # apeir's COZ payout account, mainnet
PAYOUT = "0xd3c2736d0563e23b8dbeb05bd5112e5ff5b19a4f33ec09c76d49c61f23e7e333"  # 5 NEO payouts, 11-25
RECEIPT = "0x99e26b5a08fab7aa45bab67748779c025c36483711f7f87d8e88079e07e5e713"  # 1,903 NEO in, 11-25
VOTE = "0x24400b8429ca4cfaad69d3ee489a2b605423a84986a1220e76178f3a87b5aee4"
CLAIM = "0xd4f419a8be"  # prefix of a manual claim (0-NEO self-transfer)
BUSY = "NdJbpKzsxT3UtHDDQnfgMWemsvuh7Tj64J"  # several own transactions per block
COMMITTEE = "NhUHywGfUYevMjtbpRDDgGBgkwzYiGD9W9"  # committee member: block-level GAS rewards

# (fixture, address, --from, --to)
ACCEPT = ("accept-1124-1127.json", ME, "2026-11-24", "2026-11-27")
FULL = ("full-0701-1202.json", ME, "2026-07-01", "2026-12-02")
BUSY_CASE = ("busy-1202-0000.json", BUSY, "2026-12-02T00:00Z", "2026-12-02T00:15Z")
ZERO_CASE = ("zero-20241012.json", "NM6WK4xbVWGYCjzEUxLmQeJVVoKpzaqBxb", "2024-10-12", "2024-10-12")  # 0 bNEO in, fee paid
COMMITTEE_CASE = ("committee-1201-0000.json", COMMITTEE, "2026-12-01T00:00Z", "2026-12-01T01:00Z")
CSHARP = ("csharp-1124-1127.json", ME, "2026-11-24", "2026-11-27")


def tape(name: str) -> dict:
    with open(os.path.join(FIX, name), encoding="utf-8") as fh:
        return json.load(fh)


def replay(name: str, edit=None) -> ReplayRpc:
    """The recorded node; `edit(tape)` may change answers first, to simulate a node that lies or a lost row."""
    t = copy.deepcopy(tape(name))
    if edit:
        edit(t)
    return ReplayRpc(t)


def transfers_key(t: dict) -> str:
    keys = [k for k in t if k.startswith('["getnep17transfers"')]
    assert len(keys) == 1, keys
    return keys[0]


def faulted_vote(t: dict) -> None:
    """The vote's transaction fails after its Vote event: the chain keeps the event in the log and charges only the fee."""
    t[f'["getapplicationlog",["{VOTE}"]]']["executions"][0]["vmstate"] = "FAULT"
    for k in t:
        if k.startswith('["getnep17transfers"'):  # so it claimed no GAS
            t[k]["received"] = [e for e in t[k]["received"] if e["txhash"] != VOTE]


def run_cli(*argv: str) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()
GHOSTMARKET = "Ndr9zZP9R2bzHN62skQMEpQufLYuGXBucV"  # GhostMarket exchange contract (NFT escrow), mainnet
GHOSTMARKET_CASE = ("ghostmarket-1014-1021.json", GHOSTMARKET, "2024-10-14", "2024-10-21")
