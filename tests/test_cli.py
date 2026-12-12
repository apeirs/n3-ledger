import csv
import json
import os
import tempfile
import unittest

from helpers import ACCEPT, CSHARP, FIX, FULL, ME, PAYOUT, RECEIPT, run_cli, tape, transfers_key

from n3ledger import __version__


def export(case, *extra):
    name, addr, start, end = case
    return run_cli("export", addr, "--from", start, "--to", end, "--replay", os.path.join(FIX, name), "-q", *extra)


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def path(self, name):
        return os.path.join(self.tmp.name, name)

    def test_acceptance_output(self):
        code, out, _err = export(ACCEPT)
        self.assertEqual(code, 0, out)
        for line in ("-131 NEO", "-121 NEO", "-84 NEO", "-10 NEO", "+1903", "+0.00052965", "+0.00464576",
                     "-0.01124309", "NiYfNbJXhHs9WvuP2PWR5RFR9VCjdGn69w",
                     "[ok  ] balance NEO: opening 1 + 1436 = closing 1437",
                     "[ok  ] balance GAS: opening 27.33331395 - 0.00606768 = closing 27.32724627",
                     "balances reconcile"):
            self.assertIn(line, out)
        self.assertEqual(out.count("-121 NEO"), 2)

    def test_csv(self):
        code, _out, _err = export(ACCEPT, "--csv", self.path("a.csv"))
        self.assertEqual(code, 0)
        with open(self.path("a.csv"), newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        self.assertEqual([r["txid"] for r in rows], [RECEIPT, PAYOUT])
        pay = rows[1]
        self.assertEqual((pay["kind"], pay["NEO"], pay["GAS"], pay["gas_claimed"], pay["fee_paid_gas"]),
                         ("transfer", "-467", "0", "0.00464576", "0.01124309"))
        self.assertEqual((pay["fee_payer"], pay["fee_paid_by_this_account"]), (ME, "yes"))
        self.assertEqual(pay["transfers"].count("NEO"), 5)
        rec = rows[0]
        self.assertEqual((rec["NEO"], rec["fee_paid_gas"], rec["fee_paid_by_this_account"]), ("1903", "0", "no"))

    def test_json(self):
        code, _out, _err = export(FULL, "--json", self.path("a.json"))
        self.assertEqual(code, 0)
        with open(self.path("a.json"), encoding="utf-8") as fh:
            d = json.load(fh)
        self.assertEqual(d["tool"], f"n3-ledger {__version__}")
        self.assertEqual(d["closing"], {"NEO": "1437", "GAS": "27.32724627", "ngasx.com": "330"})
        self.assertTrue(all(c["ok"] for c in d["checks"]))
        vote = [r for r in d["rows"] if r["kind"] == "vote"][0]
        self.assertEqual((vote["fee_paid"], vote["gas_claimed"], vote["fee_paid_by_this_account"]),
                         ("0.00138191", "0.00003304", True))

    def test_altered_fixture_exits_1(self):
        t = tape(ACCEPT[0])
        for e in t[transfers_key(t)]["sent"]:
            if e["amount"] == "131":
                e["amount"] = "130"
        with open(self.path("bad.json"), "w", encoding="utf-8") as fh:
            json.dump(t, fh)
        code, out, err = run_cli("export", ME, "--from", "2026-11-24", "--to", "2026-11-27", "--replay",
                                 self.path("bad.json"), "-q")
        self.assertEqual(code, 1)
        self.assertIn("[FAIL] balance NEO", out)
        self.assertIn("does not reconcile", err)

    def test_csharp_node_exits_1(self):
        code, out, _err = export(CSHARP)
        self.assertEqual(code, 1)
        self.assertIn("[FAIL] fees", out)
        # neo-cli 3.10.2 answers invokefunctionhistoric with -32601 and a .NET stack trace: say what is missing instead
        self.assertIn("[skip] balance NEO: not verifiable on this node (this node has no invokefunctionhistoric, "
                      "which only NeoGo serves", out)
        self.assertNotIn("ProcessRequestAsync", out)

    def test_unverifiable_exits_2_unless_no_check(self):
        t = tape(ACCEPT[0])
        for k in [k for k in t if k.startswith('["invokefunctionhistoric"')]:
            t[k] = {"__error__": "Method not found", "code": -32601}
        with open(self.path("nohist.json"), "w", encoding="utf-8") as fh:
            json.dump(t, fh)
        args = ["export", ME, "--from", "2026-11-24", "--to", "2026-11-27", "--replay", self.path("nohist.json"), "-q"]
        code, out, err = run_cli(*args)
        self.assertEqual(code, 2)
        self.assertIn("[skip] balance NEO", out)
        self.assertIn("could not be verified", err)
        self.assertEqual(run_cli(*args, "--no-check")[0], 0)

    def test_bad_address_exits_2(self):
        code, _out, err = run_cli("export", "NotAnAddress", "--from", "2026-11-24", "--to", "2026-11-27",
                                  "--replay", os.path.join(FIX, ACCEPT[0]))
        self.assertEqual(code, 2)
        self.assertIn("error:", err)

    def test_version(self):
        with self.assertRaises(SystemExit):
            run_cli("--version")


if __name__ == "__main__":
    unittest.main()
