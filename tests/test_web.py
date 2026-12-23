"""The browser version (web/) gives exactly what the Python tool gives, on every recorded mainnet fixture."""

import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

from helpers import (ACCEPT, BUSY_CASE, COMMITTEE_CASE, CSHARP, FULL, GHOSTMARKET_CASE, HERE, ME, PAYOUT, tape,
                     transfers_key)

from n3ledger import __version__
from n3ledger.cli import write_csv, write_events_csv
from n3ledger.codec import to_address, to_hash
from n3ledger.ledger import GAS, LedgerError, build
from n3ledger.rpc import NETWORKS, ReplayRpc

NODE = shutil.which("node")
WEB = os.path.join(HERE, "..", "web")
CASES = [ACCEPT, FULL, BUSY_CASE, COMMITTEE_CASE, CSHARP, GHOSTMARKET_CASE,
         ("year-0101-1211.json", ME, "2026-01-01", "2026-12-11")]


def read(name):
    with open(os.path.join(WEB, name), encoding="utf-8") as fh:
        return fh.read()


@unittest.skipUnless(NODE, "needs node to run the browser code")
class SameAsPython(unittest.TestCase):
    def both(self, t, addr, start, end):
        with tempfile.TemporaryDirectory() as d:
            def path(n):
                return os.path.join(d, n)
            with open(path("tape.json"), "w", encoding="utf-8") as fh:
                json.dump(t, fh)
            res = subprocess.run([NODE, os.path.join(HERE, "web_run.js"), path("tape.json"), addr, start, end],
                                 capture_output=True, text=True, encoding="utf-8", timeout=120)
            self.assertEqual(res.returncode, 0, res.stderr)
            js = json.loads(res.stdout)
            try:
                led = build(ReplayRpc(json.loads(json.dumps(t))), addr, start, end)
            except LedgerError as exc:
                return str(exc), js
            write_csv(led, path("rows.csv"))
            write_events_csv(led, path("events.csv"))
            out = {"checks": [{"name": c.name, "ok": c.ok, "detail": c.detail} for c in led.checks]}
            for k in ("rows", "events"):
                with open(path(k + ".csv"), encoding="utf-8", newline="") as fh:
                    out[k] = fh.read()
            return out, js

    def same(self, t, addr, start, end):
        py, js = self.both(t, addr, start, end)
        self.assertNotIn("error", js)
        for k in ("events", "rows", "checks"):
            self.assertEqual(js[k], py[k])
        return js

    def test_every_fixture_is_identical(self):
        for name, addr, start, end in CASES:
            with self.subTest(name):
                js = self.same(tape(name), addr, start, end)
                self.assertGreater(js["events"].count("\r\n"), 1)
                if js["verified"]:
                    self.assertEqual({t["adds"] for t in js["totals"]}, {True})

    def test_the_clean_cases_verify(self):
        for name, addr, start, end in (ACCEPT, FULL, BUSY_CASE, COMMITTEE_CASE, GHOSTMARKET_CASE):
            with self.subTest(name):
                self.assertTrue(self.same(tape(name), addr, start, end)["verified"])

    def test_a_lost_transfer_fails(self):
        t = tape(ACCEPT[0])
        log = t[transfers_key(t)]
        log["received"] = [e for e in log["received"] if e["amount"] != "1903"]
        js = self.same(t, *ACCEPT[1:])
        self.assertTrue(js["failed"])
        self.assertIn("rows are missing or wrong", str(js["checks"]))

    def test_every_single_lost_entry_fails(self):
        t = tape(ACCEPT[0])
        key = transfers_key(t)
        for block in [v for k, v in t.items() if k.startswith('["getblock",')]:  # asked for when the burn is missing
            for tx in block["tx"]:
                t.setdefault(f'["getrawtransaction",["{tx["hash"]}",true]]', dict(tx, vmstate="HALT"))
        n = 0
        for side in ("sent", "received"):
            for i in range(len(t[key][side])):
                t2 = json.loads(json.dumps(t))
                e = t2[key][side].pop(i)
                if e.get("transferaddress") == ME:
                    continue  # a self-transfer moves nothing
                n += 1
                with self.subTest(side=side, i=i):
                    self.assertTrue(self.same(t2, *ACCEPT[1:])["failed"])
        self.assertGreater(n, 5)

    def test_a_csharp_node_never_gives_a_clean_ledger(self):
        js = self.same(tape(CSHARP[0]), *CSHARP[1:])
        self.assertTrue(js["failed"])
        self.assertIn("no fee burns at all", str(js["checks"]))

    def test_a_faulted_transaction_and_a_missing_burn(self):
        t = tape(ACCEPT[0])
        t[f'["getapplicationlog",["{PAYOUT}"]]']["executions"][0]["vmstate"] = "FAULT"
        self.assertIn("FAULT: only the fee was charged", self.same(t, *ACCEPT[1:])["rows"])

    def test_hostile_token_symbols(self):
        for sym in ('=HYPERLINK("http://x","y")', "+1", "-1", "@SUM(A1)", "\t=1", 'a,"b"\nc', "<img src=x onerror=alert(1)>",
                    "\ufeffX", "Ünï", ""):
            with self.subTest(sym):
                t = tape(GHOSTMARKET_CASE[0])
                key = next(k for k in t if '"symbol"' in k and GAS not in k and "ef4073a0" not in k)
                t[key]["stack"][0]["value"] = base64.b64encode(sym.encode()).decode()
                js = self.same(t, *GHOSTMARKET_CASE[1:])
                for line in js["events"].split("\r\n"):
                    self.assertNotRegex(line, r',"?[=+@\t]')

    def test_bad_symbol_bytes_and_missing_decimals(self):
        t = tape(GHOSTMARKET_CASE[0])
        key = next(k for k in t if '"symbol"' in k and GAS not in k and "ef4073a0" not in k)
        t[key]["stack"][0]["value"] = base64.b64encode(b"\xffA\xc3").decode()
        self.same(t, *GHOSTMARKET_CASE[1:])
        t[key] = {"state": "FAULT", "stack": [], "exception": "x"}
        self.same(t, *GHOSTMARKET_CASE[1:])

    def test_bad_input_is_refused_like_python(self):
        t = tape(ACCEPT[0])
        for addr, a, b in ((ME[:-1] + "q", "2026-11-24", "2026-11-27"), ("", "2026-11-24", "2026-11-27"),
                           ("N" + "0" * 33, "2026-11-24", "2026-11-27"), (ME, "2026-02-30", "2026-11-27"),
                           (ME, "2026-11-27", "2026-11-24"), (ME, "", "2026-11-24")):
            with self.subTest((addr, a, b)):
                py, js = self.both(t, addr, a, b)
                self.assertIsInstance(py, str)
                self.assertIn("error", js)

    def test_addresses_round_trip(self):
        hashes = ["0x" + "00" * 20, "0x" + "ff" * 20] + ["0x" + os.urandom(20).hex() for _ in range(50)]
        code = ("require(process.argv[1]);(async()=>{const o=[];for(const h of JSON.parse(process.argv[2]))"
                "{const a=await N3Ledger.hashToAddress(h);o.push([a,await N3Ledger.toHash(a)]);}console.log(JSON.stringify(o))})()")
        res = subprocess.run([NODE, "-e", code, os.path.join(WEB, "ledger.js"), json.dumps(hashes)],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(json.loads(res.stdout), [[to_address(h), to_hash(h)] for h in hashes], res.stderr)


class Page(unittest.TestCase):
    def test_versions_match(self):
        self.assertIn(f'const VERSION = "{__version__}";', read("ledger.js"))

    def test_only_the_listed_nodes_can_be_reached(self):
        html = read("index.html")
        csp = re.search(r'Content-Security-Policy" content="([^"]*)"', html).group(1)
        rules = {r.split()[0]: r.split()[1:] for r in csp.split(";")}
        self.assertEqual(rules["default-src"], ["'none'"])
        self.assertEqual((rules["script-src"], rules["style-src"]), (["'self'"], ["'self'"]))
        self.assertEqual(rules["connect-src"], NETWORKS["mainnet"] + NETWORKS["testnet"])

    def test_nothing_is_loaded_from_elsewhere_or_run_inline(self):
        html = read("index.html")
        self.assertEqual(re.findall(r'src="([^"]*)"', html), ["ledger.js", "app.js"])
        self.assertEqual(re.findall(r'<link[^>]*href="([^"]*)"', html), ["data:,", "style.css"])
        self.assertNotRegex(html, r"<script(?![^>]*src=)|\son\w+=|<style")
        self.assertNotIn("url(", read("style.css"))

    def test_chain_text_is_never_html(self):
        for name in ("app.js", "ledger.js"):
            self.assertNotRegex(read(name), r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(|new Function")


if __name__ == "__main__":
    unittest.main()
