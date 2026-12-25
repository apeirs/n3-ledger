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
DECIMALS = f'["invokefunction",["{GHOST}","decimals",[]]]'
LISTING = "0xd00d31616f7ef07561d79e2e0428c600e7c912ca6fdd8362f42a13fd1ae657ce"  # 2 GHOST listed (escrowed)
NEON = os.path.join(FIX, "neon-ghostmarket-1014-1021.csv")
OWNER_4E26 = ('["invokefunctionhistoric",[6223215,"0x577a51f7d39162c9de1db12a6b319c848e4c54e5","ownerOf",'
              '[{"type":"ByteArray","value":"TiY="}]]]')  # GHOST #4e26: came in and left again that week
ACCOUNT_B64 = "xLmfF0+4Ive6zNqVEsif2VWNY8w="  # GhostMarket's exchange contract, as ownerOf returns it


def nep11_key(t):
    keys = [k for k in t if k.startswith('["getnep11transfers"')]
    assert len(keys) == 1, keys
    return keys[0]


def swap_ids(t):
    res = t[nep11_key(t)]
    got = next(e for e in res["received"] if e["tokenid"] == "a625")
    gone = next(e for e in res["sent"] if e["assethash"] == GHOST and e["tokenid"] == "4521")
    got["tokenid"], gone["tokenid"] = gone["tokenid"], got["tokenid"]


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
        got = checks(self.led)  # this account holds more NFTs than a NeoGo node lists
        self.assertIsNone(got.pop("other tokens"))
        self.assertEqual(set(got.values()), {True}, self.led.checks)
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
        led = run(swap_ids)
        c = checks(led)
        self.assertTrue(c["balance GHOST"])
        self.assertFalse(c["nft owners"])
        self.assertFalse(led.ok())

    def test_round_trip_token_ids_checked(self):
        # 38 moves, 34 token ids: 4 moved twice (net 0) and are checked by their last move, not skipped
        detail = next(c.detail for c in self.led.checks if c.name == "nft owners")
        self.assertIn("for all 34 token id(s) moved: 19 received are held, 11 sent are not, 4 moved more than "
                      "once: GHOST #4e26 (in, out) not held; GHOST #6126 (in, out) not held; GHOST #ff21 (in, out) "
                      "not held; N3 #4f20233134323020436f6d706f736162696c697479 (out, in) held", detail)

    def test_round_trip_token_still_held_fails(self):
        # #4e26 came in and left again; a node that says the account still owns it must fail the owner check
        def edit(t):
            t[OWNER_4E26]["stack"][0]["value"] = ACCOUNT_B64
        led = run(edit)
        detail = next(c.detail for c in led.checks if c.name == "nft owners")
        self.assertFalse(checks(led)["nft owners"])
        self.assertIn("GHOST #4e26 (in, out) should be gone", detail)
        self.assertFalse(led.ok())

    def test_ids_of_divisible_nfts_are_not_reported_as_checked(self):
        # with decimals, one id can have several owners, so ownerOf cannot tell: the log below swaps two ids and only
        # the total per contract is right
        def edit(t):
            swap_ids(t)
            t[DECIMALS]["stack"][0]["value"] = "2"
        led = run(edit)
        c = checks(led)
        self.assertTrue(c["balance GHOST"])
        self.assertIsNone(c["nft owners"])
        self.assertFalse(led.verified())
        self.assertIn("GHOST", next(x.detail for x in led.checks if x.name == "nft owners"))

    def test_ids_of_an_nft_without_decimals_are_not_reported_as_checked(self):
        def edit(t):
            t[DECIMALS] = {"state": "FAULT", "stack": [], "exception": "x"}
        self.assertIsNone(checks(run(edit))["nft owners"])

    def test_a_wrong_id_still_fails_beside_a_divisible_nft(self):
        def edit(t):
            swap_ids(t)
            key = next(k for k in t if k.startswith('["invokefunction",') and '"decimals"' in k and GHOST not in k
                       and any(f'"{e["assethash"]}"' in k for e in t[nep11_key(t)]["received"]))
            t[key]["stack"][0]["value"] = "2"
        self.assertFalse(checks(run(edit))["nft owners"])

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

    def test_neon_export_wrong_token_id_fails(self):
        # same amounts, one NFT line names another token id: compare must fail and the CLI exit 1
        with open(NEON, encoding="utf-8") as fh:
            text = fh.read()
        line = next(x for x in text.splitlines() if LISTING in x and ";1;" in x and "NEP-11" in x)
        fields = line.split(";")
        fields[11] = "AAAA"
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "export.csv")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(text.replace(line, ";".join(fields)))
            cmp = compare(run(), path)
            name, addr, start, end = GHOSTMARKET_CASE
            code, out, _err = run_cli("export", addr, "--from", start, "--to", end, "-q", "--replay",
                                      os.path.join(FIX, name), "--compare", path)
        self.assertEqual([(d.txid, d.symbol, d.what) for d in cmp.diffs], [(LISTING, "GHOST", "differs")])
        self.assertIn("export ", cmp.diffs[0].note)
        self.assertIn("#000000", cmp.diffs[0].note)  # AAAA = 0x000000
        self.assertEqual(code, 1)
        self.assertIn("[FAIL] compare", out)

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
        self.assertEqual(code, 2)
        self.assertIn("[skip] other tokens: not verifiable on this node (it lists 100 NFTs", out)
        self.assertIn("[ok  ] nft owners", out)
        self.assertEqual(rows[LISTING]["GHOST"], "2")
        self.assertIn("NM6WK4xbVWGYCjzEUxLmQeJVVoKpzaqBxb +1 GHOST #a625", rows[LISTING]["transfers"])
        self.assertEqual([(r["event"], r["asset"], r["token_id"]) for r in ev],
                         [("RECEIVED", "GHOST", "a625"), ("RECEIVED", "GHOST", "a525")])
        self.assertEqual(GHOSTMARKET, addr)


if __name__ == "__main__":
    unittest.main()
