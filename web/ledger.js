/* n3-ledger in the browser: the same ledger as src/n3ledger/ledger.py, built from public Neo N3 JSON-RPC.
 *
 * No dependencies and no DOM access. tests/test_web.py runs this file on every recorded mainnet fixture and requires
 * the CSV files and the checks to be identical to the Python tool's. Amounts are BigInt throughout.
 */
(function (root) {
"use strict";

const VERSION = "0.5.0";
const NEO = "0xef4073a0f2b305a38ec4050e4d3d28bc40ea63f5";
const GAS = "0xd2a4cff31913016155e38e474a2c06d08be276cf";
const PAGE = 1000; // NeoGo's maximum page size for getnep17transfers / getnep11transfers
const NFT_LIST_MAX = 100; // NeoGo's default MaxNEP11Tokens: getnep11balances stops there, in no fixed contract order
const NOBODY = "0x" + [..."n3-ledger no account"].map((c) => c.charCodeAt(0).toString(16)).join(""); // a contract that gives this account a balance invents them
const WINDOW_DAYS = 30;
const FANOUT = 32;
const DAY_MS = 86400000;
const MAX_BATCH = 40;
// Nodes with a complete transfer log. mainnet5, testnet1 and testnet2.neo.coz.io run with SaveInvocations: see logGaps().
const NETWORKS = {
  mainnet: [1, 2, 3, 4].map((i) => `https://mainnet${i}.neo.coz.io:443`),
  testnet: ["https://rpc.t5.n3.nspcc.ru:20331"],
};

class LedgerError extends Error {}
class InputError extends LedgerError {} // the address or the dates have to be corrected
class RpcError extends Error {
  constructor(message, code) { super(message); this.code = code === undefined ? null : code; }
}

// -- codec ---------------------------------------------------------------------------------
const B58 = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz";
const hex = (b) => Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
const unhex = (s) => Uint8Array.from(s.match(/../g) || [], (x) => parseInt(x, 16));
const b64e = (b) => btoa(String.fromCharCode(...b));
const b64d = (s) => Uint8Array.from(atob(s || ""), (c) => c.charCodeAt(0));
const cmp = (a, b) => (a < b ? -1 : a > b ? 1 : 0);

async function checksum(b) {
  const once = await crypto.subtle.digest("SHA-256", b);
  return new Uint8Array(await crypto.subtle.digest("SHA-256", once)).slice(0, 4);
}

async function hashToAddress(h) { // '0x…' (big-endian) -> N… address
  const body = new Uint8Array(25);
  body[0] = 0x35;
  body.set(unhex(h.slice(2)).reverse(), 1);
  body.set(await checksum(body.slice(0, 21)), 21);
  let n = BigInt("0x" + hex(body)), out = "";
  for (; n; n /= 58n) out = B58[Number(n % 58n)] + out;
  return out; // the first byte is 0x35, so there are never leading zeros to pad
}

async function toHash(ref) { // N… address -> '0x…' (big-endian)
  ref = ref.trim();
  if (ref.startsWith("N") && ref.length === 34) {
    let n = 0n;
    for (const ch of ref) {
      const i = B58.indexOf(ch);
      if (i < 0) throw new InputError(`not a valid Neo N3 address: ${ref} (the character '${ch}' is never used in one)`);
      n = n * 58n + BigInt(i);
    }
    const raw = unhex(n.toString(16).padStart(50, "0"));
    if (raw.length !== 25 || raw[0] !== 0x35 || hex(await checksum(raw.slice(0, 21))) !== hex(raw.slice(21)))
      throw new InputError(`not a valid Neo N3 address: ${ref}`);
    return "0x" + hex(raw.slice(1, 21).reverse());
  }
  // The command line reads this as a script hash. Here it is more likely an address of another chain, and a wrong account's
  // history would look checked.
  if (/^(0x)?[0-9a-f]{40}$/i.test(ref))
    throw new InputError(`${ref} is not a Neo N3 address. Neo N3 addresses start with N. A 0x address belongs to Neo X or Ethereum, ` +
      "which this page does not read");
  if (ref.startsWith("A") && ref.length === 34)
    throw new InputError(`${ref} looks like a Neo Legacy address; this reads Neo N3 accounts, whose addresses start with N`);
  throw new InputError(`not a script hash or address: ${ref} (a Neo N3 address starts with N and has 34 characters)`);
}

function stackValue(item) {
  const { type: t, value: v } = item;
  if (t === "Integer") return BigInt(v);
  if (t === "ByteString" || t === "Buffer") return b64d(v);
  return v;
}

function formatAmount(raw, decimals) { // exact: 123456789n, 8 -> '1.23456789'
  const sign = raw < 0n ? "-" : "";
  if (raw < 0n) raw = -raw;
  if (decimals <= 0) return sign + raw;
  const d = 10n ** BigInt(decimals);
  const frac = (raw % d).toString().padStart(decimals, "0").replace(/0+$/, "");
  return sign + raw / d + (frac ? "." + frac : "");
}
const gas = (raw) => formatAmount(raw, 8);
const thousands = (n) => String(n).replace(/\B(?=(\d{3})+$)/g, ",");

// -- dates and blocks -----------------------------------------------------------------------
function parseDay(s) { // '2026-11-24' (or a full ISO time) -> unix milliseconds, UTC
  s = s.trim();
  let ms = NaN;
  if (/^\d{4}-\d\d-\d\d$/.test(s)) {
    ms = Date.parse(s + "T00:00:00Z");
    if (!isNaN(ms) && new Date(ms).toISOString().slice(0, 10) !== s) ms = NaN; // 2026-02-30
  } else if (/^\d{4}-\d\d-\d\d[T ]/.test(s)) ms = Date.parse(/(z|[+-]\d\d:\d\d)$/i.test(s) ? s : s + "Z");
  if (isNaN(ms)) throw new InputError(`not a date: '${s}' (use YYYY-MM-DD)`);
  return ms;
}

function dayRange(start, end) {
  const lo = parseDay(start);
  let hi = parseDay(end);
  if (end.trim().length === 10) hi += DAY_MS - 1; // YYYY-MM-DD: through the end of that day
  else if (hi % 1000 === 0 && !end.includes(".")) hi += 999; // that whole second: block times have milliseconds
  if (hi < lo) throw new InputError(`the last day ${end} is before the first day ${start}`);
  return [lo, hi];
}

const when = (ms) => new Date(ms).toISOString().slice(0, 19).replace("T", " ") + "Z";

async function times(rpc, heights) {
  const res = await rpc.batch(heights.map((h) => ["getblockheader", [h, true]]));
  const out = new Map();
  heights.forEach((h, i) => {
    if (res[i] instanceof RpcError) throw res[i];
    out.set(h, Number(res[i].time));
  });
  return out;
}

async function lastBlockAt(rpc, target, tip) { // last block with time <= target; null before genesis
  let lo = 0, hi = tip;
  const t = await times(rpc, [lo, hi]);
  if (target < t.get(lo)) return null;
  if (target >= t.get(hi)) return [hi, t.get(hi)];
  while (hi - lo > 1) {
    const step = Math.max(1, Math.floor((hi - lo) / (FANOUT + 1)));
    const probes = new Set();
    for (let i = 1; i <= FANOUT; i++) probes.add(Math.min(hi - 1, lo + step * i));
    probes.delete(lo);
    const list = [...probes].sort((a, b) => a - b);
    for (const [h, v] of await times(rpc, list)) t.set(h, v);
    for (const h of list) {
      if (t.get(h) <= target) lo = h;
      else { hi = h; break; }
    }
  }
  return [lo, t.get(lo)];
}

async function blockSpan(rpc, loMs, hiMs) {
  const tip = Number(await rpc.call("getblockcount", [])) - 1;
  const before = await lastBlockAt(rpc, loMs - 1, tip);
  const first = before === null ? 0 : before[0] + 1;
  const last = await lastBlockAt(rpc, hiMs, tip);
  if (last === null || first > last[0]) return null;
  return [first, (await times(rpc, [first])).get(first), last[0], last[1], last[0] === tip && last[1] < hiMs];
}

// -- JSON-RPC -------------------------------------------------------------------------------
class Rpc {
  constructor(urls, { timeout = 30000, retries = 3, notice = () => {} } = {}) { // notice: told of a node without an answer, "" later
    Object.assign(this, { urls, timeout, retries, notice, preferred: 0, logUrls: new Set() }); // logUrls: whose transfer log was read
  }

  async post(body) {
    let last;
    const readsLog = [body].flat().some((r) => r.method.startsWith("getnep"));
    for (let attempt = 0; attempt < this.retries; attempt++) {
      let serverErrors = 0;
      for (let i = 0; i < this.urls.length; i++) {
        const at = (this.preferred + i) % this.urls.length;
        try {
          const r = await fetch(this.urls[at], {
            method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body),
            signal: AbortSignal.timeout(this.timeout), credentials: "omit", referrerPolicy: "no-referrer",
          });
          if (!r.ok) {
            if (r.status >= 500) serverErrors++;
            throw new Error(`HTTP ${r.status}`);
          }
          const out = await r.json();
          this.preferred = at;
          if (last) this.notice("");
          if (readsLog) this.logUrls.add(this.urls[at]);
          return out;
        } catch (exc) { last = exc; }
        const next = this.urls[(at + 1) % this.urls.length];
        this.notice(`${new URL(this.urls[at]).hostname} gave no answer, ` +
          (next === this.urls[at] ? "asking it again" : `asking ${new URL(next).hostname}`));
      }
      if (serverErrors === this.urls.length) break; // every node failed on this exact request
      if (attempt + 1 < this.retries) await new Promise((ok) => setTimeout(ok, Math.min(2 ** attempt, 8) * 1000));
    }
    throw new RpcError(`no RPC endpoint answered (${this.urls.join(", ")}): ${last && last.message}`);
  }

  async call(method, params) {
    const out = await this.post({ jsonrpc: "2.0", id: 1, method, params });
    if (out.error) throw new RpcError(`${method}: ${out.error.message} ${out.error.data || ""}`.trim(), out.error.code);
    return out.result;
  }

  nowMs() { return Date.now(); } // to tell dates that are over from dates that are not

  async logVersions() { // [URL, getversion answer or RpcError] of every node whose transfer log was read, asked directly
    return Promise.all([...this.logUrls].sort(cmp).map(async (url) => {
      try { return [url, await new Rpc([url], this).call("getversion", [])]; }
      catch (exc) { if (!(exc instanceof RpcError)) throw exc; return [url, exc]; }
    }));
  }

  async batch(requests) { // errors become RpcError objects in the list
    const results = [];
    for (let s = 0; s < requests.length; s += MAX_BATCH) {
      const chunk = requests.slice(s, s + MAX_BATCH);
      const out = await this.post(chunk.map(([method, params], id) => ({ jsonrpc: "2.0", id, method, params })));
      if (!Array.isArray(out)) throw new RpcError(`batch refused: ${JSON.stringify(out.error)}`);
      const byId = new Map(out.map((r) => [r.id, r]));
      chunk.forEach(([method], id) => {
        const r = byId.get(id);
        if (!r) results.push(new RpcError(`${method}: missing from batch response`));
        else if (r.error) results.push(new RpcError(`${method}: ${r.error.message}`, r.error.code));
        else results.push(r.result);
      });
    }
    return results;
  }
}

function logGaps(version) { // why a node's transfer log cannot be trusted, or null; the reasons are in rpc.py
  if (version instanceof RpcError || !version || typeof version !== "object" || Array.isArray(version))
    return `did not say how it runs (${version instanceof RpcError ? version.message : Array.isArray(version) ? JSON.stringify(version) : version ?? "None"}), so its transfer log may miss transfers`;
  const app = version.application || {}, agent = version.useragent;
  if (app.saveinvocations) {
    const node = { 860833102: NETWORKS.mainnet[0], 894710606: NETWORKS.testnet[0] }[version.protocol?.network] ?? "one without that setting";
    return `runs with SaveInvocations, so its transfer log can miss transfers (nspcc-dev/neo-go#4558); use ${node}`;
  }
  if ("saveinvocations" in app) return null; // says no
  if (!agent) return "did not name its software, so its transfer log may miss transfers";
  const m = /^\/NEO-GO:v?0\.(\d+)\./.exec(String(agent));
  if (m && m[1] >= 108 && m[1] < 112) // the setting exists since 0.108.0, getversion shows it since 0.112.0
    return `runs ${String(agent).replace(/^\/+|\/+$/g, "")}, which does not say whether it uses SaveInvocations, so its transfer log may ` +
      "miss transfers (nspcc-dev/neo-go#4558); use a node with NeoGo 0.112.0 or later";
  return null;
}

async function strictBatch(rpc, method, params) {
  const res = params.length ? await rpc.batch(params.map((p) => [method, p])) : [];
  res.forEach((r, i) => { if (r instanceof RpcError) throw new LedgerError(`${method} ${params[i][0]}: ${r.message}`); });
  return res;
}

// -- building -------------------------------------------------------------------------------
async function fetchTransfers(rpc, address, loMs, hiMs, progress, method) {
  const std = method === "getnep11transfers" ? "NEP-11" : "NEP-17";
  const out = [];
  for (let ws = loMs; ws <= hiMs; ws += WINDOW_DAYS * DAY_MS) {
    const we = Math.min(ws + WINDOW_DAYS * DAY_MS - 1, hiMs);
    let prev = null;
    for (let page = 0; ; page++) {
      const res = await rpc.call(method, [address, ws, we, PAGE, page]);
      const sent = res.sent || [], recv = res.received || [];
      const seen = JSON.stringify([sent, recv]);
      if (page && seen === prev) throw new LedgerError(`the node ignores the page parameter of ${method}; use a NeoGo node`);
      prev = seen;
      for (const e of sent) out.push({ ...e, dir: "sent" });
      for (const e of recv) out.push({ ...e, dir: "received" });
      const n = sent.length + recv.length;
      progress(`${std} transfers ${when(ws).slice(0, 10)} to ${when(we).slice(0, 10)}, page ${page + 1}: ${n} entries`);
      if (n < PAGE) break;
    }
  }
  return out;
}

async function assetInfo(rpc, hashes, nep11) {
  const reqs = hashes.flatMap((h) => [["invokefunction", [h, "symbol", []]], ["invokefunction", [h, "decimals", []]]]);
  const res = reqs.length ? await rpc.batch(reqs) : [];
  const out = new Map();
  hashes.forEach((h, i) => {
    let symbol = h.slice(0, 10), decimals = 0, known = false; // false: amounts are in smallest units
    try {
      const s = stackValue(res[2 * i].stack[0]), d = stackValue(res[2 * i + 1].stack[0]);
      if (s instanceof Uint8Array && typeof d === "bigint" && d >= 0n && d <= 255n) {
        symbol = new TextDecoder("utf-8", { ignoreBOM: true }).decode(s);
        decimals = Number(d);
        known = true;
      }
    } catch { /* keep the short hash */ }
    out.set(h, { hash: h, symbol, decimals, known, nep11: nep11.has(h), fmt: (raw) => formatAmount(raw, decimals) });
  });
  // Any contract may call itself "GAS". A symbol that is also NEO's, GAS's or another token's here, or that is not
  // printable ASCII as NEP-17 asks (so it can look like another), gets the contract hash.
  const all = [...out.values()].filter((a) => a.hash !== NEO && a.hash !== GAS), seen = new Map([["NEO", 1], ["GAS", 1]]);
  for (const a of all) seen.set(a.symbol.toUpperCase(), (seen.get(a.symbol.toUpperCase()) || 0) + 1);
  const twins = all.filter((a) => seen.get(a.symbol.toUpperCase()) > 1 || !/^[!-~]+$/.test(a.symbol));
  for (const a of twins) a.symbol = `${a.symbol} ${a.hash}`;
  return out;
}

function integer(item) { // a balance as the VM would read it: Integer, or up to 32 little-endian bytes; null if neither
  const v = stackValue(item);
  if (typeof v === "bigint") return v;
  if (!(v instanceof Uint8Array) || v.length > 32) return null;
  return v.length ? BigInt.asIntN(8 * v.length, BigInt("0x" + hex(Uint8Array.from(v).reverse()))) : 0n;
}

async function build(rpc, ref, start, end, progress = () => {}) {
  const myHash = await toHash(ref);
  const address = await hashToAddress(myHash);
  const [loMs, hiMs] = dayRange(start, end);
  const led = { address, loMs, hiMs, firstBlock: null, lastBlock: null, rows: [], assets: new Map(), opening: new Map(),
                closing: new Map(), checks: [], entries: 0, unfinished: false, lastTime: null };
  const check = (name, ok, detail) => led.checks.push({ name, ok, detail }); // ok null = could not be checked
  const meB64 = b64e(unhex(myHash.slice(2)).reverse());

  progress("finding the first and last block of these dates");
  const now = rpc.nowMs(); // before the newest block is asked for: that block may be older than the end, not the node late
  const span = await blockSpan(rpc, loMs, hiMs);
  if (span === null) { check("range", null, "no blocks in this date range"); return led; }
  let firstTime, lastTime;
  [led.firstBlock, firstTime, led.lastBlock, lastTime, led.unfinished] = span; // unfinished: the range ends in the future
  led.lastTime = lastTime;
  if (led.unfinished && now !== null && now > hiMs) { // the dates are over, but this node has not got there yet
    led.unfinished = false;
    check("range", null, `these dates are over, but this node's newest block is from ${when(lastTime)}: anything later is ` +
      "missing; try again or use another node");
  }

  const entries = await fetchTransfers(rpc, address, firstTime, lastTime, progress, "getnep17transfers");
  const nfts = await fetchTransfers(rpc, address, firstTime, lastTime, progress, "getnep11transfers");
  for (const e of nfts) e.tokenid = (e.tokenid || "").toLowerCase();
  entries.push(...nfts);
  led.entries = entries.length;
  for (const e of entries) { e.amt = BigInt(e.amount); e.assethash = e.assethash.toLowerCase(); }

  // Which entries without a counterparty are block-level (their txhash is the block hash)?
  const nullBlocks = [...new Set(entries.filter((e) => !e.transferaddress).map((e) => e.blockindex))].sort((a, b) => a - b);
  const hashes = await strictBatch(rpc, "getblockhash", nullBlocks.map((b) => [b]));
  const bhash = new Map(nullBlocks.map((b, i) => [b, hashes[i]]));

  const rows = new Map(), burns = new Map(), blockRows = new Map();
  const newRow = (block, time, txid) => ({ block, time, txid, kind: "other", feePayer: null, fee: 0n, claimed: 0n,
                                           deltas: new Map(), counterparties: [], legs: [], notes: [], vmstate: null });
  const row = (txid, block, time) => {
    if (!rows.has(txid)) rows.set(txid, newRow(block, time, txid));
    return rows.get(txid);
  };
  const add = (m, k, v) => m.set(k, (m.get(k) || 0n) + v);
  const note = (r, s) => { if (!r.notes.includes(s)) r.notes.push(s); };

  for (const e of entries) {
    const blk = e.blockindex, other = e.transferaddress, asset = e.assethash;
    const signed = e.dir === "sent" ? -e.amt : e.amt, incoming = e.dir !== "sent";
    if (!other && e.txhash === bhash.get(blk)) {
      if (!incoming && asset === GAS) add(burns, blk, e.amt); // fees of this account's transactions in the block
      else {
        if (!blockRows.has(blk)) blockRows.set(blk, newRow(blk, e.timestamp, e.txhash));
        const r = blockRows.get(blk);
        add(r.deltas, asset, signed);
        note(r, (incoming && asset === GAS ? "block reward" : "block-level mint/burn") + " (txid is the block hash)");
      }
      continue;
    }
    const r = row(e.txhash, blk, e.timestamp);
    if (other === address) { note(r, "self-transfer"); continue; } // moves nothing; logged as two "sent" entries
    if (!other && asset === GAS && incoming) { r.claimed += e.amt; continue; } // NEO's GAS distribution
    const party = other || (incoming ? "(mint)" : "(burn)");
    add(r.deltas, asset, signed);
    r.legs.push([asset, signed, party, e.tokenid || ""]);
    if (!r.counterparties.includes(party)) r.counterparties.push(party);
  }

  // Fee burns -> this account's own transactions in that block.
  progress(`matching fees in ${burns.size} block(s)`);
  let feeOk = true;
  const feeDetail = [], own = [];
  const burnBlocks = [...burns.keys()].sort((a, b) => a - b);
  (await strictBatch(rpc, "getblock", burnBlocks.map((b) => [b, true]))).forEach((b, i) => {
    const blk = burnBlocks[i];
    const mine = (b.tx || []).filter((t) => t.sender === address);
    const feeOf = (t) => BigInt(t.sysfee) + BigInt(t.netfee);
    const fees = mine.reduce((s, t) => s + feeOf(t), 0n);
    if (fees !== burns.get(blk)) {
      feeOk = false;
      feeDetail.push(`block ${thousands(blk)}: burnt ${burns.get(blk)} but own transactions' fees add up to ${fees}`);
    }
    for (const t of mine) {
      const r = row(t.hash, blk, Number(b.time));
      r.feePayer = address;
      r.fee = feeOf(t);
      own.push(t.hash);
    }
  });

  // Sender (fee payer) of every other transaction.
  const others = [...rows.keys()].filter((t) => rows.get(t).feePayer === null);
  (await strictBatch(rpc, "getrawtransaction", others.map((t) => [t, true]))).forEach((tx, i) => {
    const r = rows.get(others[i]);
    r.feePayer = tx.sender || null;
    r.vmstate = tx.vmstate || null;
    if (r.feePayer === address) { // the account sent it, so its fee burn must be in the log
      feeOk = false;
      feeDetail.push(`${others[i]}: sent by this account but no fee burn found in block ${thousands(r.block)}`);
    }
  });
  if (!burns.size && !feeOk) feeDetail.push("this node's transfer log has no fee burns at all (the C# TokensTracker plugin " +
    "does not record them), so fees and fee-only transactions cannot be found; use a NeoGo node such as the default");

  // Votes and faults of the account's own transactions.
  own.sort(cmp);
  (await strictBatch(rpc, "getapplicationlog", own.map((t) => [t]))).forEach((log, i) => {
    const r = rows.get(own[i]);
    const ex = (log.executions || []).filter((x) => x.trigger === "Application");
    r.vmstate = ex.length ? ex[0].vmstate : null;
    for (const x of ex) for (const n of (x.vmstate === "HALT" && x.notifications) || []) {
      const st = (n.state && n.state.value) || [];
      if (n.contract !== NEO || n.eventname !== "Vote" || !st.length || st[0].value !== meB64) continue;
      r.kind = "vote";
      const to = st.length > 2 ? st[2].value : null;
      r.notes.push(to ? `vote for ${hex(b64d(to))}` : "vote cleared");
    }
  });

  for (const r of rows.values()) {
    if (r.kind !== "vote") {
      if ([...r.deltas.values()].some((v) => v) && r.counterparties.some((p) => p !== "(mint)" && p !== "(burn)")) r.kind = "transfer";
      else if (r.claimed || r.notes.includes("self-transfer")) r.kind = "claim";
      else if (r.feePayer === address && !r.deltas.size) r.kind = "fee-only";
    }
    if (r.vmstate && r.vmstate !== "HALT") r.notes.push(`${r.vmstate}: only the fee was charged`);
  }
  led.rows = [...rows.values(), ...blockRows.values()].sort((a, b) => a.block - b.block || cmp(a.txid, b.txid));
  check("fees", feeOk, feeOk ? `exact fee found for each of the transactions sent by this account (${own.length})`
                             : feeDetail.join("; "));

  const rank = (a) => (a === NEO ? 0 : a === GAS ? 1 : 2);
  const assets = [...new Set([NEO, GAS, ...entries.map((e) => e.assethash)])].sort((a, b) => rank(a) - rank(b) || cmp(a, b));
  led.assets = await assetInfo(rpc, assets, new Set(nfts.map((e) => e.assethash)));
  await reconcile(rpc, led, myHash, check, progress);
  await checkOtherTokens(rpc, led, myHash, check, progress);
  await checkOwners(rpc, led, myHash, check, progress);
  // Every check above starts from the transfer log: if that can miss transfers, one that passed proves nothing.
  const gaps = (await rpc.logVersions()).map(([url, v]) => [url, logGaps(v)]).filter(([, why]) => why);
  if (gaps.length) {
    for (const c of led.checks) if (c.ok) Object.assign(c, { ok: null, detail: "not verifiable on this node (see transfer log)" });
    check("transfer log", null, gaps.map(([url, why]) => `${url} ${why}`).join("; "));
  }
  return led;
}

function net(r, asset) { // change of the account's balance of `asset` caused by this row
  return (r.deltas.get(asset) || 0n) + (asset === GAS ? r.claimed - r.fee : 0n);
}

async function balances(rpc, height, myHash, assets, opening) { // BigInt, or a string saying why not
  const out = new Map();
  if (height < 0) { for (const a of assets) out.set(a, 0n); return out; }
  const acct = { type: "Hash160", value: myHash };
  let res;
  try {
    res = await rpc.batch(assets.map((a) => ["invokefunctionhistoric", [height, a, "balanceOf", [acct]]]));
  } catch (exc) {
    if (!(exc instanceof RpcError)) throw exc;
    res = assets.map(() => exc); // the whole batch was refused
  }
  assets.forEach((a, i) => {
    const r = res[i];
    if (r instanceof RpcError) out.set(a, r.code === -32601
      ? "this node has no invokefunctionhistoric, which only NeoGo serves; use a NeoGo node such as the default"
      : `invokefunctionhistoric failed: ${r.message}`);
    else if (r.state !== "HALT" || !(r.stack || []).length) {
      const why = String(r.exception ?? "None");
      if (why.includes(`called contract ${a.slice(2)} not found`))
        out.set(a, opening ? 0n : `the token contract no longer exists at block ${thousands(height)}`);
      else out.set(a, `balanceOf faulted: ${why}`);
    } else out.set(a, integer(r.stack[0]) ?? `balanceOf gave ${r.stack[0].type}, not a number`);
  });
  return out;
}

async function reconcile(rpc, led, myHash, check, progress) { // opening + rows = closing, per asset
  const assets = [...led.assets.keys()];
  progress(`checking balances at blocks ${thousands(led.firstBlock - 1)} and ${thousands(led.lastBlock)}`);
  const [before, after] = await Promise.all([
    balances(rpc, led.firstBlock - 1, myHash, assets, true),
    balances(rpc, led.lastBlock, myHash, assets, false)]);
  for (const a of assets) {
    const { symbol, fmt, known } = led.assets.get(a), o = before.get(a), c = after.get(a), name = `balance ${symbol}`;
    led.opening.set(a, typeof o === "bigint" ? o : null);
    led.closing.set(a, typeof c === "bigint" ? c : null);
    if (typeof o !== "bigint" || typeof c !== "bigint") {
      check(name, null, `not verifiable on this node (${typeof o !== "bigint" ? o : c})`);
      continue;
    }
    const moved = led.rows.reduce((s, r) => s + net(r, a), 0n);
    if (o + moved === c && !known) check(name, null, "not verifiable on this node (the token gave no symbol or decimals, so its " +
      "amounts are in smallest units)");
    else if (o + moved === c) check(name, true, `opening ${fmt(o)} ${moved >= 0n ? "+" : "-"} ${fmt(moved < 0n ? -moved : moved)} = closing ${fmt(c)}`);
    else check(name, false, `opening ${fmt(o)} + rows ${fmt(moved)} = ${fmt(o + moved)}, but balanceOf after block ` +
      `${thousands(led.lastBlock)} is ${fmt(c)} (difference ${fmt(c - o - moved)}): rows are missing or wrong`);
  }
}

async function checkOtherTokens(rpc, led, myHash, check, progress) { // tokens held today that the transfer log never named
  const name = "other tokens", moved = new Map(); // contract -> block of its last transfer for this account, 0 = none known
  let nfts = 0;
  try {
    for (const m of ["getnep17balances", "getnep11balances"])
      for (const b of (await rpc.call(m, [led.address])).balance || []) {
        nfts += (b.tokens || []).length;
        moved.set(b.assethash.toLowerCase(), Math.max(...(b.tokens && b.tokens.length ? b.tokens : [b]).map((x) => Number(x.lastupdatedblock || 0))));
      }
  } catch (exc) {
    if (!(exc instanceof RpcError)) throw exc;
    check(name, null, `not verifiable on this node (${exc.message})`);
    return;
  }
  const others = [...moved.keys()].filter((a) => !led.assets.has(a)).sort(cmp);
  const lost = others.filter((a) => moved.get(a) && led.firstBlock <= moved.get(a) && moved.get(a) <= led.lastBlock)
    .map((a) => `${a} last moved in block ${thousands(moved.get(a))}, inside these dates`);
  let unknown = [], silent = others.filter((a) => !moved.get(a)); // held, but the node knows no transfer: fake tokens do that
  if (silent.length) {
    progress(`checking ${silent.length} token(s) without a known transfer`);
    const nobody = await balances(rpc, led.lastBlock, NOBODY, silent, true);
    unknown = silent.filter((a) => typeof nobody.get(a) === "string").map((a) => `${a}: ${nobody.get(a)}`);
    silent = silent.filter((a) => nobody.get(a));
  }
  // Of the rest that moved later or silently, what the account held at both ends of the range is on chain.
  const later = others.filter((a) => !silent.includes(a) && !(moved.get(a) > 0 && moved.get(a) <= led.lastBlock));
  if (later.length) {
    progress(`checking ${later.length} other token(s) at blocks ${thousands(led.firstBlock - 1)} and ${thousands(led.lastBlock)}`);
    const [before, after] = await Promise.all([
      balances(rpc, led.firstBlock - 1, myHash, later, true),
      balances(rpc, led.lastBlock, myHash, later, true)]); // not deployed yet = held nothing
    for (const a of later) {
      const o = before.get(a), c = after.get(a);
      if (typeof o === "string" || typeof c === "string") unknown.push(`${a}: ${typeof o === "string" ? o : c}`);
      else if (o !== c) lost.push(`${a} went from ${o} to ${c} (smallest units)`);
    }
  }
  if (nfts >= NFT_LIST_MAX) unknown.push(`it lists ${nfts} NFTs and NeoGo stops at ${NFT_LIST_MAX}, so there may be more`);
  if (lost.length) check(name, false, "the transfer log has no entry for " + lost.join("; "));
  else if (unknown.length) check(name, null, `not verifiable on this node (${unknown[0]})`);
  else check(name, true, `${others.length - silent.length} more held today, none found to have moved in these dates` + (silent.length
    ? `; ignored ${silent.length} that claim a balance even for an account nobody has, as fake tokens do: ${silent.join(", ")}` : ""));
}

async function checkOwners(rpc, led, myHash, check, progress) { // each NFT id moved is where its last move says
  const legs = [], unchecked = new Set(); // unchecked: an id of a divisible NFT can have several owners
  for (const r of led.rows) for (const [a, v, , t] of r.legs) {
    const asset = led.assets.get(a);
    if (!t || !v || !asset.nep11) continue;
    if (asset.known && asset.decimals === 0) legs.push([r.block, v < 0n ? 1 : 0, a, t]);
    else unchecked.add(asset.symbol);
  }
  legs.sort((x, y) => x[0] - y[0] || x[1] - y[1]); // within one block, an id in and out: in first
  const moves = new Map(), ends = new Map(); // ends: per block, ins minus outs; 0 means it ended as it began
  for (const [b, out, a, t] of legs) {
    const k = a + " " + t;
    if (!moves.has(k)) { moves.set(k, []); ends.set(k, new Map()); }
    moves.get(k).push(out ? -1 : 1);
    ends.get(k).set(b, (ends.get(k).get(b) || 0) + (out ? -1 : 1));
  }
  // The last block that changed who holds the id: 1 in, -1 out; undefined when it only came and left within single blocks.
  const last = (k) => [...ends.get(k).values()].filter((n) => n).pop();
  const all = [...moves.keys()].sort(cmp), ids = all.filter(last).map((k) => [...k.split(" "), moves.get(k), last(k)]);
  const left = all.filter((k) => !last(k)).map((k) => `${led.assets.get(k.split(" ")[0]).symbol} #${k.split(" ")[1]}`);
  if (!all.length && !unchecked.size) return;
  progress(`checking the owner of ${ids.length} NFT token id(s)`);
  let res;
  try {
    res = await rpc.batch(ids.map(([a, t]) => ["invokefunctionhistoric", [led.lastBlock, a, "ownerOf",
      [{ type: "ByteArray", value: b64e(unhex(t)) }]]]));
  } catch (exc) {
    if (!(exc instanceof RpcError)) throw exc;
    res = ids.map(() => exc);
  }
  const bad = [], skipped = [], trips = [], at = thousands(led.lastBlock);
  for (let i = 0; i < ids.length; i++) {
    const [a, t, m, end] = ids[i], r = res[i], label = `${led.assets.get(a).symbol} #${t}`;
    if (r instanceof RpcError) { skipped.push(`${label}: ${r.message}`); continue; }
    let owner = null;
    if (r.state === "HALT" && (r.stack || []).length) {
      const v = stackValue(r.stack[0]);
      if (v instanceof Uint8Array && v.length === 20) owner = "0x" + hex(v.reverse());
    }
    const held = owner === myHash, want = end > 0; // a burnt token (ownerOf faults) is not held
    const path = m.map((d) => (d > 0 ? "in" : "out")).join(", ");
    if (held !== want) bad.push(`${label} (${path}) should be ${want ? "held" : "gone"}, ownerOf after block ${at} is ` +
      (owner ? await hashToAddress(owner) : "none"));
    else if (m.length > 1) trips.push(`${label} (${path}) ${held ? "held" : "not held"}`);
  }
  const once = (d) => ids.filter(([, , m]) => m.length === 1 && m[0] === d).length;
  if (bad.length) check("nft owners", false, bad.join("; "));
  else if (skipped.length) check("nft owners", null, `not verifiable on this node (${skipped[0]})`);
  else if (unchecked.size) check("nft owners", null, `the token ids of ${[...unchecked].sort(cmp).join(", ")} are not checked, only the ` +
    "total per contract: this check is for NFTs with 0 decimals");
  else check("nft owners", true, [...(ids.length ? [`ownerOf after block ${at} for ${left.length ? `${ids.length} of ${all.length}` : `all ${ids.length}`} ` +
    `token id(s) moved: ${once(1)} received are held, ${once(-1)} sent are not` +
    (trips.length ? `, ${trips.length} moved more than once: ${trips.join("; ")}` : "")] : []),
    ...(left.length ? [`owner not compared for ${left.length}: in and out within one block (${left.join(", ")})`] : [])].join("; "));
}

// -- output ---------------------------------------------------------------------------------
function events(led) { // one line per event, none for 0 tokens; the fee once per transaction and only when this account paid it
  const me = led.address, out = [];
  for (const r of led.rows) {
    const ev = [];
    const add = (event, from, to, amount, asset, tokenId = "") => ev.push({ block: r.block, time: r.time, txid: r.txid,
      event, from, to, amount, asset, fee: 0n, feePaidBy: r.feePayer || "", notes: "", tokenId });
    if (r.feePayer === null) {
      for (const [a, v] of r.deltas) if (v) {
        const name = a === GAS && v > 0n ? "BLOCK REWARD" : v > 0n ? "RECEIVED" : "SENT";
        add(name, v > 0n ? "(block)" : me, v > 0n ? me : "(block)", v, a);
      }
    } else {
      const own = r.feePayer === me;
      let claim = r.claimed;
      if (r.kind === "vote") add("VOTE", me, me, 0n, null);
      else if (r.kind === "claim" && own && claim) { add("GAS CLAIMED", me, me, claim, GAS); claim = 0n; }
      for (const [a, v, c, t] of r.legs.filter((l) => l[1]).sort((x, y) => (x[1] > 0n) - (y[1] > 0n))) // sent before received
        add(v < 0n ? "SENT" : "RECEIVED", v < 0n ? me : c, v < 0n ? c : me, v, a, t);
      if (claim) add("GAS CREDITED", me, me, claim, GAS);
      if (own && !ev.length) add("FEE", me, "", 0n, null);
    }
    if (ev.length) {
      ev[0].fee = r.fee;
      ev[0].notes = r.notes.filter((n) => n !== "self-transfer").join("; ");
    }
    out.push(...ev);
  }
  return out;
}

const csvLine = (cells) => cells.map((x) => {
  const s = String(x);
  return /[",\r\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
}).join(",") + "\r\n";
// Symbols and counterparties come from outside: one that starts like a spreadsheet formula gets a leading apostrophe.
const cellText = (s) => (/^[=+\-@\t\r\n]/.test(s) ? "'" + s : s);
const signed = (s) => (s.startsWith("-") || s === "0" ? s : "+" + s);

function eventsCsv(led) {
  let out = csvLine(["block", "time_utc", "txid", "event", "from", "to", "amount", "asset", "fee_gas", "fee_paid_by", "notes", "token_id"]);
  for (const e of events(led)) {
    const a = e.asset ? led.assets.get(e.asset) : null;
    out += csvLine([e.block, when(e.time), e.txid, e.event, cellText(e.from), cellText(e.to), a ? a.fmt(e.amount) : "0", a ? cellText(a.symbol) : "",
                    gas(e.fee), e.feePaidBy, e.notes, e.tokenId]);
  }
  return out;
}

function rowsCsv(led) {
  const assets = [...led.assets.entries()];
  let out = csvLine(["block", "time_utc", "txid", "kind", ...assets.map(([, a]) => cellText(a.symbol)), "gas_claimed", "fee_paid_gas",
                     "fee_payer", "fee_paid_by_this_account", "transfers", "notes"]);
  for (const r of led.rows) out += csvLine([r.block, when(r.time), r.txid, r.kind,
    ...assets.map(([h, a]) => a.fmt(r.deltas.get(h) || 0n)), gas(r.claimed), gas(r.fee), r.feePayer || "",
    r.feePayer === led.address ? "yes" : "no",
    cellText(r.legs.map(([a, v, c, t]) => `${c} ${signed(led.assets.get(a).fmt(v))} ${led.assets.get(a).symbol}${t ? " #" + t : ""}`).join("; ")),
    r.notes.join("; ")]);
  return out;
}

function totals(led) { // per asset: opening + received - sent + claimed - fees = closing
  return [...led.assets.values()].map((a) => {
    const t = { asset: a, opening: led.opening.get(a.hash), received: 0n, sent: 0n, claimed: 0n, fees: 0n, closing: led.closing.get(a.hash) };
    for (const r of led.rows) {
      const moves = r.legs.length ? r.legs.filter((l) => l[0] === a.hash).map((l) => l[1]) : [r.deltas.get(a.hash) || 0n];
      for (const v of moves) if (v > 0n) t.received += v; else t.sent -= v;
      if (a.hash === GAS) { t.claimed += r.claimed; t.fees += r.fee; }
    }
    return t;
  });
}

const failed = (led) => led.checks.some((c) => c.ok === false);
const verified = (led) => led.checks.every((c) => c.ok === true);

root.N3Ledger = { VERSION, NETWORKS, NEO, GAS, Rpc, RpcError, LedgerError, InputError, build, events, totals, eventsCsv, rowsCsv, failed, verified,
                  when, gas, signed, thousands, toHash, hashToAddress, dayRange, formatAmount };
})(typeof globalThis !== "undefined" ? globalThis : this);
