"""--compare: a Neon Wallet CSV export checked against the chain (CityOfZion/neon-wallet-desktop#440).

The neon-*.csv fixtures are real exports, fetched from the endpoint Neon Wallet's "Export CSV" uses, for the same
accounts and dates as the recorded RPC fixtures.
"""

import json
import os
import tempfile
import unittest
from decimal import Decimal

from helpers import ACCEPT, COMMITTEE_CASE, FIX, ME, PAYOUT, RECEIPT, replay, run_cli, tape, transfers_key

from n3ledger.compare import compare
from n3ledger.ledger import build

YEAR = ("year-0101-1211.json", ME, "2026-01-01", "2026-12-11")
SHORT_LINE = "0x4c54c75efad0aef3bd972748709bf4cc256e2891badc397ca1027a30ff1bd0b8"  # 330 Neo Governance in, 10-06


def neon(name):
    return os.path.join(FIX, name)


class CompareTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def edited(self, name, keep=lambda line: True, change=lambda line: line, extra=()):
        with open(neon(name), encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        out = [lines[0]] + [change(x) for x in lines[1:] if keep(x)] + list(extra)
        path = os.path.join(self.tmp.name, "export.csv")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("\n".join(out) + "\n")
        return path

    def export(self, case, csv_path, *extra):
        name, addr, start, end = case
        return run_cli("export", addr, "--from", start, "--to", end, "--replay", os.path.join(FIX, name), "-q",
                       "--compare", csv_path, *extra)

    def compared(self, case, csv_path):
        name, addr, start, end = case
        led = build(replay(name), addr, start, end)
        return led, compare(led, csv_path)

    def test_matching_export_passes_and_names_fees_paid_elsewhere(self):
        code, out, _err = self.export(ACCEPT, neon("neon-1124-1127.csv"))
        self.assertEqual(code, 0, out)
        self.assertIn("[ok  ] compare: 2 transaction(s), 8 line(s): every amount matches the chain", out)
        self.assertIn("the export shows a network + system fee on 8 line(s); this account paid 0.01124309 GAS of "
                      "it, once per transaction; 1 transaction(s) (0.00253629 GAS) were paid by their sender", out)
        self.assertIn("balances reconcile", out)

    def test_dropped_gas_credited_line_is_a_missing_portion(self):
        path = self.edited("neon-1124-1127.csv", keep=lambda x: not (PAYOUT in x and "GasToken" in x))
        led, cmp = self.compared(ACCEPT, path)
        self.assertEqual([(d.txid, d.symbol, d.chain, d.export, d.what) for d in cmp.diffs],
                         [(PAYOUT, "GAS", Decimal("0.00464576"), 0, "differs")])
        self.assertFalse(led.ok())
        code, out, err = self.export(ACCEPT, path)
        self.assertEqual(code, 1)
        self.assertIn("[FAIL] compare: 0 transaction(s) of the chain missing from the export, 1 with a different "
                      "amount", out)
        self.assertIn("balances reconcile", out)  # the ledger itself is still right
        self.assertIn("differs from the chain", err)
        self.assertNotIn("does not reconcile", err)

    def test_dropped_transaction_is_missing(self):
        path = self.edited("neon-1124-1127.csv", keep=lambda x: RECEIPT not in x)
        _led, cmp = self.compared(ACCEPT, path)
        self.assertEqual(sorted((d.symbol, d.chain, d.what) for d in cmp.diffs),
                         [("GAS", Decimal("0.00052965"), "missing"), ("NEO", 1903, "missing")])

    def test_misstated_amount(self):
        path = self.edited("neon-1124-1127.csv", change=lambda x: x.replace("NffdFhB8mBQropzheq1nrxv5XEbXfsH9FE;84;",
                                                                             "NffdFhB8mBQropzheq1nrxv5XEbXfsH9FE;85;"))
        _led, cmp = self.compared(ACCEPT, path)
        self.assertEqual([(d.txid, d.symbol, d.chain, d.export) for d in cmp.diffs], [(PAYOUT, "NEO", -467, -468)])

    def test_line_outside_the_window_is_extra(self):
        with open(neon("neon-0723-0724.csv"), encoding="utf-8") as fh:
            july = fh.read().splitlines()[1]
        _led, cmp = self.compared(ACCEPT, self.edited("neon-1124-1127.csv", extra=[july]))
        self.assertEqual([(d.what, d.note, d.symbol, d.export) for d in cmp.diffs],
                         [("extra", "outside --from/--to", "NEO", -136)])

    def test_real_export_with_a_cut_off_line(self):
        """The real 2026 export has one line with 6 of 13 fields: the 330-token receipt is not in it."""
        led, cmp = self.compared(YEAR, neon("neon-0101-1211.csv"))
        self.assertEqual([(d.txid, d.symbol, d.chain, d.export, d.what) for d in cmp.diffs],
                         [(SHORT_LINE, "ngasx.com", 330, 0, "differs")])
        self.assertTrue(all(c.ok for c in led.checks if c.name != "compare"), led.checks)  # chain side reconciles
        self.assertEqual((cmp.lines, cmp.txids), (53, 18))

    def test_committee_rewards_are_not_in_the_export(self):
        code, out, _err = self.export(COMMITTEE_CASE, neon("neon-committee-1201-0000.csv"))
        self.assertEqual(code, 1)
        self.assertIn("missing: 54 block-level reward(s) or mint(s) of GAS, +5.4 in total", out)

    def test_json_lists_differences(self):
        path = self.edited("neon-1124-1127.csv", keep=lambda x: RECEIPT not in x)
        jpath = os.path.join(self.tmp.name, "a.json")
        self.assertEqual(self.export(ACCEPT, path, "--json", jpath)[0], 1)
        with open(jpath, encoding="utf-8") as fh:
            d = json.load(fh)
        self.assertEqual({(x["asset"], x["chain"], x["what"]) for x in d["compare"]["differences"]},
                         {("NEO", "1903", "missing"), ("GAS", "0.00052965", "missing")})
        self.assertEqual([c["ok"] for c in d["checks"] if c["name"] == "compare"], [False])

    def test_broken_ledger_still_fails_with_a_matching_export(self):
        t = tape(ACCEPT[0])
        for e in t[transfers_key(t)]["sent"]:
            if e["amount"] == "131":
                e["amount"] = "130"
        bad = os.path.join(self.tmp.name, "bad.json")
        with open(bad, "w", encoding="utf-8") as fh:
            json.dump(t, fh)
        code, out, err = run_cli("export", ME, "--from", "2026-11-24", "--to", "2026-11-27", "--replay", bad, "-q",
                                 "--compare", neon("neon-1124-1127.csv"))
        self.assertEqual(code, 1)
        self.assertIn("[FAIL] balance NEO", out)
        self.assertIn("does not reconcile", err)

    def test_not_a_neon_export_exits_2(self):
        path = os.path.join(self.tmp.name, "x.csv")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("a,b,c\n1,2,3\n")
        code, _out, err = self.export(ACCEPT, path)
        self.assertEqual(code, 2)
        self.assertIn("not a Neon Wallet CSV export", err)


if __name__ == "__main__":
    unittest.main()
