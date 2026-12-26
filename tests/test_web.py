"""The browser version (web/) gives exactly what the Python tool gives, on every recorded mainnet fixture."""

import base64
import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone

from test_log_gaps import NGASX, VERSION, came_and_left, saves_invocations
from test_nep11 import in_then_out_and_back, nothing_moved, out_and_back

from helpers import (ACCEPT, BUSY_CASE, COMMITTEE_CASE, CSHARP, FULL, GHOSTMARKET_CASE, HERE, ME, PAYOUT, VOTE, ZERO_CASE,
                     faulted_vote, tape, transfers_key)

from n3ledger import __version__
from n3ledger.cli import write_csv, write_events_csv
from n3ledger.codec import to_address, to_hash
from n3ledger.ledger import GAS, LedgerError, build
from n3ledger.rpc import NETWORKS, RecordingRpc, ReplayRpc, RpcError, log_gaps
from n3ledger.timefind import day_range, parse_day

NODE = shutil.which("node")
WEB = os.path.join(HERE, "..", "web")
CASES = [ACCEPT, FULL, BUSY_CASE, COMMITTEE_CASE, CSHARP, GHOSTMARKET_CASE, ZERO_CASE,
         ("year-0101-1211.json", ME, "2026-01-01", "2026-12-11")]


def read(name):
    with open(os.path.join(WEB, name), encoding="utf-8") as fh:
        return fh.read()


