import base64
import json
import os
import tempfile
import unittest
from unittest import mock

from helpers import (ACCEPT, BUSY, BUSY_CASE, CLAIM, COMMITTEE_CASE, CSHARP, FIX, FULL, ME, PAYOUT, RECEIPT, VOTE,
                     faulted_vote, replay, run_cli, tape, transfers_key)

from n3ledger import ledger as L
from n3ledger.ledger import GAS, NEO, LedgerError, build
from n3ledger.codec import to_hash
from n3ledger.rpc import _key
from n3ledger.timefind import parse_day


def run(case, edit=None, check=True):
    name, addr, start, end = case
    return build(replay(name, edit), addr, start, end, check=check)


def checks(led):
    return {c.name: c.ok for c in led.checks}


class AcceptanceTests(unittest.TestCase):
    """The case from the README: apeir's COZ payout account, 2026-11-24..27."""

    @classmethod
    def setUpClass(cls):
        cls.led = run(ACCEPT)
        cls.rows = {r.txid: r for r in cls.led.rows}

    def test_window(self):
        self.assertEqual((self.led.first_block, self.led.last_block), (15151511, 15261628))
        self.assertEqual(len(self.led.rows), 2)

    def test_payout_row(self):
        r = self.rows[PAYOUT]
        self.assertEqual(r.kind, "transfer")
        self.assertEqual([(a, v) for a, v, _, _ in r.legs],
                         [(NEO, -131), (NEO, -121), (NEO, -121), (NEO, -84), (NEO, -10)])
        self.assertEqual(r.deltas, {NEO: -467})
        self.assertEqual(r.claimed, 464576)  # auto-claimed GAS, minted in the same transaction
        self.assertEqual(r.fee, 1124309)  # sysfee 1,079,625 + netfee 44,684, burnt with the block hash as "txhash"
        self.assertEqual(r.fee_payer, ME)
        self.assertEqual(r.net(GAS), 464576 - 1124309)

    def test_receipt_row(self):
        r = self.rows[RECEIPT]
        self.assertEqual(r.kind, "transfer")
        self.assertEqual(r.deltas, {NEO: 1903})
        self.assertEqual(r.claimed, 52965)
        self.assertEqual(r.fee, 0)
        self.assertEqual(r.fee_payer, "NiYfNbJXhHs9WvuP2PWR5RFR9VCjdGn69w")

    def test_balances_reconcile(self):
        self.assertEqual(checks(self.led), {"fees": True, "balance NEO": True, "balance GAS": True, "other tokens": True})
        self.assertEqual(self.led.opening, {NEO: 1, GAS: 2733331395})
        self.assertEqual(self.led.closing, {NEO: 1437, GAS: 2732724627})
        self.assertTrue(self.led.verified())


class TamperTests(unittest.TestCase):
    """A ledger that lost or changed a row must not pass."""

    def test_altered_amount_fails(self):
        def edit(t):
            for e in t[transfers_key(t)]["sent"]:
                if e["amount"] == "84":
                    e["amount"] = "85"
        led = run(ACCEPT, edit)
        self.assertFalse(checks(led)["balance NEO"])
        self.assertFalse(led.ok())

    def test_missing_claim_fails(self):
        def edit(t):
            res = t[transfers_key(t)]
            res["received"] = [e for e in res["received"] if e["amount"] != "52965"]
        led = run(ACCEPT, edit)
        self.assertEqual(checks(led), {"fees": True, "balance NEO": True, "balance GAS": False, "other tokens": True})
        detail = [c.detail for c in led.checks if c.name == "balance GAS"][0]
        self.assertIn("difference 0.00052965", detail)

    def test_missing_fee_burn_fails(self):
        def edit(t):
            res = t[transfers_key(t)]
            res["sent"] = [e for e in res["sent"] if e.get("transferaddress")]
            # without the burn the tool asks for the transaction itself (as recorded in getblock)
            t['["getrawtransaction",["' + PAYOUT + '",true]]'] = {"hash": PAYOUT, "sender": ME, "sysfee": "1079625",
                                                                  "netfee": "44684", "vmstate": "HALT"}
        led = run(ACCEPT, edit)
        self.assertFalse(checks(led)["fees"])
        self.assertFalse(checks(led)["balance GAS"])

    def test_wrong_burn_amount_fails_fee_check(self):
        def edit(t):
            for e in t[transfers_key(t)]["sent"]:
                if not e.get("transferaddress"):
                    e["amount"] = "1124308"
        led = run(ACCEPT, edit)
        self.assertFalse(checks(led)["fees"])

    def test_wrong_closing_balance_fails(self):
        def edit(t):
            for k, v in t.items():
                if k.startswith('["invokefunctionhistoric",[15261628,"' + NEO):
                    v["stack"][0]["value"] = "1438"
        self.assertFalse(checks(run(ACCEPT, edit))["balance NEO"])

    def test_no_historic_state_is_reported_not_passed(self):
        def edit(t):
            for k in [k for k in t if k.startswith('["invokefunctionhistoric"')]:
                t[k] = {"__error__": "invokefunctionhistoric: Method not found", "code": -32601}
        led = run(ACCEPT, edit)
        self.assertEqual(checks(led), {"fees": True, "balance NEO": None, "balance GAS": None, "other tokens": None})
        self.assertTrue(led.ok())
        self.assertFalse(led.verified())

    def test_no_check(self):
        led = run(ACCEPT, check=False)
        self.assertEqual(checks(led), {"fees": True})


