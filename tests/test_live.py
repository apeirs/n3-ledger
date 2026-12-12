"""Live checks against public mainnet RPC. Opt in with N3_LIVE=1 (CI runs them on a schedule)."""

import os
import unittest

from helpers import CLAIM, FIX, ME, PAYOUT, RECEIPT, VOTE

from n3ledger.compare import compare

from n3ledger.ledger import GAS, NEO, build, events
from n3ledger.rpc import Rpc

LIVE = os.environ.get("N3_LIVE") == "1"


@unittest.skipUnless(LIVE, "set N3_LIVE=1 to run live mainnet tests")
class LiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rpc = Rpc.for_network("mainnet")

    def test_acceptance_case(self):
        led = build(self.rpc, ME, "2026-11-24", "2026-11-27")
        self.assertTrue(led.verified(), led.checks)
        rows = {r.txid: r for r in led.rows}
        pay, rec = rows[PAYOUT], rows[RECEIPT]
        self.assertEqual(sorted(v for _a, v, _c in pay.legs), [-131, -121, -121, -84, -10])
        self.assertEqual((pay.claimed, pay.fee, pay.fee_payer), (464576, 1124309, ME))
        self.assertEqual((rec.deltas, rec.claimed, rec.fee), ({NEO: 1903}, 52965, 0))

    def test_vote_found_through_its_burn(self):
        led = build(self.rpc, ME, "2026-07-23", "2026-07-24")
        self.assertTrue(led.verified(), led.checks)
        vote = [r for r in led.rows if r.txid == VOTE][0]
        self.assertEqual((vote.kind, vote.fee, vote.net(GAS)), ("vote", 138191, 3304 - 138191))

    def test_events_claim_and_vote(self):
        led = build(self.rpc, ME, "2026-07-23", "2026-07-23")
        self.assertTrue(led.verified(), led.checks)
        ev = [(e.event, e.amount, e.fee) for e in events(led) if e.txid == VOTE or e.txid.startswith(CLAIM)]
        self.assertEqual(ev, [("GAS CLAIMED", 7775854, 253589), ("VOTE", 0, 138191), ("GAS CREDITED", 3304, 0)])

    def test_month_with_30_day_windows(self):
        led = build(self.rpc, ME, "2026-07-01", "2026-09-30")
        self.assertTrue(led.verified(), led.checks)
        self.assertEqual(sum(1 for r in led.rows if r.fee_payer == ME), 8)

    def test_compare_real_neon_export(self):
        led = build(self.rpc, ME, "2026-11-24", "2026-11-27")
        cmp = compare(led, os.path.join(FIX, "neon-1124-1127.csv"))
        self.assertEqual(cmp.diffs, [])
        self.assertTrue(led.verified(), led.checks)


if __name__ == "__main__":
    unittest.main()
