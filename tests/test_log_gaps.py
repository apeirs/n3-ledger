"""A NeoGo node with SaveInvocations leaves transfers made by contracts out of its transfer log (nspcc-dev/neo-go#4558)
and says in getversion that it runs that way. Nothing may count as checked on the word of such a log."""

import http.server
import json
import os
import tempfile
import threading
import unittest

from helpers import ACCEPT, CSHARP, FULL, HERE, ME, replay, run_cli, tape

from n3ledger.ledger import build
from n3ledger.rpc import Rpc, log_gaps

NGASX = "0x90591dbfddd3c5a8e8fd0b5c8eb4a904e13a4c32"
VERSION = '["getversion",[]]'


def came_and_left(t):
    """The airdropped token left again within the dates, and the log has neither move: no row, no balance today."""
    for k, v in t.items():
        if k.startswith('["getnep17transfers"'):
            v["received"] = [e for e in v["received"] if e["assethash"] != NGASX]
    held = t[f'["getnep17balances",["{ME}"]]']["balance"]
    held[:] = [b for b in held if b["assethash"] != NGASX]


def saves_invocations(t):  # as mainnet5.neo.coz.io answered on 2026-12-24
    t[VERSION] = {"useragent": "/NEO-GO:0.124.0/", "protocol": {"network": 860833102}, "application": {"saveinvocations": True}}


class LogGaps(unittest.TestCase):
    def led(self, case, *edits, **kw):
        def edit(t):
            for e in edits:
                e(t)
        return build(replay(case[0], edit), *case[1:], **kw)

    def test_a_token_that_came_and_left_is_not_passed(self):
        led = self.led(FULL, came_and_left, saves_invocations)
        self.assertNotIn(NGASX, led.assets)
        self.assertEqual([c for c in led.checks if c.ok], [])
        self.assertTrue(led.ok())  # nothing is known to be wrong
        self.assertNotIn("none found to have moved", str(led.checks))
        name, detail = led.checks[-1].name, led.checks[-1].detail
        self.assertEqual(name, "transfer log")
        self.assertIn("can miss transfers", detail)
        self.assertIn("use https://mainnet1.neo.coz.io:443", detail)

    def test_nodes_without_the_setting_are_not_accused(self):
        for case in (ACCEPT, FULL, CSHARP):  # the C# node's getversion has no such field at all
            with self.subTest(case[0]):
                self.assertNotIn("application", tape(case[0])[VERSION])
                self.assertNotIn("transfer log", [c.name for c in self.led(case).checks])
        self.assertTrue(self.led(FULL).verified())
        off = {"application": {"saveinvocations": False}, "protocol": {"network": 860833102}}
        self.assertIsNone(log_gaps(off))

    def test_the_fix_in_0_125_0_does_not_clear_a_node(self):  # its database may be older than the fix
        self.assertIn("neo-go#4558", log_gaps({"useragent": "/NEO-GO:0.125.0/", "application": {"saveinvocations": True}}))

    def test_a_testnet_node_is_sent_to_a_testnet_node(self):
        v = {"protocol": {"network": 894710606}, "application": {"saveinvocations": True}}
        self.assertTrue(log_gaps(v).endswith("use https://rpc.t5.n3.nspcc.ru:20331"))

    def test_a_node_that_does_not_say_is_not_a_pass(self):
        led = self.led(ACCEPT, lambda t: t.update({VERSION: {"__error__": "getversion: Method not found", "code": -32601}}))
        self.assertFalse(led.verified())
        self.assertIn("did not say how it runs", led.checks[-1].detail)

    def test_neogo_versions_that_hide_the_setting_are_not_a_pass(self):  # it exists since 0.108.0, is shown since 0.112.0
        for agent, gap in (("0.107.2", False), ("0.108.0", True), ("0.111.0", True), ("0.111.0-pre-5-gabc", True),
                           ("0.112.0", False), ("0.125.0", False)):
            with self.subTest(agent):
                led = self.led(FULL, came_and_left, lambda t: t[VERSION].update(useragent=f"/NEO-GO:{agent}/"))
                self.assertEqual(led.verified(), not gap)
                self.assertEqual("does not say whether it uses SaveInvocations" in led.checks[-1].detail, gap)

    def test_an_empty_getversion_answer_is_not_a_pass(self):
        led = self.led(FULL, lambda t: t.update({VERSION: {}}))
        self.assertFalse(led.verified())
        self.assertIn("did not name its software", led.checks[-1].detail)

    def test_the_last_line_speaks_only_of_the_assets_listed(self):
        t = tape(FULL[0])
        came_and_left(t)  # a complete-looking node: nothing tells that the token is missing
        with tempfile.TemporaryDirectory() as d:
            name = os.path.join(d, "tape.json")
            with open(name, "w", encoding="utf-8") as fh:
                json.dump(t, fh)
            code, out, _err = run_cli("export", ME, "--from", FULL[2], "--to", FULL[3], "--replay", name, "-q")
        self.assertEqual(code, 0)
        self.assertNotIn("ngasx", out)
        self.assertIn("closing for every asset listed above", out)

    def test_a_check_that_failed_still_fails(self):
        def lose_neo(t):
            for k, v in t.items():
                if k.startswith('["getnep17transfers"'):
                    v["received"] = [e for e in v["received"] if e["amount"] != "1903"]
        led = self.led(ACCEPT, lose_neo, saves_invocations)
        self.assertEqual([c.name for c in led.checks if c.ok is False], ["balance NEO"])

    def test_command_line(self):
        t = tape(ACCEPT[0])
        saves_invocations(t)
        with tempfile.TemporaryDirectory() as d:
            name = os.path.join(d, "tape.json")
            with open(name, "w", encoding="utf-8") as fh:
                json.dump(t, fh)
            args = ["export", ME, "--from", ACCEPT[2], "--to", ACCEPT[3], "--replay", name, "-q"]
            for more in ([], ["--no-check"], ["--compare", os.path.join(HERE, "fixtures", "neon-1124-1127.csv")]):
                with self.subTest(more):
                    code, out, err = run_cli(*args, *more)
                    self.assertEqual(code, 2)
                    self.assertNotIn("[ok", out)
                    self.assertNotIn("balances reconcile", out)
                    self.assertIn("[skip] transfer log: ", out)
                    self.assertIn("can miss transfers", err)
            self.assertIn("[skip] compare", out)