NGASX = "0x90591dbfddd3c5a8e8fd0b5c8eb4a904e13a4c32"


class OtherTokensTests(unittest.TestCase):
    """A token that is missing from the transfer log altogether has no row, so only the node's balance list shows it."""

    @staticmethod
    def lose_ngasx(t):
        for k, v in t.items():
            if k.startswith('["getnep17transfers"'):
                v["received"] = [e for e in v["received"] if e["assethash"] != NGASX]

    def detail(self, led):
        return [(c.ok, c.detail) for c in led.checks if c.name == "other tokens"][0]

    def test_a_token_missing_from_the_log_fails(self):
        led = run(FULL, self.lose_ngasx)
        self.assertNotIn(NGASX, led.assets)
        ok, text = self.detail(led)
        self.assertIs(ok, False)
        self.assertIn(f"no entry for {NGASX} last moved in block 13,839,237", text)
        self.assertFalse(led.ok())

    def test_it_also_fails_when_the_token_moved_again_later(self):
        def edit(t):
            self.lose_ngasx(t)
            for b in t[f'["getnep17balances",["{ME}"]]']["balance"]:
                if b["assethash"] == NGASX:
                    b["lastupdatedblock"] = 15_500_000  # after the range: now only the historic balances can tell
        ok, text = self.detail(run(FULL, edit))
        self.assertIs(ok, False)
        self.assertIn(f"{NGASX} went from 0 to 33000000000", text)

    def test_a_missing_nft_collection_fails(self):
        def edit(t):
            t[f'["getnep11balances",["{ME}"]]'] = {"balance": [
                {"assethash": "0x" + "ab" * 20, "tokens": [{"lastupdatedblock": 1}, {"lastupdatedblock": 15_200_000}]}]}
        self.assertIs(self.detail(run(ACCEPT, edit))[0], False)

    def test_tokens_that_only_claim_a_balance_are_named_and_do_not_fail(self):
        ok, text = self.detail(run(ACCEPT))
        self.assertIs(ok, True)
        self.assertIn("ignored 2 that claim a balance even for an account nobody has", text)

    def test_a_real_token_without_a_known_transfer_is_compared(self):
        def edit(t):
            self.lose_ngasx(t)
            t[f'["getnep17balances",["{ME}"]]']["balance"][:] = [{"assethash": NGASX, "lastupdatedblock": 0}]
            t[_key("invokefunctionhistoric", [15398900, NGASX, "balanceOf", [
                {"type": "Hash160", "value": to_hash(L.NOBODY)}]])] = {
                    "state": "HALT", "stack": [{"type": "Integer", "value": "0"}]}
        ok, text = self.detail(run(FULL, edit))
        self.assertIs(ok, False)
        self.assertIn(f"{NGASX} went from 0 to 33000000000", text)

    def test_a_cut_nft_list_is_not_a_pass(self):
        def edit(n):
            def f(t):
                t[f'["getnep11balances",["{ME}"]]'] = {"balance": [
                    {"assethash": "0x" + "ab" * 20, "tokens": [{"lastupdatedblock": 1}] * n}]}
            return f
        self.assertIs(self.detail(run(ACCEPT, edit(99)))[0], True)
        ok, text = self.detail(run(ACCEPT, edit(100)))
        self.assertIsNone(ok)
        self.assertIn("it lists 100 NFTs", text)

    def test_a_node_without_the_list_is_not_a_pass(self):
        def edit(t):
            t[f'["getnep17balances",["{ME}"]]'] = {"__error__": "getnep17balances: Method not found", "code": -32601}
        led = run(ACCEPT, edit)
        self.assertIsNone(self.detail(led)[0])
        self.assertFalse(led.verified())


