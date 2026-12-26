"""A node whose answer stops half way (http.client.IncompleteRead) is asked again, like one that does not answer."""

import http.server
import json
import threading
import unittest
from unittest import mock

from n3ledger.rpc import Rpc, RpcError


class Node(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["content-length"]))
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "result": {"sent": [], "received": []}}).encode()
        cut = self.server.cuts > 0
        self.server.cuts -= 1
        self.server.asked += 1
        self.send_response(200)
        self.send_header("content-length", str(len(body) + (100 if cut else 0)))  # says that more is to come
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class CutOff(unittest.TestCase):
    def node(self, cuts):
        s = http.server.HTTPServer(("127.0.0.1", 0), Node)
        s.cuts, s.asked = cuts, 0
        threading.Thread(target=s.serve_forever, daemon=True).start()
        self.addCleanup(s.server_close)
        self.addCleanup(s.shutdown)
        return s, f"http://127.0.0.1:{s.server_port}"

    def setUp(self):
        patch = mock.patch("time.sleep")
        patch.start()
        self.addCleanup(patch.stop)

    def test_the_next_node_is_asked(self):
        (bad, bad_url), (good, good_url) = self.node(99), self.node(0)
        self.assertEqual(Rpc([bad_url, good_url]).call("getnep17transfers"), {"sent": [], "received": []})
        self.assertEqual((bad.asked, good.asked), (1, 1))

    def test_the_same_node_is_asked_again(self):
        node, url = self.node(1)
        Rpc([url]).call("getnep17transfers")
        self.assertEqual(node.asked, 2)

    def test_it_is_never_an_empty_history(self):
        node, url = self.node(99)
        rpc = Rpc([url])
        with self.assertRaisesRegex(RpcError, "IncompleteRead"):
            rpc.call("getnep17transfers")
        self.assertEqual((node.asked, rpc.log_urls), (3, set()))


if __name__ == "__main__":
    unittest.main()
