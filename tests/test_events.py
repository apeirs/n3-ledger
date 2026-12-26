"""The event export (--events): one line per event, the layout asked for in CityOfZion/neon-wallet-desktop#451."""

import csv
import json
import os
import tempfile
import unittest

from helpers import ACCEPT, BUSY_CASE, CLAIM, COMMITTEE_CASE, FIX, FULL, ME, PAYOUT, RECEIPT, VOTE, ZERO_CASE, replay, run_cli

from n3ledger.ledger import GAS, NEO, Ledger, Row, build, events

CASES = (ACCEPT, FULL, BUSY_CASE, COMMITTEE_CASE, ZERO_CASE)


def run(case):
    name, addr, start, end = case
    return build(replay(name), addr, start, end)


def lines(led, txid_prefix):
    return [(e.event, e.amount, e.asset, e.fee) for e in events(led) if e.txid.startswith(txid_prefix)]


class EventTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.leds = {c[0]: run(c) for c in CASES}

    def test_receive_neo_is_received_plus_gas_credited_without_fee(self):
        led = self.leds[ACCEPT[0]]
        self.assertEqual(lines(led, RECEIPT), [("RECEIVED", 1903, NEO, 0), ("GAS CREDITED", 52965, GAS, 0)])
        rec = [e for e in events(led) if e.txid == RECEIPT]
        self.assertEqual({e.fee_paid_by for e in rec}, {"NiYfNbJXhHs9WvuP2PWR5RFR9VCjdGn69w"})  # paid elsewhere
        self.assertEqual((rec[0].sender, rec[0].receiver), ("NiYfNbJXhHs9WvuP2PWR5RFR9VCjdGn69w", ME))

    def test_send_carries_the_fee_once(self):
        led = self.leds[ACCEPT[0]]
        self.assertEqual(lines(led, PAYOUT), [("SENT", -131, NEO, 1124309), ("SENT", -121, NEO, 0),
                                              ("SENT", -121, NEO, 0), ("SENT", -84, NEO, 0), ("SENT", -10, NEO, 0),
                                              ("GAS CREDITED", 464576, GAS, 0)])

    def test_manual_claim_is_one_gas_claimed_line_with_fee(self):
        led = self.leds[FULL[0]]
        self.assertEqual(lines(led, CLAIM), [("GAS CLAIMED", 7775854, GAS, 253589)])  # no 0-NEO lines

    def test_vote_is_vote_line_with_fee_then_gas_credited(self):
        led = self.leds[FULL[0]]
        self.assertEqual(lines(led, VOTE), [("VOTE", 0, None, 138191), ("GAS CREDITED", 3304, GAS, 0)])
        vote = [e for e in events(led) if e.txid == VOTE][0]
        self.assertEqual((vote.sender, vote.receiver), (ME, ME))
        self.assertIn("vote for 02946248f71b", vote.notes)

    def test_committee_rewards(self):
        ev = events(self.leds[COMMITTEE_CASE[0]])
        self.assertEqual({(e.event, e.sender, e.fee, e.fee_paid_by) for e in ev}, {("BLOCK REWARD", "(block)", 0, "")})

    def test_no_zero_token_lines_except_vote_and_fee(self):
        for name, led in self.leds.items():
            for e in events(led):
                if e.event not in ("VOTE", "FEE"):
                    self.assertNotEqual(e.amount, 0, (name, e))

    def test_a_transfer_of_0_tokens_is_no_line_but_its_fee_stays(self):
        self.assertEqual(lines(self.leds[ZERO_CASE[0]], "0x482593e6"), [("RECEIVED", 428096402, GAS, 3091148)])
        led = run(ZERO_CASE)
        row = next(r for r in led.rows if r.txid.startswith("0x482593e6"))
        self.assertIn(0, [leg[1] for leg in row.legs])  # still in the transaction's row
        row.legs = [leg for leg in row.legs if leg[1] == 0]  # nothing else moved
        self.assertEqual(lines(led, "0x482593e6"), [("FEE", 0, None, 3091148)])

    def test_events_reconcile_like_rows(self):
        """Every amount and every fee of the rows appears exactly once in the events."""
        for name, led in self.leds.items():
            ev = events(led)
            for a in led.assets:
                by_events = sum(e.amount for e in ev if e.asset == a) - (sum(e.fee for e in ev) if a == GAS else 0)
                self.assertEqual(by_events, sum(r.net(a) for r in led.rows), (name, a))
            self.assertEqual(sorted((e.txid, e.fee) for e in ev if e.fee),
                             sorted((r.txid, r.fee) for r in led.rows if r.fee), name)
            own = {r.txid for r in led.rows if r.fee_payer == led.address}
            self.assertTrue(own <= {e.txid for e in ev}, name)  # every transaction it paid for has a line

    def test_fee_only_and_faulted_transactions(self):
        led = Ledger(ME, 0, 0)
        led.rows = [Row(1, 0, "0xaa", kind="fee-only", fee_payer=ME, fee=100),
                    Row(2, 0, "0xbb", kind="fee-only", fee_payer=ME, fee=200, vmstate="FAULT",
                        notes=["FAULT: only the fee was charged"]),
                    Row(3, 0, "0xcc", kind="claim", fee_payer="NOther", notes=["self-transfer"])]
        ev = events(led)
        self.assertEqual([(e.txid, e.event, e.amount, e.fee, e.notes) for e in ev],
                         [("0xaa", "FEE", 0, 100, ""), ("0xbb", "FEE", 0, 200, "FAULT: only the fee was charged")])


class EventCliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def test_events_csv(self):
        path = os.path.join(self.tmp.name, "events.csv")
        name, addr, start, end = FULL
        code, _out, _err = run_cli("export", addr, "--from", start, "--to", end, "--replay", os.path.join(FIX, name),
                                   "-q", "--events", path)
        self.assertEqual(code, 0)
        with open(path, newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual(list(rows[0]), ["block", "time_utc", "txid", "event", "from", "to", "amount", "asset",
                                         "fee_gas", "fee_paid_by", "notes", "token_id"])
        self.assertEqual(len(rows), 47)
        claim = [r for r in rows if r["txid"].startswith(CLAIM)]
        self.assertEqual([(r["event"], r["amount"], r["asset"], r["fee_gas"], r["fee_paid_by"]) for r in claim],
                         [("GAS CLAIMED", "0.07775854", "GAS", "0.00253589", ME)])
        vote = [r for r in rows if r["txid"] == VOTE]
        self.assertEqual([(r["event"], r["amount"], r["asset"], r["fee_gas"]) for r in vote],
                         [("VOTE", "0", "", "0.00138191"), ("GAS CREDITED", "0.00003304", "GAS", "0")])
        self.assertEqual(sum(1 for r in rows if r["fee_gas"] != "0"), 12)  # one per transaction this account sent

    def test_json_has_events(self):
        path = os.path.join(self.tmp.name, "a.json")
        name, addr, start, end = ACCEPT
        code, _out, _err = run_cli("export", addr, "--from", start, "--to", end, "--replay", os.path.join(FIX, name),
                                   "-q", "--json", path)
        self.assertEqual(code, 0)
        with open(path, encoding="utf-8") as fh:
            d = json.load(fh)
        self.assertEqual([(e["event"], e["amount"], e["asset"], e["fee_gas"]) for e in d["events"]][:3],
                         [("RECEIVED", "1903", "NEO", "0"), ("GAS CREDITED", "0.00052965", "GAS", "0"),
                          ("SENT", "-131", "NEO", "0.01124309")])


if __name__ == "__main__":
    unittest.main()