class WhichNodes(unittest.TestCase):
    """With several nodes, the ones whose log was read are asked, not the ones that answered something else."""

    def test_only_nodes_that_gave_transfers_are_asked(self):
        class Node(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                req = json.loads(self.rfile.read(int(self.headers["content-length"])))
                self.server.asked.append(req["method"])
                down = req["method"] == "getnep17transfers" and self.server.down
                body = json.dumps({"id": 1, "result": {"application": {"saveinvocations": not self.server.down}}}).encode()
                self.send_response(503 if down else 200)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass
        servers = []
        for down in (True, False):  # the first has a complete log but cannot answer for it now; the second has gaps
            s = http.server.HTTPServer(("127.0.0.1", 0), Node)
            s.asked, s.down = [], down
            threading.Thread(target=s.serve_forever, daemon=True).start()
            self.addCleanup(s.server_close)
            self.addCleanup(s.shutdown)
            servers.append(s)
        urls = [f"http://127.0.0.1:{s.server_port}" for s in servers]
        rpc = Rpc(urls)
        rpc.call("getblockcount")
        self.assertEqual(rpc.log_versions(), [])
        rpc.call("getnep17transfers", [ME])
        self.assertEqual([u for u, v in rpc.log_versions() if log_gaps(v)], [urls[1]])
        self.assertNotIn("getversion", servers[0].asked)


if __name__ == "__main__":
    unittest.main()
