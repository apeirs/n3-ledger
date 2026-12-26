"""A CSV that did not pass its checks, or was not checked, gets a note beside it: FILE.checks.txt."""

import json
import os
import tempfile
import unittest

from helpers import ACCEPT, FIX, FULL, ME, replay, run_cli, tape, transfers_key

from test_web import QuietChain

from n3ledger import cli
from n3ledger.ledger import build
from n3ledger.rpc import RecordingRpc


def wrong_amount(t):
    for e in t[transfers_key(t)]["sent"]:
        if e["amount"] == "131":
            e["amount"] = "130"


def no_history(t):
    for k in [k for k in t if k.startswith('["invokefunctionhistoric"')]:
        t[k] = {"__error__": "Method not found", "code": -32601}


def saves_invocations(t):
    t['["getversion",[]]'] = {"useragent": "/NEO-GO:0.124.0/", "application": {"saveinvocations": True}}


class Notes(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def path(self, name):
        return os.path.join(self.dir, name)

    def note(self, name):
        """The note beside NAME; a text file, so its lines end as this system's do."""
        with open(self.path(name + ".checks.txt"), encoding="utf-8") as fh:
            return fh.read()

    def read(self, name):
        with open(self.path(name), "rb") as fh:
            return fh.read()

    def export(self, edit, *more, case=ACCEPT):
        """One run that writes a.csv and e.csv; returns the exit code, stdout, stderr and the files there are now."""
        t = tape(case[0])
        if edit:
            edit(t)
        with open(os.path.join(self.dir, "tape.json"), "w", encoding="utf-8") as fh:
            json.dump(t, fh)
        code, out, err = run_cli("export", case[1], "--from", case[2], "--to", case[3], "--replay", self.path("tape.json"),
                                 "--csv", self.path("a.csv"), "--events", self.path("e.csv"), *more)
        os.remove(self.path("tape.json"))
        return code, out, err, sorted(os.listdir(self.dir))

    BOTH = ["a.csv", "a.csv.checks.txt", "e.csv", "e.csv.checks.txt"]

    def test_none_after_a_run_that_reconciles(self):
        for case in (ACCEPT, FULL):
            code, _out, err, files = self.export(None, case=case)
            self.assertEqual((code, files), (0, ["a.csv", "e.csv"]))
            self.assertNotIn("checks.txt", err)

    def test_a_failed_check(self):
        code, out, err, files = self.export(wrong_amount)
        self.assertEqual((code, files), (1, self.BOTH))
        for name in ("a.csv", "e.csv"):
            note = self.note(name)
            self.assertTrue(note.startswith(f"{name}: Neo N3 account {ME}, 2026-11-24 00:00:00Z .. 2026-11-27 23:59:59Z\n"))
            self.assertIn("\nDOES NOT RECONCILE: ", note)
            for line in out.splitlines():  # every check, in the words of the terminal
                if line.startswith("  ["):
                    self.assertIn(line.strip() + "\n", note)
            self.assertIn("[FAIL] balance NEO", note)
            self.assertIn(f"wrote {self.path(name)}.checks.txt: the result of the checks, keep it with", err)

    def test_checks_that_could_not_be_made(self):
        for edit, line in ((no_history, "[skip] balance NEO"), (saves_invocations, "[skip] transfer log")):
            for more in ([], ["-q"]):
                with self.subTest(line, more=more):
                    code, _out, _err, files = self.export(edit, *more)
                    self.assertEqual((code, files), (2, self.BOTH))
                    note = self.note("a.csv")
                    self.assertIn("\nUNVERIFIED: ", note)
                    self.assertIn(line, note)

    def test_no_check_is_not_a_pass(self):
        code, _out, _err, files = self.export(None, "--no-check")
        self.assertEqual((code, files), (0, self.BOTH))
        note = self.note("a.csv")
        self.assertIn("\nUNVERIFIED: ", note)
        self.assertIn("[skip] balances: not checked in this run", note)

    def test_the_csv_files_are_the_same_with_and_without_a_note(self):
        self.export(None)
        clean = self.read("a.csv"), self.read("e.csv")
        self.export(no_history)
        self.assertIn("a.csv.checks.txt", os.listdir(self.dir))
        self.assertEqual((self.read("a.csv"), self.read("e.csv")), clean)

    def test_a_note_of_an_earlier_run_does_not_go_stale(self):
        self.export(wrong_amount)
        code, _out, _err, files = self.export(None)
        self.assertEqual((code, files), (0, self.BOTH))
        note = self.note("a.csv")
        self.assertIn("\nChecked: ", note)
        self.assertNotIn("FAIL", note)
        self.assertNotIn("RECONCILE", note)

    def test_a_difference_in_the_wallets_export_is_not_a_fault_of_the_csv(self):
        with open(os.path.join(FIX, "neon-1124-1127.csv"), encoding="utf-8") as fh:
            lines = fh.readlines()
        with tempfile.TemporaryDirectory() as d:
            short = os.path.join(d, "neon.csv")
            with open(short, "w", encoding="utf-8") as fh:
                fh.writelines(lines[:-1])
            code, out, _err, files = self.export(None, "--compare", short)
        self.assertEqual((code, files), (1, ["a.csv", "e.csv"]))
        self.assertIn("[FAIL] compare", out)

    def test_dates_that_are_not_over_are_named(self):
        led = build(replay(ACCEPT[0], no_history), *ACCEPT[1:])
        led.unfinished = True
        open(self.path("a.csv"), "w").close()
        with open(cli.write_note(led, self.path("a.csv")), encoding="utf-8") as fh:
            self.assertIn("\nThese dates were not over: complete at most up to 2026-11-27 ", fh.read())

    def test_dates_that_are_not_over_get_a_note_and_exit_0(self):
        rec = RecordingRpc(QuietChain())
        build(rec, ME, "2026-12-01", "2026-12-23")
        build(rec, ME, "2026-12-01", "2026-12-21")
        rec.save(self.path("tape.json"))
        for end, note in (("2026-12-23", True), ("2026-12-21", False)):
            with self.subTest(end):
                csv = self.path(end + ".csv")
                code, _out, err = run_cli("export", ME, "--from", "2026-12-01", "--to", end, "--replay", self.path("tape.json"),
                                          "--csv", csv)
                self.assertEqual((code, os.path.exists(csv + ".checks.txt"), "checks.txt" in err), (0, note, note))
                if note:
                    self.assertIn("\nChecked: ", self.note(end + ".csv"))
                    self.assertIn("\nThese dates were not over: complete at most up to 2026-12-22 13:00:00Z.\n", self.note(end + ".csv"))

    def test_a_note_that_cannot_be_written_is_said_and_the_run_goes_on(self):
        os.mkdir(self.path("a.csv.checks.txt"))
        code, out, err, files = self.export(no_history, "-q")
        self.assertEqual((code, files), (2, self.BOTH))
        self.assertIn(f"warning: could not write the check results beside {self.path('a.csv')}", err)
        self.assertIn("[skip] balance NEO", out)

    def test_a_check_cannot_add_lines_of_its_own(self):  # node errors and token symbols come from outside
        led = build(replay(ACCEPT[0], no_history), *ACCEPT[1:])
        led.checks[-1].detail = "x\n[ok  ] balance NEO: fine \ud800"
        open(self.path("a.csv"), "w").close()
        with open(cli.write_note(led, self.path("a.csv")), encoding="utf-8") as fh:
            self.assertFalse(any(line.startswith("[ok  ] balance") for line in fh))

    def test_output_that_is_not_a_file_gets_no_note(self):
        led = build(replay(ACCEPT[0], no_history), *ACCEPT[1:])
        self.assertIsNone(cli.write_note(led, os.devnull))


if __name__ == "__main__":
    unittest.main()