class QuietChain:
    """An hourly chain whose newest block is from 2026-12-22 13:00Z, and an account nothing ever happened on."""
    lanes = 1
    start = parse_day("2026-11-01")
    now = parse_day("2026-12-22T13:00:10Z")

    def now_ms(self):
        return self.now

    def call(self, method, params=()):
        if method == "getblockcount":
            return (parse_day("2026-12-22T13:00Z") - self.start) // 3_600_000 + 1
        if method == "getblockheader":
            return {"time": self.start + params[0] * 3_600_000}
        if method.endswith("transfers"):
            return {"sent": [], "received": []}
        if method.endswith("balances"):
            return {"balance": []}
        symbol = {"type": "ByteString", "value": base64.b64encode(b"GAS" if params[0] == GAS else b"NEO").decode()}
        return {"state": "HALT", "stack": [symbol if params[1] == "symbol" else {"type": "Integer", "value": "0"}]}

    def log_versions(self):
        return [("this node", {"useragent": "/NEO-GO:0.124.0/", "protocol": {"network": 860833102}})]

    def batch(self, reqs, lane=0):
        return [self.call(m, p) for m, p in reqs]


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
            out = {"unfinished": led.unfinished, "lastTime": led.last_time, "checks": [{"name": c.name, "ok": c.ok, "detail": c.detail} for c in led.checks]}
            for k in ("rows", "events"):
                with open(path(k + ".csv"), encoding="utf-8", newline="") as fh:
                    out[k] = fh.read()
            return out, js

    def same(self, t, addr, start, end):
        py, js = self.both(t, addr, start, end)
        self.assertNotIn("error", js)
        for k in ("events", "rows", "checks", "unfinished", "lastTime"):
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
        for name, addr, start, end in (ACCEPT, FULL, BUSY_CASE, COMMITTEE_CASE):
            with self.subTest(name):
                self.assertTrue(self.same(tape(name), addr, start, end)["verified"])

    def test_a_node_whose_log_can_miss_transfers_never_verifies(self):
        t = tape(FULL[0])
        came_and_left(t)
        self.assertTrue(self.same(t, *FULL[1:])["verified"])  # the log alone cannot show it, which is why the node is asked
        for version in (None, {"__error__": "getversion: Method not found", "code": -32601},
                        {"application": {"saveinvocations": True}, "protocol": {"network": 894710606}},
                        {"application": {"saveinvocations": True}, "protocol": {"network": 1}}):
            with self.subTest(version):
                saves_invocations(t)
                if version:
                    t['["getversion",[]]'] = version
                js = self.same(t, *FULL[1:])
                self.assertEqual((js["verified"], js["failed"]), (False, False))
                self.assertNotIn("none found to have moved", str(js["checks"]))

    def test_what_getversion_can_say(self):
        for agent in (None, "", "/NEO-GO:0.107.2/", "/NEO-GO:0.108.0/", "/NEO-GO:v0.111.0/", "/NEO-GO:0.111.0-pre-5-gabc/",
                      "/NEO-GO:0.112.0/", "/NEO-GO:0.125.0/", "/Neo:3.11.6/"):
            for app in (None, {}, {"saveinvocations": False}, {"saveinvocations": True}):
                with self.subTest(agent=agent, app=app):
                    t = tape(ACCEPT[0])
                    t[VERSION] = {"useragent": agent, "application": app, "protocol": {"network": 860833102}}
                    self.assertEqual(self.same(t, *ACCEPT[1:])["verified"], log_gaps(t[VERSION]) is None)
        for version in ({}, [], "x"):
            with self.subTest(version):
                self.assertFalse(self.same(dict(tape(ACCEPT[0]), **{VERSION: version}), *ACCEPT[1:])["verified"])

    def test_a_node_that_is_behind_never_verifies(self):
        end = parse_day("2026-12-24") - 1
        for now, over in ((end, False), (end + 1, True)):
            with self.subTest(over=over):
                chain = QuietChain()
                chain.now = now
                rec = RecordingRpc(chain)
                build(rec, ME, "2026-12-01", "2026-12-23")
                js = self.same(rec.tape, ME, "2026-12-01", "2026-12-23")
                self.assertEqual((js["verified"], js["unfinished"]), (not over, not over))
                self.assertEqual("newest block is from 2026-12-22 13:00:00Z" in str(js["checks"]), over)

    def test_the_end_of_the_dates(self):
        ends = ["2026-12-01", "2026-12-01T15:26:17Z", "2026-12-01T15:26:17.000Z", "2026-12-01T15:26:17.5Z", "2026-12-01T15:26Z"]
        code = "require(process.argv[1]);console.log(JSON.stringify(JSON.parse(process.argv[2]).map((e)=>N3Ledger.dayRange('2026-12-01',e))))"
        res = subprocess.run([NODE, "-e", code, os.path.join(WEB, "ledger.js"), json.dumps(ends)], capture_output=True, text=True, timeout=60)
        self.assertEqual(json.loads(res.stdout), [list(day_range("2026-12-01", e)) for e in ends], res.stderr)

    def test_a_lost_nft_collection_never_verifies(self):
        t = tape(GHOSTMARKET_CASE[0])
        for k, v in t.items():
            if k.startswith('["getnep11transfers"'):
                for side in ("sent", "received"):
                    v[side] = [e for e in v[side] if not e["assethash"].startswith("0x577a51f7")]
        js = self.same(t, *GHOSTMARKET_CASE[1:])
        self.assertFalse(js["verified"])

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

    def test_a_vote_that_failed_is_no_vote(self):
        t = tape(FULL[0])
        faulted_vote(t)
        js = self.same(t, *FULL[1:])
        self.assertEqual([x.split(",")[3] for x in js["events"].split("\r\n") if VOTE in x], ["FEE"])

    def test_nfts_that_came_and_left_within_one_block(self):
        for name, edit, ok, text in (
                ("held", out_and_back, True, "owner not compared for 1: in and out within one block (GHOST #c0de)"),
                ("gone", lambda t: out_and_back(t, False), True, "owner not compared for 1: in and out within one block (GHOST #c0de)"),
                ("held after a single move", in_then_out_and_back, True, "GHOST #a625 (in, in, out) held"),
                ("gone after a single move", lambda t: in_then_out_and_back(t, False), False, "GHOST #a625 (in, in, out) should be held"),
                ("a transfer of 0", nothing_moved, True, "for all 34 token id(s) moved")):
            with self.subTest(name):
                t = tape(GHOSTMARKET_CASE[0])
                edit(t)
                owners = next(c for c in self.same(t, *GHOSTMARKET_CASE[1:])["checks"] if c["name"] == "nft owners")
                self.assertIs(owners["ok"], ok, owners["detail"])
                self.assertIn(text, owners["detail"])

    def test_a_counterparty_that_looks_like_a_formula(self):
        t = tape(ACCEPT[0])
        for side in ("sent", "received"):
            for e in t[transfers_key(t)][side]:
                if e.get("transferaddress") not in (None, "", ME):
                    e["transferaddress"] = "=1+1"
        js = self.same(t, *ACCEPT[1:])
        self.assertIn(",'=1+1", js["events"])
        self.assertIn(",'=1+1 ", js["rows"])
        self.assertNotRegex(js["events"] + js["rows"], r',"?=')

    def test_hostile_token_symbols(self):
        for sym in ('=HYPERLINK("http://x","y")', "+1", "-1", "@SUM(A1)", "\t=1", 'a,"b"\nc', "<img src=x onerror=alert(1)>",
                    "\ufeffX", "Ünï", "", "G\u0410S", "\uff27\uff21\uff33", "neo", "gas"):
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

    def test_a_range_that_is_not_over(self):
        rec = RecordingRpc(QuietChain())
        led = build(rec, ME, "2026-12-01", "2026-12-23")
        self.assertTrue(led.unfinished and led.verified())
        self.assertTrue(self.same(rec.tape, ME, "2026-12-01", "2026-12-23")["unfinished"])
        rec = RecordingRpc(QuietChain())
        build(rec, ME, "2026-12-01", "2026-12-21")
        self.assertFalse(self.same(rec.tape, ME, "2026-12-01", "2026-12-21")["unfinished"])

    def test_dates_from_before_the_first_block(self):
        fake = "0x" + "fa" * 20

        class Chain(QuietChain):  # with a token that claims a balance for every account, as two on mainnet do
            def call(self, method, params=()):
                if method == "getnep17balances":
                    return {"balance": [{"assethash": fake, "amount": "7", "lastupdatedblock": 0}]}
                if method == "invokefunctionhistoric" and params[1] == fake:
                    return {"state": "HALT", "stack": [{"type": "Integer", "value": "7"}]}
                return super().call(method, params)
        rec = RecordingRpc(Chain())
        led = build(rec, ME, "2026-10-01", "2026-12-21")
        self.assertEqual(led.first_block, 0)
        self.assertTrue(led.verified(), led.checks)
        self.assertTrue(self.same(rec.tape, ME, "2026-10-01", "2026-12-21")["verified"])

    def test_a_token_that_does_not_say_its_decimals_never_verifies(self):
        for name in ("symbol", "decimals"):
            for answer in ({"__error__": "timeout", "code": -100}, {"state": "FAULT", "stack": [], "exception": "x"}):
                with self.subTest(name=name, answer=answer):
                    t = tape(FULL[0])
                    t[f'["invokefunction",["0x90591dbfddd3c5a8e8fd0b5c8eb4a904e13a4c32","{name}",[]]]'] = answer
                    js = self.same(t, *FULL[1:])
                    self.assertIn(",33000000000,0x90591dbf,", js["events"])  # 330 with its 8 decimals
                    self.assertFalse(js["verified"] or js["failed"])

    def test_a_token_missing_from_the_log(self):
        t = tape(FULL[0])
        for k, v in t.items():
            if k.startswith('["getnep17transfers"'):
                v["received"] = [e for e in v["received"] if not e["assethash"].startswith("0x90591d")]
        self.assertTrue(self.same(t, *FULL[1:])["failed"])
        next(b for b in t[f'["getnep17balances",["{ME}"]]']["balance"]
             if b["assethash"].startswith("0x90591d"))["lastupdatedblock"] = 15_500_000
        self.assertIn("went from 0 to 33000000000", str(self.same(t, *FULL[1:])["checks"]))
        t[f'["getnep17balances",["{ME}"]]'] = {"__error__": "Method not found", "code": -32601}
        self.assertFalse(self.same(t, *FULL[1:])["verified"])

    def test_odd_balances_and_decimals(self):
        def b64(b):
            return base64.b64encode(b).decode()
        items = [{"type": "Any", "value": None}, {"type": "Boolean", "value": True}, {"type": "Array", "value": []},
                 {"type": "ByteString", "value": ""}, {"type": "ByteString", "value": b64(b"\x00\x5a\xf3\xae\x07")},
                 {"type": "Buffer", "value": b64(b"\xff\xff")}, {"type": "ByteString", "value": b64(b"a" * 33)},
                 {"type": "Integer", "value": "-5"}, {"type": "Integer", "value": "255"},
                 {"type": "Integer", "value": "256"}, {"type": "Integer", "value": "2147483648"}]
        for part in ('["invokefunctionhistoric",[15398900,"0x90591d', '["invokefunction",["0x90591dbfddd3c5a8e8fd0b5c8eb4a904e13a4c32","decimals"'):
            for item in items:
                with self.subTest(part=part[:20], item=item):
                    t = tape(FULL[0])
                    t[next(k for k in t if k.startswith(part))]["stack"] = [item]
                    self.same(t, *FULL[1:])

    def test_a_fault_without_a_message(self):
        t = tape(FULL[0])
        t[next(k for k in t if k.startswith('["invokefunctionhistoric",[15398900,"0x90591d'))] = {"state": "FAULT", "stack": []}
        self.assertIn("balanceOf faulted: None", str(self.same(t, *FULL[1:])["checks"]))

    def test_same_symbols(self):
        for sym in ("GAS", "gas ", "G\u200bAS", "N3"):
            with self.subTest(sym):
                t = tape(GHOSTMARKET_CASE[0])
                for k in t:
                    if '"symbol"' in k and GAS not in k and "ef4073a0" not in k:
                        t[k]["stack"][0]["value"] = base64.b64encode(sym.encode()).decode()
                js = self.same(t, *GHOSTMARKET_CASE[1:])
                self.assertEqual(len({x["symbol"] for x in js["totals"]}), 4)
                self.assertIn(f"{sym} 0x", js["rows"].split("\r\n")[0])

    def test_bad_input_is_refused_like_python(self):
        t = tape(ACCEPT[0])
        for addr, a, b in ((ME[:-1] + "q", "2026-11-24", "2026-11-27"), ("", "2026-11-24", "2026-11-27"),
                           ("N" + "0" * 33, "2026-11-24", "2026-11-27"), ("N" + "'" * 33, "2026-11-24", "2026-11-27"),
                           (ME + "x", "2026-11-24", "2026-11-27"), ("z" * 40, "2026-11-24", "2026-11-27"),
                           ("ab " * 12 + "abab", "2026-11-24", "2026-11-27"), (ME, "2026-02-30", "2026-11-27"),
                           (ME, "2026-11-27", "2026-11-24"), (ME, "", "2026-11-24")):
            with self.subTest((addr, a, b)):
                py, js = self.both(t, addr, a, b)
                want = py.replace("--to 2026-11-24 is before --from", "the last day 2026-11-24 is before the first day")
                self.assertEqual(js.get("error"), want)

    def test_the_page_refuses_an_address_of_another_chain(self):
        """20 bytes in hex are a script hash to the command line; in the page they are more likely a Neo X address."""
        for addr in (to_hash(ME), to_hash(ME)[2:], to_hash(ME).upper()):
            with self.subTest(addr):
                _py, js = self.both(tape(ACCEPT[0]), addr, *ACCEPT[2:])
                self.assertEqual(js.get("error"), f"{addr} is not a Neo N3 address. Neo N3 addresses start with N. A 0x address belongs "
                                                  "to Neo X or Ethereum, which this page does not read")

    def test_addresses_round_trip(self):
        hashes = ["0x" + "00" * 20, "0x" + "ff" * 20] + ["0x" + os.urandom(20).hex() for _ in range(50)]
        code = ("require(process.argv[1]);(async()=>{const o=[];for(const h of JSON.parse(process.argv[2]))"
                "{const a=await N3Ledger.hashToAddress(h);o.push([a,await N3Ledger.toHash(a)]);}console.log(JSON.stringify(o))})()")
        res = subprocess.run([NODE, "-e", code, os.path.join(WEB, "ledger.js"), json.dumps(hashes)],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(json.loads(res.stdout), [[to_address(h), to_hash(h)] for h in hashes], res.stderr)


@unittest.skipUnless(NODE, "needs node to run the browser code")
class PageRuns(unittest.TestCase):
    """What the page says and offers, with web/app.js itself running (tests/page_run.js)."""

    def page(self, t, addr, start, end, **options):
        with tempfile.TemporaryDirectory() as d:
            name = os.path.join(d, "tape.json")
            with open(name, "w", encoding="utf-8") as fh:
                json.dump(t, fh)
            res = subprocess.run([NODE, os.path.join(HERE, "page_run.js"), name, addr, start, end, json.dumps(options)],
                                 capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(res.returncode, 0, res.stderr)
        out = json.loads(res.stdout)
        self.assertTrue(out["canRun"])
        return out

    def test_a_clean_run(self):
        out = self.page(tape(ACCEPT[0]), *ACCEPT[1:])
        self.assertEqual((out["status"], out["color"]), ("", "ok"))
        self.assertEqual(out["files"], [f"n3-ledger-{ME}-2026-11-24-2026-11-27-{k}.csv" for k in ("events", "transactions")])
        self.assertNotIn("Complete", out["verdict"])  # a token missing from the log and no longer held is not found

    def test_a_page_opened_over_plain_http_does_not_blame_the_nodes(self):
        out = self.page(tape(ACCEPT[0]), *ACCEPT[1:], insecure=True)
        self.assertEqual((out["shown"], out["files"], out["checks"]), (False, [], []))
        self.assertIn("this browser only allows over https or for a page on your own computer", out["status"])
        self.assertNotIn("nodes", out["status"])

    def test_a_full_nft_list_says_that_trying_again_does_not_help(self):
        out = self.page(tape(ZERO_CASE[0]), *ZERO_CASE[1:])
        self.assertEqual(out["color"], "warn")
        self.assertIn("Every listed token adds up. One check could not be made", out["verdict"])
        self.assertNotIn("wait a minute", out["verdict"])
        t = tape(ZERO_CASE[0])
        saves_invocations(t)  # a second thing that could not be checked
        self.assertNotIn("Every listed token adds up", self.page(t, *ZERO_CASE[1:])["verdict"])

    def test_last_year_fills_in_the_dates_and_takes_the_old_result_away(self):
        out = self.page(tape(ACCEPT[0]), *ACCEPT[1:], press="last-year")
        year = datetime.now(timezone.utc).year - 1
        self.assertEqual(out["after"], {"from": f"{year}-01-01", "to": f"{year}-12-31", "shown": False})

    def test_a_node_whose_log_can_miss_transfers(self):
        t = tape(ACCEPT[0])
        saves_invocations(t)
        out = self.page(t, *ACCEPT[1:])
        self.assertEqual(out["color"], "warn")
        self.assertEqual([n.endswith("-unverified.csv") for n in out["files"]], [True, True])

    def test_the_page_saves_what_the_command_line_writes(self):
        for name, addr, start, end in CASES:
            with self.subTest(name):
                out = self.page(tape(name), addr, start, end)
                led = build(ReplayRpc(tape(name)), addr, start, end)
                with tempfile.TemporaryDirectory() as d:
                    want = []
                    for write in (write_events_csv, write_csv):
                        write(led, os.path.join(d, "x.csv"))
                        with open(os.path.join(d, "x.csv"), encoding="utf-8", newline="") as fh:
                            want.append(fh.read())
                self.assertEqual(out["texts"], want)
                word = {True: "ok", False: "FAILED", None: "not checked"}
                self.assertEqual(out["checks"], [f"{word[c.ok]} {c.name}: {c.detail}" for c in led.checks])
                self.assertEqual(out["color"], "bad" if not led.ok() else "ok" if led.verified() else "warn")

    def lossy(self, case, lose, color, *edits):
        """A node that leaves out the transfers `lose` picks, and does not say so."""
        t = tape(case[0])
        lost = 0
        for k, v in t.items():
            if k.startswith(('["getnep17transfers"', '["getnep11transfers"')):
                for side in ("sent", "received"):
                    keep = [e for e in v[side] if not lose(e)]
                    lost += len(v[side]) - len(keep)
                    v[side] = keep
        self.assertGreater(lost, 0)
        for e in edits:
            e(t)
        out = self.page(t, *case[1:])
        self.assertEqual(out["color"], color, out["checks"])
        mark = {"bad": "-DOES-NOT-RECONCILE.csv", "warn": "-unverified.csv"}
        if color in mark:
            self.assertEqual([n.endswith(mark[color]) for n in out["files"]], [True, True])
        return out

    def test_missing_transfers_that_the_page_notices(self):
        self.lossy(ACCEPT, lambda e: e["amount"] == "1903", "bad")  # one transfer of a token with other lines
        self.lossy(FULL, lambda e: e["assethash"] == NGASX, "bad")  # every transfer of a token still held
        self.lossy(GHOSTMARKET_CASE, lambda e: e["assethash"].startswith("0x577a51f7"), "warn")  # more NFTs than the node lists

    def test_missing_transfers_on_a_node_that_says_so(self):
        for version in ({"application": {"saveinvocations": True}}, {"useragent": "/NEO-GO:0.111.0/"}, {}):
            with self.subTest(version):
                out = self.lossy(FULL, lambda e: e["assethash"] == NGASX, "warn", came_and_left,
                                 lambda t: t.update({VERSION: version}))
                self.assertEqual([c for c in out["checks"] if c.startswith("ok")], [])

    def test_missing_transfers_that_nothing_shows_are_not_ruled_out(self):
        """A token that is no longer held, left out by a node that does not say so: no answer of the node shows it, so
        the page must not say that everything was checked, and must say what it cannot notice."""
        out = self.lossy(FULL, lambda e: e["assethash"] == NGASX, "ok", came_and_left)
        self.assertIn("for every token listed. A token that the node left out may not be noticed; see Checks below", out["verdict"])
        self.assertNotRegex(out["verdict"], r"(?i)everything|all checked|complete")
        note = " ".join(read("index.html").split('<ul id="checks"></ul>')[1].split("</section>")[0].split())
        for said in ("without saying so, this page cannot notice", "the account no longer holds today",
                     "came and left within these dates and moved again later", "transfers of a listed token that cancel out"):
            self.assertIn(said, note)

    def test_ids_of_divisible_nfts_are_not_reported_as_checked(self):
        t = tape(GHOSTMARKET_CASE[0])
        for k, v in t.items():
            if k.startswith('["invokefunction",') and '"decimals"' in k and '"0x577a51f7' in k:
                v["stack"][0]["value"] = "2"
            if k.startswith('["getnep11balances"'):
                v["balance"] = v["balance"][:1]  # this account holds more than a node lists, which is a skip by itself
                v["balance"][0]["tokens"] = v["balance"][0]["tokens"][:1]
        js = self.page(t, *GHOSTMARKET_CASE[1:])
        self.assertIn("not checked nft owners", str(js["checks"]))
        self.assertEqual(js["color"], "warn")
        self.assertEqual([n.endswith("-unverified.csv") for n in js["files"]], [True, True])

    def test_a_node_that_is_behind(self):
        chain = QuietChain()
        chain.now = parse_day("2026-12-24")
        rec = RecordingRpc(chain)
        build(rec, ME, "2026-12-01", "2026-12-23")
        out = self.page(rec.tape, ME, "2026-12-01", "2026-12-23")
        self.assertEqual(out["color"], "warn")
        self.assertEqual([n.endswith("-2026-12-23-events-unverified.csv") for n in out["files"]], [True, False])
        self.assertIn("anything later is missing", str(out["checks"]))

    def test_nodes_that_fail_never_give_a_file_that_looks_checked(self):
        steps = ("getblockcount", "getnep17transfers", "getnep11transfers", "getblock", "getrawtransaction", "getapplicationlog",
                 "invokefunction", "invokefunctionhistoric", "getnep17balances", "getnep11balances", "getversion")
        for fail in ("http", "html", "offline", "odd"):
            for step in steps:
                with self.subTest(fail=fail, step=step):
                    out = self.page(tape(ACCEPT[0]), *ACCEPT[1:], **{"fail": fail, "from": step})
                    self.assertNotEqual(out["color"], "ok")
                    for name in out["files"]:
                        self.assertTrue(name.endswith("-unverified.csv"), name)
                    self.assertIn("wait a minute", out["verdict"] if out["shown"] else out["status"])  # what to do next
                    if not out["shown"]:
                        self.assertIn("no files were made", out["status"])

    def test_nodes_that_refuse_the_browser_leave_a_way_out(self):
        """A node without CORS looks like no connection at all, and waiting does not help."""
        out = self.page(tape(ACCEPT[0]), *ACCEPT[1:], fail="offline")
        self.assertIn("If it keeps failing, use the command-line version", out["status"])
        self.assertEqual(out["focus"], "run")  # the keyboard stays where it was, to try again

    def test_a_node_without_an_answer_is_named_while_the_next_one_is_asked(self):
        out = self.page(tape(ACCEPT[0]), *ACCEPT[1:], dead="mainnet1.neo.coz.io")
        self.assertEqual((out["color"], out["status"], out["focus"]), ("ok", "", "what"))
        self.assertIn("finding the first and last block of these dates … (mainnet1.neo.coz.io gave no answer, asking mainnet2.neo.coz.io)",
                      out["said"])
        self.assertEqual(sum("no answer" in s for s in out["said"]), 1)  # the node that answered is kept

    def test_no_events_says_what_to_look_at(self):
        rec = RecordingRpc(QuietChain())
        quiet = to_address("0x" + "12" * 20)
        build(rec, quiet, "2026-12-01", "2026-12-02")
        out = self.page(rec.tape, quiet, "2026-12-01", "2026-12-02")
        self.assertEqual(out["events"], "No events were found in these dates. If you expected some, check the address, the dates and the network.")

    def test_bad_input_says_what_to_correct(self):
        for addr, a, b, why in (("AVVn2ZNRxVbUwGAoSVxMDQDkFdFvhkdWoL", *ACCEPT[2:], "Neo Legacy"), ("hello", *ACCEPT[2:], "hello"),
                                (ME[:-1] + "0", *ACCEPT[2:], f"not a valid Neo N3 address: {ME[:-1]}0 (the character '0' is never used in one)"),
                                ("N" + ME, *ACCEPT[2:], "starts with N and has 34 characters"),
                                (ME[:-1] + "q", *ACCEPT[2:], "not a valid"), (ME, "2026-11-27", "2026-11-24", "before the first day")):
            with self.subTest(addr=addr, a=a):
                out = self.page(tape(ACCEPT[0]), addr, a, b)
                self.assertFalse(out["shown"])
                self.assertIn(why, out["status"])
                self.assertIn("Correct it", out["status"])
                self.assertNotIn("connection", out["status"])

    def test_a_form_changed_during_a_run_never_gets_the_old_result(self):
        out = self.page(tape(ACCEPT[0]), *ACCEPT[1:], change=GHOSTMARKET_CASE[1])
        self.assertFalse(out["shown"])
        self.assertIn("changed", out["status"])

    def test_dates_that_are_not_over_are_named_whatever_the_checks_say(self):
        class NoBalances(QuietChain):
            def call(self, method, params=()):
                if method.endswith("balances"):
                    raise RpcError("Method not found", -32601)
                return super().call(method, params)
        for chain, color in ((QuietChain, "ok"), (NoBalances, "warn")):
            with self.subTest(color):
                rec = RecordingRpc(chain())
                build(rec, ME, "2026-12-01", "2026-12-23")
                out = self.page(rec.tape, ME, "2026-12-01", "2026-12-23")
                self.assertEqual(out["color"], color)
                self.assertIn("up to 2026-12-22 13:00:00Z", out["verdict"])

    def test_dates_without_blocks(self):
        rec = RecordingRpc(QuietChain())
        build(rec, ME, "2027-02-01", "2027-02-03")
        out = self.page(rec.tape, ME, "2027-02-01", "2027-02-03")
        self.assertEqual((out["files"], out["events"]), ([], ""))
        self.assertIn("Choose other dates", out["verdict"])


class Page(unittest.TestCase):
    def test_the_page_uses_only_ids_it_has(self):
        self.assertEqual(set(re.findall(r'\$\("([\w-]+)"\)', read("app.js"))) - set(re.findall(r'id="([\w-]+)"', read("index.html"))), set())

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

    def test_long_text_wraps_on_a_phone(self):
        wraps = re.findall(r"([^{}]*)\{[^}]*overflow-wrap: anywhere", read("style.css"))
        self.assertTrue(any("body" in sel for sel in wraps), wraps)

    def test_wide_tables_can_be_scrolled_with_the_keyboard(self):
        """WebKit, unlike Chromium and Firefox, gives a box that scrolls no focus by itself."""
        html = read("index.html")
        boxes = re.findall(r'<div class="scroll"([^>]*)>', html)
        self.assertEqual(len(boxes), len(re.findall("<table", html)))
        for box in boxes:
            self.assertIn('tabindex="0" role="region"', box)
            label = re.search(r'aria-labelledby="([^"]+)"', box).group(1)
            self.assertIn(f'<h2 id="{label}">', html)

    def test_buttons_have_their_own_colours(self):
        """WebKit's own are white on light grey in dark mode."""
        css = read("style.css")
        self.assertRegex(css, r"(?m)^button \{[^}]*background: var\(--button\); color: CanvasText;")
        self.assertEqual(len(re.findall(r"--button: #\w+;", css)), 2)  # light and dark

    def test_chain_text_is_never_html(self):
        for name in ("app.js", "ledger.js"):
            self.assertNotRegex(read(name), r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|eval\(|new Function")


if __name__ == "__main__":
    unittest.main()
