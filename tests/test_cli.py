import base64
import csv
import json
import os
import subprocess
import sys
import tempfile
import unittest

from helpers import ACCEPT, CSHARP, FIX, FULL, ME, PAYOUT, RECEIPT, run_cli, tape, transfers_key

from n3ledger import __version__
from n3ledger.codec import to_hash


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

    def test_a_script_hash_says_which_account_it_was_read_as(self):
        name, addr, start, end = ACCEPT
        note = f"was read as a script hash: this is the history of the Neo N3 account {addr}"
        for given, said in ((to_hash(addr), True), (addr, False), (f" {addr} ", False)):
            code, out, err = run_cli("export", given, "--from", start, "--to", end, "--replay", os.path.join(FIX, name), "-q")
            self.assertEqual((code, note in err), (0, said), err)
            self.assertIn(f"n3-ledger {addr}", out)

    def test_a_malformed_answer_is_an_error_without_files(self):
        t = tape(ACCEPT[0])
        t[transfers_key(t)]["received"][0]["amount"] = None
        with open(self.path("tape.json"), "w", encoding="utf-8") as fh:
            json.dump(t, fh)
        code, out, err = run_cli("export", *ACCEPT[1:2], "--from", ACCEPT[2], "--to", ACCEPT[3], "--replay", self.path("tape.json"),
                                 "-q", "--csv", self.path("a.csv"), "--events", self.path("e.csv"), "--json", self.path("a.json"))
        self.assertEqual((code, out, os.listdir(self.tmp.name)), (2, "", ["tape.json"]))
        self.assertRegex(err, r"^error: a node's answer could not be read \(TypeError in ledger\.py line \d+: .*NoneType.*\)\. No CSV or JSON")

    def test_no_malformed_answer_ends_in_a_traceback(self):
        """Every field of every kind of answer, once with each wrong value."""
        def fields(v, path=()):
            yield path
            for k, x in (v.items() if isinstance(v, dict) else enumerate(v[:1]) if isinstance(v, list) else ()):
                yield from fields(x, path + (k,))
        seen, places = set(), []
        for key, answer in tape(ACCEPT[0]).items():
            for path in fields(answer):
                kind = (json.loads(key)[0], *path)
                if kind not in seen:
                    seen.add(kind)
                    places.append((key, path))
        self.assertGreater(len(places), 50)
        for key, path in places:
            for wrong in (None, "x", 7, -1, 10**30, [], {}, [None], True):
                with self.subTest(key=key[:80], path=path, wrong=wrong):
                    t = tape(ACCEPT[0])
                    at, last = t, key
                    for step in path:
                        at, last = at[last], step
                    at[last] = wrong
                    with open(self.path("tape.json"), "w", encoding="utf-8") as fh:
                        json.dump(t, fh)
                    code, _out, err = run_cli("export", ACCEPT[1], "--from", ACCEPT[2], "--to", ACCEPT[3], "-q",
                                              "--replay", self.path("tape.json"), "--csv", self.path("a.csv"))
                    files = os.listdir(self.tmp.name)
                    for name in files:
                        os.remove(self.path(name))
                    if "a.csv" not in files:
                        self.assertEqual((code, files, err[:7]), (2, ["tape.json"], "error: "))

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
        self.assertIn("not everything could be verified", err)
        self.assertEqual(run_cli(*args, "--no-check")[0], 0)

    def test_bad_address_exits_2(self):
        code, _out, err = run_cli("export", "NotAnAddress", "--from", "2026-11-24", "--to", "2026-11-27",
                                  "--replay", os.path.join(FIX, ACCEPT[0]))
        self.assertEqual(code, 2)
        self.assertIn("error:", err)

    def test_a_file_that_cannot_be_written_is_an_error_not_a_failed_check(self):
        for option in ("--csv", "--events", "--json"):
            with self.subTest(option):
                code, _out, err = export(ACCEPT, option, self.path(os.path.join("no such directory", "a.csv")))
                self.assertEqual(code, 2)
                self.assertIn("error:", err)

    def test_odd_file_names_and_line_endings(self):
        name = "My ledger, März (1).2025 €.csv"
        code, _out, _err = export(ACCEPT, "--csv", self.path(name), "--events", self.path("e " + name), "--no-check")
        self.assertEqual(code, 0)
        self.assertEqual(sorted(os.listdir(self.tmp.name)),
                         sorted([name, name + ".checks.txt", "e " + name, "e " + name + ".checks.txt"]))
        for n in (name, "e " + name):
            with open(self.path(n), "rb") as fh:
                data = fh.read()
            self.assertEqual((data.count(b"\r\n"), data.count(b"\r")), (data.count(b"\n"),) * 2)
            with open(self.path(n + ".checks.txt"), encoding="utf-8") as fh:
                self.assertTrue(fh.read().startswith(n + ": "))

    def test_a_symbol_that_the_output_cannot_show(self):
        """Output sent to a file or a pipe on Windows is cp1252, and a token chooses its own symbol. PowerShell reads
        it with another code page, so nothing in it may be outside ASCII."""
        t = tape(FULL[0])
        t['["invokefunction",["0x90591dbfddd3c5a8e8fd0b5c8eb4a904e13a4c32","symbol",[]]]']["stack"][0]["value"] = \
            base64.b64encode("猫".encode()).decode()
        with open(self.path("t.json"), "w", encoding="utf-8") as fh:
            json.dump(t, fh)
        env = dict(os.environ, PYTHONIOENCODING="cp1252", PYTHONPATH=os.path.join(FIX, "..", "..", "src"))
        res = subprocess.run([sys.executable, "-m", "n3ledger", "export", ME, "--from", FULL[2], "--to", FULL[3], "--replay",
                              self.path("t.json"), "-q"], capture_output=True, env=env, timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("balances reconcile", res.stdout.decode("ascii"))
        self.assertIn(b"  0xe716e7e927..4cf7  ", res.stdout)

    def test_help_on_an_output_with_few_characters(self):
        env = dict(os.environ, PYTHONIOENCODING="latin-1", PYTHONPATH=os.path.join(FIX, "..", "..", "src"))
        res = subprocess.run([sys.executable, "-m", "n3ledger", "export", "--help"], capture_output=True, env=env, timeout=60)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("0x script hash", res.stdout.decode("ascii"))

    def test_version(self):
        with self.assertRaises(SystemExit):
            run_cli("--version")


if __name__ == "__main__":
    unittest.main()
