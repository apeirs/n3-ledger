// Runs the whole page (web/app.js on web/ledger.js) without a browser, on a stand-in for the few DOM calls it makes.
//   node page_run.js TAPE.json ADDRESS FROM TO [OPTIONS as JSON] -> what the page shows and saves, as JSON on stdout
// The nodes are a recorded tape. Options: {"fail": "http" | "html" | "offline" | "odd", "from": METHOD} makes every node
// fail from the first request for METHOD on; {"dead": HOST} makes one node fail always; {"change": ADDRESS} types another
// address while the run is going; {"press": ID} presses that button after the run; {"insecure": true} leaves out what a
// browser leaves out on a page from plain http.
"use strict";
const fs = require("fs"), path = require("path"), WEB = path.join(__dirname, "..", "web");
const [tapePath, address, from, to, options] = process.argv.slice(2);
const tape = JSON.parse(fs.readFileSync(tapePath, "utf8")), opt = JSON.parse(options || "{}");

class El {
  constructor() { this.kids = []; this.on = {}; this.value = ""; this.hidden = this.off = false; this.className = ""; this.said = []; }
  get disabled() { return this.off; }
  set disabled(v) { this.off = v; if (v && document.activeElement === this) document.activeElement = document.body; } // as browsers do
  get textContent() { return this.kids.map((k) => (k instanceof El ? k.textContent : k)).join(""); }
  set textContent(s) { this.kids = [String(s)]; this.said.push(String(s)); }
  append(...k) { this.kids.push(...k); }
  replaceChildren(...k) { this.kids = k; }
  addEventListener(type, f) { this.on[type] = f; }
  fire(type) { return this.on[type]({ preventDefault() {} }); }
  click() { files.push({ name: this.download, blob: saved }); }
  focus() { document.activeElement = this; }
  remove() {}
}
let saved = null; // what the page last made a download link for
URL.createObjectURL = (blob) => { saved = blob; return "blob:"; };
const files = [], ids = {};
for (const [, id] of fs.readFileSync(path.join(WEB, "index.html"), "utf8").matchAll(/id="([\w-]+)"/g)) ids[id] = new El();
ids.network.value = "mainnet";
ids.result.hidden = true;
globalThis.document = { getElementById: (id) => ids[id], createElement: () => new El(), body: new El() };
globalThis.location = { search: "" };
if (tape['["now",[]]']) Date.now = () => tape['["now",[]]'];
globalThis.setTimeout = (f) => setImmediate(f); // no waiting between tries

const FAIL = {
  http: () => new Response("slow down", { status: 429 }), html: () => new Response("<html>"),
  odd: () => new Response('{"message":"limit"}'), offline: () => { throw new TypeError("Failed to fetch"); },
};
let failing = false;
globalThis.fetch = async (url, { body }) => {
  const req = JSON.parse(body), list = Array.isArray(req) ? req : [req];
  if (opt.fail && list.some((r) => r.method === (opt.from || r.method))) failing = true;
  if (failing) return FAIL[opt.fail]();
  if (opt.dead && url.includes(opt.dead)) throw new TypeError("Failed to fetch");
  if (opt.change && list.some((r) => r.method === "getnep17transfers") && ids.address.value !== opt.change) {
    ids.address.value = opt.change;
    ids.form.fire("input");
  }
  const out = list.map(({ id, method, params }) => {
    const key = JSON.stringify([method, params]), v = tape[key];
    if (!(key in tape)) throw new Error(`not in fixture: ${key.slice(0, 160)}`);
    return v && typeof v === "object" && "__error__" in v ? { id, error: { message: v.__error__, code: v.code } } : { id, result: v };
  });
  return new Response(JSON.stringify(Array.isArray(req) ? out : out[0]));
};

if (opt.insecure) Object.defineProperty(globalThis, "crypto", { value: {} });
require(path.join(WEB, "ledger.js"));
require(path.join(WEB, "app.js"));
Object.assign(ids.address, { value: address });
Object.assign(ids.from, { value: from });
Object.assign(ids.to, { value: to });
ids.run.focus(); // pressed with the keyboard
ids.form.fire("submit").then(async () => {
  if (!ids.result.hidden) for (const b of [ids["save-events"], ids["save-rows"]]) if (!b.disabled) b.fire("click");
  const out = { status: ids.status.textContent, shown: !ids.result.hidden, verdict: ids.verdict.textContent,
                               color: ids.verdict.className, events: ids.shown.textContent, files: files.map((f) => f.name),
                               texts: await Promise.all(files.map((f) => f.blob.text())), checks: ids.checks.kids.map((k) => k.textContent), canRun: !ids.run.disabled,
                               said: ids.status.said, focus: Object.keys(ids).find((k) => ids[k] === document.activeElement) };
  if (opt.press) {
    ids[opt.press].fire("click");
    out.after = { from: ids.from.value, to: ids.to.value, shown: !ids.result.hidden };
  }
  console.log(JSON.stringify(out));
});
