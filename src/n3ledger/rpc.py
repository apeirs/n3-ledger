"""Minimal JSON-RPC client for Neo N3 nodes (stdlib only).

Features: endpoint failover, retries with backoff, JSON-RPC batching, and a
record/replay layer so tests can run offline against responses captured from
mainnet.
"""

from __future__ import annotations

import http.client
import json
import re
import time
import urllib.error
import urllib.request
from typing import Any, Iterable, Sequence

from . import __version__

# Nodes with a complete transfer log. mainnet5, testnet1 and testnet2.neo.coz.io run with SaveInvocations: see log_gaps().
NETWORKS = {
    "mainnet": [f"https://mainnet{i}.neo.coz.io:443" for i in (1, 2, 3, 4)],
    "testnet": ["https://rpc.t5.n3.nspcc.ru:20331"],
}

USER_AGENT = f"n3-ledger/{__version__} (+https://github.com/apeirs/n3-ledger)"

# Keep batches small enough that public nodes answer them quickly.
MAX_BATCH = 40


class RpcError(Exception):
    """The node answered with a JSON-RPC error, or no endpoint answered at all."""

    def __init__(self, message: str, code: int | None = None):
        super().__init__(message)
        self.code = code


def _key(method: str, params: Sequence[Any]) -> str:
    return json.dumps([method, list(params)], sort_keys=True, separators=(",", ":"))


def _batch_limit(error: Any) -> int | None:
    """The batch size a C# node allows, from its refusal of a larger one (neo-cli 3.11.6 allows 10)."""
    m = re.search(r"Batch size exceeds the maximum of (\d+)", json.dumps(error))
    return int(m.group(1)) if m else None


class Rpc:
    """JSON-RPC over HTTPS with failover across several endpoints."""

    def __init__(self, urls: Iterable[str], timeout: float = 30.0, retries: int = 3):
        self.urls = list(urls)
        if not self.urls:
            raise ValueError("at least one RPC URL is required")
        self.timeout = timeout
        self.retries = retries
        self._preferred = 0
        self.calls = 0  # number of HTTP round trips, for progress output
        self.log_urls: set[str] = set()  # the nodes whose transfer log was read

    @classmethod
    def for_network(cls, network: str, extra: Sequence[str] = (), **kw: Any) -> "Rpc":
        if extra:
            return cls(extra, **kw)
        if network not in NETWORKS:
            raise ValueError(f"unknown network {network!r} (use mainnet, testnet or --rpc URL)")
        return cls(NETWORKS[network], **kw)

    # -- transport -----------------------------------------------------------
    def _post(self, body: Any, lane: int = 0) -> Any:
        """POST to the preferred endpoint; `lane` > 0 starts at another one, to spread parallel work."""
        data = json.dumps(body).encode()
        reads_log = any(r["method"].startswith("getnep") for r in (body if isinstance(body, list) else [body]))
        last: Exception | None = None
        base = self._preferred + lane
        for attempt in range(self.retries):
            server_errors = 0
            for i in range(len(self.urls)):
                url = self.urls[(base + i) % len(self.urls)]
                req = urllib.request.Request(
                    url,
                    data=data,
                    headers={"content-type": "application/json", "user-agent": USER_AGENT},
                )
                try:
                    with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                        out = json.load(resp)
                    if lane == 0:
                        self._preferred = (base + i) % len(self.urls)
                    self.calls += 1
                    if reads_log:
                        self.log_urls.add(url)
                    return out
                except urllib.error.HTTPError as exc:
                    last = exc
                    if exc.code >= 500:
                        server_errors += 1
                except (urllib.error.URLError, http.client.HTTPException, TimeoutError, ConnectionError, ValueError) as exc:
                    # HTTPException: among others IncompleteRead, an answer that was cut off
                    last = exc
            if server_errors == len(self.urls):
                # Every node failed on this exact request: retrying will not help.
                break
            time.sleep(min(2.0**attempt, 8.0))
        raise RpcError(f"no RPC endpoint answered ({', '.join(self.urls)}): {last}")

    # -- API -----------------------------------------------------------------
    def call(self, method: str, params: Sequence[Any] = ()) -> Any:
        out = self._post({"jsonrpc": "2.0", "id": 1, "method": method, "params": list(params)})
        if out.get("error"):
            err = out["error"]
            raise RpcError(f"{method}: {err.get('message')} {err.get('data') or ''}".strip(), err.get("code"))
        return out["result"]

    def log_versions(self) -> list[tuple[str, Any]]:
        """(URL, getversion answer or RpcError) of every node whose transfer log was read, asked directly."""
        out: list[tuple[str, Any]] = []
        for url in sorted(self.log_urls):
            try:
                out.append((url, Rpc([url], self.timeout, self.retries).call("getversion")))
            except RpcError as exc:
                out.append((url, exc))
        return out

    def now_ms(self) -> int | None:
        """Wall clock, to tell a range that is over from one that is not; None in an old recording."""
        return int(time.time() * 1000)

    @property
    def lanes(self) -> int:
        """How many endpoints parallel work can be spread over."""
        return len(self.urls)

    def batch(self, requests: Sequence[tuple[str, Sequence[Any]]], lane: int = 0) -> list[Any]:
        """Run many calls in as few round trips as possible. Errors become RpcError objects in the list."""
        results: list[Any] = []
        start, size = 0, MAX_BATCH
        while start < len(requests):
            chunk = requests[start : start + size]
            body = [
                {"jsonrpc": "2.0", "id": i, "method": m, "params": list(p)} for i, (m, p) in enumerate(chunk)
            ]
            out = self._post(body, lane)
            if isinstance(out, dict):  # some nodes answer a batch with a single error object
                limit = _batch_limit(out.get("error"))
                if limit and limit < len(chunk):
                    size = limit
                    continue
                raise RpcError(f"batch refused: {out.get('error')}")
            start += len(chunk)
            by_id = {r.get("id"): r for r in out}
            for i, (m, _p) in enumerate(chunk):
                r = by_id.get(i)
                if r is None:
                    results.append(RpcError(f"{m}: missing from batch response"))
                elif r.get("error"):
                    results.append(RpcError(f"{m}: {r['error'].get('message')}", r["error"].get("code")))
                else:
                    results.append(r["result"])
        return results