class OddTokenTests(unittest.TestCase):
    """What one token answers must not spoil the rest."""

    @staticmethod
    def answer(stack_item):
        def edit(t):
            for k, v in t.items():
                if k.startswith('["invokefunctionhistoric",[15398900,"' + NGASX):
                    v["stack"] = [stack_item]
        return edit

    def test_a_balance_that_is_not_a_number(self):
        led = run(FULL, self.answer({"type": "Any", "value": None}))
        c = checks(led)
        self.assertIsNone(c["balance ngasx.com"])
        self.assertTrue(c["balance NEO"] and c["balance GAS"])
        self.assertIn("balanceOf gave Any, not a number", str(led.checks))

    def test_a_balance_as_bytes_is_read_like_the_vm_reads_it(self):
        raw = base64.b64encode((33_000_000_000).to_bytes(5, "little")).decode()
        self.assertTrue(checks(run(FULL, self.answer({"type": "ByteString", "value": raw})))["balance ngasx.com"])

    def test_amounts_without_decimals_are_not_a_pass(self):
        for token in (NGASX, GAS):
            with self.subTest(token):
                def edit(t):
                    t[f'["invokefunction",["{token}","decimals",[]]]'] = {"__error__": "invokefunction: timeout", "code": -32603}
                led = run(FULL, edit)
                self.assertEqual([c.name for c in led.checks if c.ok is None], [f"balance {token[:10]}"])
                self.assertIn("smallest units", str(led.checks))
                self.assertTrue(led.ok())

    def test_a_token_that_calls_itself_gas_carries_its_contract(self):
        for name in ("GAS", "gas", " GAS", "G\u200bAS", "G\u0410S", "\uff27\uff21\uff33", "neo", ""):
            with self.subTest(name):
                def edit(t):
                    t[f'["invokefunction",["{NGASX}","symbol",[]]]']["stack"][0]["value"] = \
                        base64.b64encode(name.encode()).decode()
                led = run(FULL, edit)
                self.assertEqual((led.assets[GAS].symbol, led.assets[NGASX].symbol), ("GAS", f"{name} {NGASX}"))
                self.assertTrue(led.verified())


class UnfinishedRangeTests(unittest.TestCase):
    """The node's newest block lies before the end of the dates: fine while they last, not once they are over."""
    END = parse_day("2026-11-28") - 1

    def export(self, now, *extra):
        t = tape(ACCEPT[0])
        if now:
            t['["now",[]]'] = now
        done = run(ACCEPT)
        span = (done.first_block, done.first_time, done.last_block, done.last_time, True)
        with tempfile.TemporaryDirectory() as d, mock.patch.object(L, "block_span", return_value=span):
            name, js = os.path.join(d, "tape.json"), os.path.join(d, "out.json")
            with open(name, "w", encoding="utf-8") as fh:
                json.dump(t, fh)
            code, out, err = run_cli("export", *ACCEPT[1:2], "--from", ACCEPT[2], "--to", ACCEPT[3], "--replay", name,
                                     "--json", js, "-q", *extra)
            with open(js, encoding="utf-8") as fh:
                return code, out, err, json.load(fh)

    def test_dates_that_are_over_are_not_a_pass(self):
        code, out, err, js = self.export(self.END + 1)
        self.assertEqual(code, 2)
        self.assertIn("[skip] range: these dates are over, but this node's newest block is from 2026-11-27 23:59", out)
        self.assertNotIn("balances reconcile", out)
        self.assertNotIn("these dates are not over", out)
        self.assertIn("has not all blocks of these dates", err)
        self.assertTrue(js["range_is_over"])
        self.assertEqual(self.export(self.END + 1, "--no-check")[0], 2)

    def test_a_wallet_export_is_not_blamed_for_blocks_the_node_lacks(self):
        code, out, _err, _js = self.export(self.END + 1, "--compare", os.path.join(FIX, "neon-1124-1127.csv"))
        self.assertEqual(code, 2)
        self.assertIn("[skip] compare: not done on this node (see range)", out)

    def test_dates_that_last_are_marked_and_pass(self):
        for now in (self.END, None):  # None: a recording from before 0.4.2 has no clock
            with self.subTest(now):
                code, out, _err, js = self.export(now)
                self.assertEqual(code, 0)
                self.assertIn("these dates are not over: complete up to 2026-11-27 23:59", out)
                self.assertFalse(js["range_is_over"])


