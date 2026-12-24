// Runs web/ledger.js on one recorded tape: node web_run.js TAPE.json ADDRESS FROM TO -> JSON on stdout.
"use strict";
const fs = require("fs"), path = require("path");
require(path.join(__dirname, "..", "web", "ledger.js"));
const L = globalThis.N3Ledger;
const [tapePath, address, from, to] = process.argv.slice(2);
const tape = JSON.parse(fs.readFileSync(tapePath, "utf8"));

function answer(method, params) {
  const key = JSON.stringify([method, params]);
  if (!(key in tape)) throw new Error(`not in fixture: ${key.slice(0, 160)}`);
  const v = tape[key];
  return v && typeof v === "object" && "__error__" in v ? new L.RpcError(v.__error__, v.code) : v;
}
const rpc = {
  async call(m, p) { const v = answer(m, p); if (v instanceof L.RpcError) throw v; return v; },
  nowMs() { return tape['["now",[]]'] ?? null; }, // null: a recording from before 0.4.2 has no clock
  async logVersions() { return [["this node", answer("getversion", [])]]; },
  async batch(reqs) {
    const out = reqs.map(([m, p]) => answer(m, p));
    if (out.length > 1 && out.every((r) => r instanceof L.RpcError)) throw out[0]; // the whole batch failed when recorded
    return out;
  },
};
L.build(rpc, address, from, to).then((led) => {
  const totals = L.totals(led).map((t) => ({ symbol: t.asset.symbol, adds: typeof t.opening !== "bigint" || typeof t.closing !== "bigint"
    ? null : t.opening + t.received - t.sent + t.claimed - t.fees === t.closing }));
  console.log(JSON.stringify({ events: L.eventsCsv(led), rows: L.rowsCsv(led), checks: led.checks, failed: L.failed(led),
                               verified: L.verified(led), totals,
                               unfinished: led.unfinished, lastTime: led.lastTime }));
}).catch((e) => { console.log(JSON.stringify({ error: e.message })); });