def log_gaps(version: Any) -> str | None:
    """Why a node's transfer log cannot be trusted, from its getversion answer; None if there is no known reason.

    NeoGo with SaveInvocations writes no log entry for a transfer made by a contract call (nspcc-dev/neo-go#4558).
    0.125.0 fixes that for new blocks only: it opens an older database as it is and does not fill the gaps. A database
    keeps the setting it was created with, so the setting says enough, whatever the version."""
    if not isinstance(version, dict):  # an RpcError, or nothing usable
        return f"did not say how it runs ({version}), so its transfer log may miss transfers"
    app = version.get("application") or {}
    if app.get("saveinvocations"):
        network = (version.get("protocol") or {}).get("network")
        node = {860833102: NETWORKS["mainnet"][0], 894710606: NETWORKS["testnet"][0]}.get(network, "one without that setting")
        return f"runs with SaveInvocations, so its transfer log can miss transfers (nspcc-dev/neo-go#4558); use {node}"
    agent = version.get("useragent")
    if "saveinvocations" in app:  # says no
        return None
    if not agent:
        return "did not name its software, so its transfer log may miss transfers"
    m = re.match(r"/NEO-GO:v?0\.(\d+)\.", str(agent))
    if m and 108 <= int(m.group(1)) < 112:  # the setting exists since 0.108.0, getversion shows it since 0.112.0
        return (f"runs {str(agent).strip('/')}, which does not say whether it uses SaveInvocations, so its transfer log may "
                "miss transfers (nspcc-dev/neo-go#4558); use a node with NeoGo 0.112.0 or later")
    return None


