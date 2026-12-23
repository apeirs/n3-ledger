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
    def verified(self, led):
        """led.verified(); a node with no fee burns in its transfer log (C# neo-cli) skips instead of failing."""
        bad = [c for c in led.checks if c.ok is False]
        if bad and all(c.name == "fees" and "no fee burns at all" in c.detail for c in bad):
            self.skipTest("this node's transfer log has no fee burns (C# neo-cli TokensTracker); needs a NeoGo node")
        return led.verified()

    @classmethod
    def setUpClass(cls):
        cls.rpc = Rpc.for_network("mainnet")

    def test_acceptance_case(self):
        led = build(self.rpc, ME, "2026-11-24", "2026-11-27")
        self.assertTrue(self.verified(led), led.checks)
        rows = {r.txid: r for r in led.rows}
        pay, rec = rows[PAYOUT], rows[RECEIPT]
        self.assertEqual(sorted(v for _a, v, _c, _t in pay.legs), [-131, -121, -121, -84, -10])
        self.assertEqual((pay.claimed, pay.fee, pay.fee_payer), (464576, 1124309, ME))
        self.assertEqual((rec.deltas, rec.claimed, rec.fee), ({NEO: 1903}, 52965, 0))

    def test_balances_reconcile_on_any_node(self):
        # fees need fee burns in the transfer log and balances need invokefunctionhistoric (both NeoGo); no other check may fail
        led = build(self.rpc, ME, "2026-11-24", "2026-11-27")
        self.assertEqual([c for c in led.checks if c.ok is False and c.name != "fees"], [])
        bal = [c for c in led.checks if c.name.startswith("balance ")]
        self.assertEqual(len(bal), 2, led.checks)
        for c in bal:  # NeoGo reconciles; neo-cli has no invokefunctionhistoric and must say so, not fail or pass
            self.assertTrue(c.ok or (c.ok is None and "invokefunctionhistoric" in c.detail), c)

    def test_vote_found_through_its_burn(self):
        led = build(self.rpc, ME, "2026-07-23", "2026-07-24")
        self.assertTrue(self.verified(led), led.checks)
        vote = [r for r in led.rows if r.txid == VOTE][0]
        self.assertEqual((vote.kind, vote.fee, vote.net(GAS)), ("vote", 138191, 3304 - 138191))

    def test_events_claim_and_vote(self):
        led = build(self.rpc, ME, "2026-07-23", "2026-07-23")
        self.assertTrue(self.verified(led), led.checks)
        ev = [(e.event, e.amount, e.fee) for e in events(led) if e.txid == VOTE or e.txid.startswith(CLAIM)]
        self.assertEqual(ev, [("GAS CLAIMED", 7775854, 253589), ("VOTE", 0, 138191), ("GAS CREDITED", 3304, 0)])

    def test_month_with_30_day_windows(self):
        led = build(self.rpc, ME, "2026-07-01", "2026-09-30")
        self.assertTrue(self.verified(led), led.checks)
        self.assertEqual(sum(1 for r in led.rows if r.fee_payer == ME), 8)

    def test_compare_real_neon_export(self):
        led = build(self.rpc, ME, "2026-11-24", "2026-11-27")
        self.verified(led)  # skips on a node without fee burns: the export's own fees could not match
        cmp = compare(led, os.path.join(FIX, "neon-1124-1127.csv"))
        self.assertEqual(cmp.diffs, [])
        self.assertTrue(led.verified(), led.checks)

    def test_nft_transfers_and_owners(self):
        led = build(self.rpc, "Ndr9zZP9R2bzHN62skQMEpQufLYuGXBucV", "2024-10-14", "2024-10-21")  # GhostMarket
        self.assertEqual({c.name for c in led.checks if c.ok is not True}, {"other tokens"})  # over 100 NFTs held
        ghost = "0x577a51f7d39162c9de1db12a6b319c848e4c54e5"
        self.assertEqual((led.opening[ghost], led.closing[ghost], len(led.rows)), (1772, 1781, 34))
        self.assertIn("for all 34 token id(s) moved: 19 received are held, 11 sent are not, 4 moved more than once",
                      [c.detail for c in led.checks if c.name == "nft owners"][0])
        cmp = compare(led, os.path.join(FIX, "neon-ghostmarket-1014-1021.csv"))
        self.assertEqual((cmp.nep11, cmp.diffs), (38, []))


if __name__ == "__main__":
    unittest.main()