class HistoryTests(unittest.TestCase):
    """Five months of the same account: 30-day windows, a vote, a manual claim, an airdropped token."""

    @classmethod
    def setUpClass(cls):
        cls.led = run(FULL)
        cls.rows = {r.txid: r for r in cls.led.rows}

    def test_all_checks_pass(self):
        self.assertTrue(self.led.verified(), self.led.checks)
        self.assertEqual(len(self.led.rows), 17)
        self.assertEqual(self.led.entries, 60)

    def test_vote(self):
        r = self.rows[VOTE]
        self.assertEqual(r.kind, "vote")
        self.assertEqual((r.claimed, r.fee, r.fee_payer), (3304, 138191, ME))
        self.assertIn("vote for 02946248f71bdf14933e6735da9867e81cc9eea0b5895329aa7f71e7745cf40659", r.notes)

    def test_a_vote_that_failed_is_no_vote(self):
        led = build(replay(FULL[0], faulted_vote), *FULL[1:])
        r = [r for r in led.rows if r.txid == VOTE][0]
        self.assertEqual((r.kind, r.notes), ("fee-only", ["FAULT: only the fee was charged"]))
        self.assertEqual([e.event for e in L.events(led) if e.txid == VOTE], ["FEE"])

    def test_manual_claim(self):
        r = [r for t, r in self.rows.items() if t.startswith(CLAIM)][0]
        self.assertEqual(r.kind, "claim")
        self.assertEqual(r.deltas, {})  # the 0-NEO self-transfer moves nothing
        self.assertEqual((r.claimed, r.fee), (7775854, 253589))
        self.assertIn("self-transfer", r.notes)

    def test_token_deployed_after_opening_counts_as_zero(self):
        ngasx = "0x90591dbfddd3c5a8e8fd0b5c8eb4a904e13a4c32"
        self.assertEqual(self.led.assets[ngasx].symbol, "ngasx.com")
        self.assertEqual(self.led.opening[ngasx], 0)
        self.assertTrue(checks(self.led)["balance ngasx.com"])

    def test_kinds_and_fees(self):
        kinds = [r.kind for r in self.led.rows]
        self.assertEqual(kinds.count("transfer"), 15)
        own = [r for r in self.led.rows if r.fee_payer == ME]
        self.assertEqual(len(own), 12)
        self.assertEqual(sum(r.fee for r in own), 6846320)
        self.assertTrue(all(r.fee == 0 for r in self.led.rows if r.fee_payer != ME))


class BusyAccountTests(unittest.TestCase):
    def test_several_own_transactions_in_one_block(self):
        led = run(BUSY_CASE)
        self.assertTrue(led.verified(), led.checks)
        own = [r for r in led.rows if r.fee_payer == BUSY]
        self.assertEqual(len(own), 28)
        per_block = {}
        for r in own:
            per_block[r.block] = per_block.get(r.block, 0) + 1
        self.assertEqual(sum(1 for n in per_block.values() if n > 1), 3)  # 25 burns for 28 transactions


class CommitteeTests(unittest.TestCase):
    def test_block_rewards_are_block_level_rows(self):
        led = run(COMMITTEE_CASE)
        self.assertTrue(led.verified(), led.checks)
        self.assertEqual(len(led.rows), 54)
        for r in led.rows:
            self.assertEqual((r.kind, r.fee_payer, r.deltas), ("other", None, {GAS: 10_000_000}))
            self.assertTrue(r.notes[0].startswith("block reward"))


class CSharpNodeTests(unittest.TestCase):
    def test_tokenstracker_without_burns_fails_with_a_reason(self):
        led = run(CSHARP)
        c = checks(led)
        self.assertFalse(c["fees"])
        self.assertIsNone(c["balance NEO"])
        detail = [x.detail for x in led.checks if x.name == "fees"][0]
        self.assertIn("C# TokensTracker", detail)


class FakeNode:
    """Pages a synthetic transfer log like NeoGo (limit counts sent + received)."""

    def __init__(self, n, honour_page=True):
        self.n, self.honour, self.pages = n, honour_page, []

    def call(self, method, params=()):
        if method == "getnep17transfers":
            _a, _s, _e, limit, page = params
            self.pages.append(page)
            start = page * limit if self.honour else 0
            got = [{"timestamp": 1, "assethash": NEO, "transferaddress": "x", "amount": "1", "blockindex": i,
                    "transfernotifyindex": 0, "txhash": f"0x{i:064x}"} for i in range(start, min(self.n, start + limit))]
            return {"sent": [], "received": got}
        raise KeyError(method)


class PagingTests(unittest.TestCase):
    def test_pages_until_short_page(self):
        node = FakeNode(2500)
        got = L.fetch_transfers(node, ME, 0, 1000)
        self.assertEqual(len(got), 2500)
        self.assertEqual(node.pages, [0, 1, 2])

    def test_exact_multiple_reads_one_empty_page(self):
        node = FakeNode(2000)
        self.assertEqual(len(L.fetch_transfers(node, ME, 0, 1000)), 2000)
        self.assertEqual(node.pages, [0, 1, 2])

    def test_node_that_ignores_page_is_refused(self):
        with self.assertRaises(LedgerError):
            L.fetch_transfers(FakeNode(1500, honour_page=False), ME, 0, 1000)

    def test_long_range_uses_30_day_windows(self):
        node = FakeNode(3)
        L.fetch_transfers(node, ME, 0, 365 * 86_400_000)
        self.assertEqual(len(node.pages), 13)


class JsonSafetyTests(unittest.TestCase):
    def test_fixture_is_plain_json(self):
        from helpers import tape

        json.dumps(tape(ACCEPT[0]))


if __name__ == "__main__":
    unittest.main()