def _slim(method: str, result: Any) -> Any:
    """Drop the bulky fields this tool never reads, to keep test fixtures small."""
    if not isinstance(result, dict):
        return result
    if method in ("invokefunction", "invokefunctionhistoric"):
        return {k: result.get(k) for k in ("state", "stack", "exception")}
    if method == "getblockheader":
        return {k: result[k] for k in ("hash", "index", "time") if k in result}
    if method == "getblock":
        txs = [{k: t.get(k) for k in ("hash", "sender", "sysfee", "netfee")} for t in result.get("tx") or []]
        return {"hash": result.get("hash"), "index": result.get("index"), "time": result.get("time"), "tx": txs}
    if method == "getrawtransaction":
        keep = ("hash", "sender", "sysfee", "netfee", "vmstate", "blockhash", "blocktime")
        return {k: result[k] for k in keep if k in result}
    if method == "getapplicationlog":
        ex = []
        for e in result.get("executions") or []:
            notes = [n for n in e.get("notifications") or [] if n.get("eventname") == "Vote"]
            ex.append({"trigger": e.get("trigger"), "vmstate": e.get("vmstate"), "notifications": notes})
        return {"txid": result.get("txid"), "executions": ex}
    if method == "getversion":
        out = {k: result[k] for k in ("useragent", "application") if k in result}
        return {**out, "protocol": {"network": (result.get("protocol") or {}).get("network")}}
    return result


class RecordingRpc:
    """Wraps an Rpc and remembers every answer, so a session can be saved as a test fixture."""

    def __init__(self, inner: Rpc):
        self.inner = inner
        self.tape: dict[str, Any] = {}

    def call(self, method: str, params: Sequence[Any] = ()) -> Any:
        try:
            res = self.inner.call(method, params)
        except RpcError as exc:
            self.tape[_key(method, params)] = {"__error__": str(exc), "code": exc.code}
            raise
        self.tape[_key(method, params)] = _slim(method, res)
        return res

    def now_ms(self) -> int | None:
        self.tape[_key("now", [])] = self.inner.now_ms()
        return self.tape[_key("now", [])]

    @property
    def lanes(self) -> int:
        return self.inner.lanes

    def batch(self, requests: Sequence[tuple[str, Sequence[Any]]], lane: int = 0) -> list[Any]:
        try:
            res = self.inner.batch(requests, lane)
        except RpcError as exc:
            # Remember the failure per request; a later single call may overwrite it with a success.
            for m, p in requests:
                self.tape.setdefault(_key(m, p), {"__error__": str(exc), "code": exc.code})
            raise
        for (m, p), r in zip(requests, res):
            self.tape[_key(m, p)] = {"__error__": str(r), "code": r.code} if isinstance(r, RpcError) else _slim(m, r)
        return res

    def log_versions(self) -> list[tuple[str, Any]]:
        res = self.inner.log_versions()
        for _url, v in sorted(res, key=lambda x: bool(log_gaps(x[1]))):  # the tape has one node: keep a gap if any has one
            self.tape[_key("getversion", [])] = ({"__error__": str(v), "code": v.code} if isinstance(v, RpcError)
                                                 else _slim("getversion", v))
        return res

    def save(self, path: str) -> None:
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(self.tape, fh, indent=0, sort_keys=True)
            fh.write("\n")


class ReplayRpc:
    """Answers from a recorded tape; raises if asked for something that was not recorded."""

    def __init__(self, tape: dict[str, Any]):
        self.tape = tape
        self.calls = 0

    @classmethod
    def load(cls, path: str) -> "ReplayRpc":
        with open(path, encoding="utf-8") as fh:
            return cls(json.load(fh))

    def _get(self, method: str, params: Sequence[Any]) -> Any:
        key = _key(method, params)
        if key not in self.tape:
            raise KeyError(f"not in fixture: {key[:160]}")
        val = self.tape[key]
        if isinstance(val, dict) and "__error__" in val:
            return RpcError(val["__error__"], val.get("code"))
        return val

    def call(self, method: str, params: Sequence[Any] = ()) -> Any:
        self.calls += 1
        val = self._get(method, params)
        if isinstance(val, RpcError):
            raise val
        return val

    def log_versions(self) -> list[tuple[str, Any]]:
        return [("this node", self._get("getversion", []))]

    def now_ms(self) -> int | None:
        return self.tape.get(_key("now", []))

    lanes = 1

    def batch(self, requests: Sequence[tuple[str, Sequence[Any]]], lane: int = 0) -> list[Any]:
        self.calls += 1
        out = [self._get(m, p) for m, p in requests]
        if len(out) > 1 and all(isinstance(r, RpcError) for r in out):
            raise out[0]  # the whole batch failed when it was recorded
        return out
