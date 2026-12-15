"""NEP-11 (NFT) transfers: GhostMarket's exchange contract, 2024-10-14..21, recorded from mainnet.

0.3.1 read only getnep17transfers, so this week showed 0 rows (and still reconciled, since only NEP-17 balances
were checked). The neon-ghostmarket CSV is the real Neon Wallet export of the same account and dates."""

import csv
import os
import tempfile
import unittest

from helpers import FIX, GHOSTMARKET, GHOSTMARKET_CASE, replay, run_cli

from n3ledger.compare import compare
from n3ledger.ledger import build, events

GHOST = "0x577a51f7d39162c9de1db12a6b319c848e4c54e5"  # GhostMarket.NFT
LISTING = "0xd00d31616f7ef07561d79e2e0428c600e7c912ca6fdd8362f42a13fd1ae657ce"  # 2 GHOST listed (escrowed)
NEON = os.path.join(FIX, "neon-ghostmarket-1014-1021.csv")


def nep11_key(t):
    keys = [k for k in t if k.startswith('["getnep11transfers"')]
    assert len(keys) == 1, keys
    return keys[0]


def run(edit=None):
    name, addr, start, end = GHOSTMARKET_CASE
    return build(replay(name, edit), addr, start, end)


def checks(led):
    return {c.name: c.ok for c in led.checks}


class Nep11Tests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.led = run()

    def test_rows_and_checks(self):
        self.assertEqual(len(self.led.rows), 34)
        self.assertEqual(self.led.entries, 38)
        self.assertTrue(self.led.verified(), self.led.checks)
        self.assertEqual(checks(self.led)["nft owners"], True)
        self.assertEqual((self.led.opening[GHOST], self.led.closing[GHOST]), (1772, 1781))
        self.assertTrue(self.led.assets[GHOST].nep11)

    def test_token_ids_on_legs_and_events(self):
        r = [r for r in self.led.rows if r.txid == LISTING][0]
        self.assertEqual(r.kind, "transfer")
        self.assertEqual(r.deltas, {GHOST: 2})
        self.assertEqual(sorted(t for _a, _v, _c, t in r.legs), ["a525", "a625"])
        ev = [e for e in events(self.led) if e.txid == LISTING]
        self.assertEqual([(e.event, e.amount, e.token_id) for e in ev], [("RECEIVED", 1, "a625"), ("RECEIVED", 1, "a525")])

    def test_dropped_nft_fails_balance(self):
        def edit(t):
            res = t[nep11_key(t)]
            res["received"] = [e for e in res["received"] if e["tokenid"] != "a625"]
        led = run(edit)
        self.assertFalse(checks(led)["balance GHOST"])
        self.assertFalse(led.ok())

    def test_wrong_token_id_fails_owner_check(self):
        # swap the ids of one GHOST received and one sent: counts (and the balance check) stay right, ids do not
        def edit(t):
            res = t[nep11_key(t)]
            got = next(e for e in res["received"] if e["tokenid"] == "a625")
            gone = next(e for e in res["sent"] if e["assethash"] == GHOST and e["tokenid"] == "4521")
            got["tokenid"], gone["tokenid"] = gone["tokenid"], got["tokenid"]
        led = run(edit)
        c = checks(led)
        self.assertTrue(c["balance GHOST"])
        self.assertFalse(c["nft owners"])
        self.assertFalse(led.ok())

    def test_neon_export_nft_lines_compared(self):
        led = run()
        cmp = compare(led, NEON)
        self.assertEqual((cmp.lines, cmp.txids, cmp.nep11), (89, 34, 38))
        self.assertEqual(cmp.diffs, [])
        self.assertTrue(checks(led)["compare"])

    def test_neon_export_missing_nft_line_fails(self):
        with open(NEON, encoding="utf-8") as fh:
            lines = fh.read().splitlines()
        drop = next(x for x in lines if LISTING in x and ";1;" in x and "NEP-11" in x)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "export.csv")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("\n".join(x for x in lines if x != drop) + "\n")
            led = run()
            cmp = compare(led, path)
        self.assertEqual([(d.txid, d.symbol, d.what) for d in cmp.diffs], [(LISTING, "GHOST", "differs")])

    def test_cli_csv_and_events(self):
        name, addr, start, end = GHOSTMARKET_CASE
        with tempfile.TemporaryDirectory() as tmp:
            rows_csv, ev_csv = os.path.join(tmp, "l.csv"), os.path.join(tmp, "e.csv")
            code, out, _err = run_cli("export", addr, "--from", start, "--to", end, "-q", "--replay",
                                      os.path.join(FIX, name), "--csv", rows_csv, "--events", ev_csv)
            with open(rows_csv, newline="", encoding="utf-8") as fh:
                rows = {r["txid"]: r for r in csv.DictReader(fh)}
            with open(ev_csv, newline="", encoding="utf-8") as fh:
                ev = [r for r in csv.DictReader(fh) if r["txid"] == LISTING]
        self.assertEqual(code, 0)
        self.assertIn("every NFT moved is where the rows say", out)
        self.assertEqual(rows[LISTING]["GHOST"], "2")
        self.assertIn("NM6WK4xbVWGYCjzEUxLmQeJVVoKpzaqBxb +1 GHOST #a625", rows[LISTING]["transfers"])
        self.assertEqual([(r["event"], r["asset"], r["token_id"]) for r in ev],
                         [("RECEIVED", "GHOST", "a625"), ("RECEIVED", "GHOST", "a525")])
        self.assertEqual(GHOSTMARKET, addr)


if __name__ == "__main__":
    unittest.main()
