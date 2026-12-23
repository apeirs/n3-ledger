/* The page around ledger.js. Everything from the chain is written with textContent, never as HTML. */
"use strict";
(() => {
const L = N3Ledger, $ = (id) => document.getElementById(id), MAX_SHOWN = 500;
let current = null;

function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}

function table(target, heads, lines, numeric) {
  const body = el("tbody"), head = el("thead"), tr = el("tr");
  heads.forEach((h, i) => { const th = el("th", h, numeric.includes(i) ? "num" : ""); th.scope = "col"; tr.append(th); });
  head.append(tr);
  for (const line of lines) {
    const row = el("tr");
    line.forEach((c, i) => {
      const td = el("td", c.text ?? c, [numeric.includes(i) ? "num" : "", c.full ? "id" : ""].join(" ").trim());
      if (c.full) td.title = c.full;
      row.append(td);
    });
    body.append(row);
  }
  target.replaceChildren(head, body);
}

const short = (s) => (s.length > 16 ? { text: s.slice(0, 8) + "…" + s.slice(-6), full: s } : s);

const token = (s) => (s.length > 32 ? { text: s.slice(0, 18) + "…" + s.slice(-6), full: s } : s);

function show(led) {
  const { from, to, network } = current;
  $("what").textContent = `${led.address}, ${from} to ${to} (UTC)${network === "testnet" ? ", TestNet" : ""}`;
  const bad = L.failed(led), good = L.verified(led), v = $("verdict");
  v.className = bad ? "bad" : good ? "ok" : "warn";
  v.textContent = bad ? "This history does not match the chain. Do not use the files; see the failed check below."
    : good ? (led.unfinished ? `These dates are not over. Complete up to ${L.when(led.lastTime)}` : "Complete") +
        ": opening balance plus every line equals the closing balance on chain, for every token listed."
    : led.firstBlock === null ? "There are no blocks in these dates."
    : "Some balances could not be checked; see below.";
  table($("totals"), ["Token", "Opening", "Received", "Sent", "GAS claimed", "Fees paid", "Closing", "Contract"],
    L.totals(led).map((t) => [token(t.asset.symbol), ...["opening", "received", "sent", "claimed", "fees", "closing"].map((k) =>
      (t[k] === null || t[k] === undefined ? "not known" : (k === "claimed" || k === "fees") && t.asset.hash !== L.GAS ? "" : t.asset.fmt(t[k]))), short(t.asset.hash)]),
    [1, 2, 3, 4, 5, 6]);
  const ev = L.events(led);
  $("shown").textContent = ev.length === 0 ? "Nothing happened on this account in these dates."
    : ev.length > MAX_SHOWN ? `The first ${MAX_SHOWN} of ${L.thousands(ev.length)} are shown; the files have all of them.` : "";
  table($("events"), ["Time (UTC)", "Event", "Amount", "Token", "Fee paid (GAS)", "From", "To", "Transaction", "Notes"],
    ev.slice(0, MAX_SHOWN).map((e) => {
      const a = e.asset ? led.assets.get(e.asset) : null;
      return [L.when(e.time), e.event, a ? L.signed(a.fmt(e.amount)) : "", a ? token(a.symbol + (e.tokenId ? " #" + e.tokenId : "")) : "",
              e.fee ? L.gas(e.fee) : "", short(e.from), short(e.to), short(e.txid), e.notes];
    }), [2, 4]);
  $("checks").replaceChildren(...led.checks.map((c) => {
    const li = el("li"), word = c.ok === true ? "ok" : c.ok === false ? "FAILED" : "not checked";
    li.append(el("strong", word, c.ok === true ? "ok" : c.ok === false ? "bad" : "warn"), ` ${c.name}: ${c.detail}`);
    return li;
  }));
  $("save-events").disabled = $("save-rows").disabled = led.firstBlock === null;
  $("result").hidden = false;
  $("what").focus(); // so that a screen reader says what is shown, then the verdict
}

function save(kind, text) {
  const { led, from, network } = current;
  const to = current.to + (led.unfinished ? "-so-far-" + L.when(led.lastTime).replace(/:/g, "").replace(" ", "T") : "");
  const url = URL.createObjectURL(new Blob([text], { type: "text/csv;charset=utf-8" }));
  const a = el("a");
  a.href = url;
  a.download = `n3-ledger-${network === "testnet" ? "testnet-" : ""}${led.address}-${from}-${to}-${kind}${L.failed(led) ? "-DOES-NOT-RECONCILE" : L.verified(led) ? "" : "-unverified"}.csv`;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

$("save-events").addEventListener("click", () => save("events", L.eventsCsv(current.led)));
$("save-rows").addEventListener("click", () => save("transactions", L.rowsCsv(current.led)));

$("form").addEventListener("submit", async (e) => {
  e.preventDefault();
  const from = $("from").value, to = $("to").value, network = $("network").value, status = $("status");
  $("result").hidden = true;
  $("run").disabled = true;
  status.className = "";
  try {
    const rpc = new L.Rpc(L.NETWORKS[network]);
    const led = await L.build(rpc, $("address").value, from, to, (m) => { status.textContent = m + " …"; });
    current = { led, from, to, network };
    status.textContent = "";
    show(led);
  } catch (exc) {
    status.className = "bad";
    status.textContent = `Could not build the history: ${exc.message}`;
  } finally { $("run").disabled = false; }
});

// A result belongs to the form it came from: changing the form takes the old one away.
$("form").addEventListener("input", () => { $("result").hidden = true; });

// A link can fill in the form (?address=N…&from=2026-01-01&to=2026-12-31); it never starts a request by itself.
const q = new URLSearchParams(location.search);
for (const k of ["address", "from", "to"]) if (q.get(k)) $(k).value = q.get(k);
if (q.get("network") === "testnet") $("network").value = "testnet";
const year = new Date().getUTCFullYear();
if (!$("from").value) $("from").value = `${year}-01-01`;
if (!$("to").value) $("to").value = new Date().toISOString().slice(0, 10);
})();
