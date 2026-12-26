// The page in a real browser against the command line: same input, same two CSV files, byte for byte.
//
//   PLAYWRIGHT=/path/to/node_modules/playwright CHROME=/path/to/chrome node tests/browser_check.js
//   ... node tests/browser_check.js ADDRESS FROM TO [mainnet|testnet]     # one case instead of the list below
//   WEBDRIVER=safaridriver node tests/browser_check.js ...                # Safari, Edge or Chrome without Playwright
//
// Live (public nodes) and run by hand: not in the unit tests, not in the CI of every push. .github/workflows/browsers.yml
// runs a few cases in Safari on macOS and in Edge on Windows; webdriver.js drives them. The browser driver comes from the
// environment, so the project keeps having no dependencies: PLAYWRIGHT is Playwright's node module (default: whatever
// `require("playwright")` finds), CHROME a Chrome or Chromium binary (default: Playwright's own), PYTHON the Python
// to run the command line with (default: python3).
//
// For each case it compares the SHA-256 of both files, the markers in the file names, the page's verdict with the exit
// code, and every check. It also fails if the page asked, or tried to ask, any host but this server and
// the network's nodes in rpc.py.
// Exit code 0: all the same. 1: a difference, or a case that could not be run.
"use strict";
const fs = require("fs"), http = require("http"), os = require("os"), path = require("path");
const { createHash } = require("crypto");
const { execFile } = require("child_process");
const other = process.env.WEBDRIVER ? require("./webdriver.js") : null;
const chromium = other ? null : require(process.env.PLAYWRIGHT || "playwright").chromium;

const ROOT = path.join(__dirname, ".."), WEB = path.join(ROOT, "web"), PYTHON = process.env.PYTHON || "python3";
const TODAY = new Date().toISOString().slice(0, 10);
const ME = "NiD9ny9tc3e7BQMtbwexKbGK7caxMQ7v3p";
const CASES = [
  [ME, "2026-01-01", "2026-12-11", "mainnet"],
  ["Ndr9zZP9R2bzHN62skQMEpQufLYuGXBucV", "2024-10-14", "2024-10-21", "mainnet"], // GhostMarket: NFTs, exit code 2
  [ME, "2026-12-01", "2026-12-23", "mainnet"],
  [ME, "2026-12-01", TODAY, "mainnet"], // not over yet
  ["NXnGZLm1VzhioucDhx883jFPTn38biNEjW", "2026-07-01", "2026-12-11", "mainnet"],
  ["NM6WK4xbVWGYCjzEUxLmQeJVVoKpzaqBxb", "2024-10-01", "2024-10-31", "mainnet"],
  ["NWGB37Ms7PCXhajNnuXqaf3sq3DJgvZEd1", "2026-12-08", "2026-12-08", "testnet"],
];
const TRIES = 3; // only for dates that are not over, where a new block between the two runs can add a line
const MARK = { 0: "", 1: "-DOES-NOT-RECONCILE", 2: "-unverified" }, VERDICT = { 0: "ok", 1: "bad", 2: "warn" };
const WORD = new Map([[true, "ok"], [false, "FAILED"], [null, "not checked"]]);
const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css" };
const sha = (file) => createHash("sha256").update(fs.readFileSync(file)).digest("hex");

function python(args) {
  const env = { ...process.env, PYTHONPATH: path.join(ROOT, "src"), PYTHONDONTWRITEBYTECODE: "1" };
  return new Promise((done) => execFile(PYTHON, args, { env, maxBuffer: 1 << 28 }, (err, stdout, stderr) =>
    done({ code: err ? err.code : 0, stdout, stderr })));
}

function serve() {
  const server = http.createServer((req, res) => {
    const name = new URL(req.url, "http://x").pathname.slice(1) || "index.html";
    if (!fs.readdirSync(WEB).includes(name)) { res.writeHead(404).end(); return; }
    res.writeHead(200, { "content-type": TYPES[path.extname(name)] || "application/octet-stream" });
    res.end(fs.readFileSync(path.join(WEB, name)));
  });
  return new Promise((done) => server.listen(0, "127.0.0.1", () => done(server)));
}

async function runPage(browser, origin, [address, from, to, network], dir) {
  const context = await browser.newContext({ acceptDownloads: true }), page = await context.newPage();
  const origins = new Set(), errors = [];
  const saw = (url) => { if (!/^(data|blob):/.test(url)) origins.add(new URL(url).origin); };
  context.on("request", (r) => saw(r.url()));
  page.on("websocket", (w) => saw(w.url()));
  page.on("pageerror", (e) => errors.push(e.message));
  await page.exposeFunction("refusedByPolicy", (uri) => errors.push(`the page's policy refused a request to ${uri}`)); // never sent
  await page.addInitScript(() => addEventListener("securitypolicyviolation", (e) => window.refusedByPolicy(e.blockedURI)));
  try {
    await page.goto(origin);
    await page.fill("#address", address);
    await page.fill("#from", from);
    await page.fill("#to", to);
    await page.selectOption("#network", network);
    await page.click("#run");
    await page.waitForFunction(() => !document.getElementById("run").disabled, null, { timeout: 600000 });
    if (await page.isHidden("#result")) return { error: await page.textContent("#status"), origins, errors };
    const out = { origins, errors, verdict: await page.getAttribute("#verdict", "class"), text: await page.textContent("#verdict"),
                  checks: await page.$$eval("#checks li", (l) => l.map((x) => x.textContent)) };
    for (const [kind, button] of [["events", "#save-events"], ["transactions", "#save-rows"]]) {
      if (await page.isDisabled(button)) return { ...out, error: out.text };
      const [file] = await Promise.all([page.waitForEvent("download"), page.click(button)]);
      out[kind] = { name: file.suggestedFilename(), path: path.join(dir, `page-${kind}.csv`) };
      await file.saveAs(out[kind].path);
    }
    return out;
  } finally { await context.close(); }
}

async function runCli([address, from, to, network], dir) {
  const file = (n) => path.join(dir, `cli-${n}`);
  const r = await python(["-m", "n3ledger", "export", address, "--from", from, "--to", to, "--network", network, "-q",
                          "--events", file("events.csv"), "--csv", file("transactions.csv"), "--json", file("ledger.json")]);
  if (!fs.existsSync(file("ledger.json"))) return { error: `exit code ${r.code}: ${r.stderr.trim()}` };
  return { code: r.code, events: file("events.csv"), transactions: file("transactions.csv"), led: JSON.parse(fs.readFileSync(file("ledger.json"), "utf8")) };
}

function firstDifference(a, b) {
  const [x, y] = [a, b].map((f) => fs.readFileSync(f, "utf8").split("\r\n"));
  const i = x.findIndex((line, n) => line !== y[n]), at = i < 0 ? x.length : i;
  return `line ${at + 1}\n      command line: ${x[at]}\n      page:         ${y[at]}`;
}

function compare([address, from, to, network], page, cli) { // -> [what differs, lines to print]
  const bad = [], info = [], over = cli.led.range_is_over;
  const stamp = over ? "" : /-so-far-(\d{4}-\d\d-\d\dT\d{6}Z)/.exec(page.events.name)?.[1];
  const cliStamp = cli.led.last_block_time.replace(/:/g, "").replace(" ", "T");
  if (!over) info.push(`dates not over: page complete up to ${stamp}, command line up to ${cliStamp}`);
  for (const kind of ["events", "transactions"]) {
    const [c, p] = [sha(cli[kind]), sha(page[kind].path)];
    info.push(`${kind}: command line ${c.slice(0, 16)}, page ${p.slice(0, 16)}, ${fs.readFileSync(cli[kind], "utf8").split("\r\n").length - 2} line(s)`);
    if (c !== p) bad.push(`${kind} file: ${firstDifference(cli[kind], page[kind].path)}`);
    const name = `n3-ledger-${network === "testnet" ? "testnet-" : ""}${address}-${from}-${to}${over ? "" : `-so-far-${stamp}`}-${kind}${MARK[cli.code]}.csv`;
    if (page[kind].name !== name) bad.push(`file name ${page[kind].name}, expected ${name} for exit code ${cli.code}`);
  }
  if (page.verdict !== VERDICT[cli.code]) bad.push(`the page's verdict is "${page.verdict}", the exit code ${cli.code}`);
  // The details name the last block, which moves while the dates are not over: then only name and result can be equal.
  const line = (c) => `${WORD.get(c.ok)} ${c.name}:` + (over ? ` ${c.detail}` : "");
  const want = cli.led.checks.map(line);
  const got = page.checks.map((t, i) => (over || !want[i] || !t.startsWith(want[i] + " ") ? t : want[i]));
  if (JSON.stringify(got) !== JSON.stringify(want)) bad.push(`checks:\n      command line: ${want.join(" | ")}\n      page:         ${got.join(" | ")}`);
  info.push(`exit code ${cli.code}, page "${page.verdict}", ${want.length} checks`);
  return [bad, info];
}

async function runCase(browser, origin, nodes, c, dir) {
  console.log(`${c.join(" ")}`);
  for (let n = 1; ; n++) {
    const here = fs.mkdtempSync(path.join(dir, "run-")), start = Date.now();
    const page = await (other ? other.runPage : runPage)(browser, origin, c, here), secs = ((Date.now() - start) / 1000).toFixed(1);
    const asked = [...page.origins].filter((o) => o !== origin), foreign = asked.filter((o) => !nodes.includes(o));
    console.log(`    page took ${secs} s and asked ${asked.map((o) => new URL(o).hostname).join(", ") || "no node"}`);
    const bad = foreign.map((o) => `the page asked ${o}, which is not a ${c[3]} node`);
    bad.push(...page.errors.map((e) => `error in the page: ${e}`));
    let retry = false;
    const cli = await runCli(c, here);
    if (page.error || cli.error) bad.push(`no files to compare. Page: ${page.error || "ok"}. Command line: ${cli.error || `exit code ${cli.code}`}`);
    else {
      const [diff, info] = compare(c, page, cli);
      for (const i of info) console.log(`    ${i}`);
      retry = diff.length > 0 && bad.length === 0 && !cli.led.range_is_over && n < TRIES;
      bad.push(...diff);
    }
    for (const b of bad) console.log(`    DIFFERENT ${b}`);
    if (!retry) { console.log(bad.length ? "  FAILED" : "  same"); return bad.length === 0; }
    console.log(`    these dates are not over, so a block may have come in between; try ${n + 1} of ${TRIES}`);
  }
}

(async () => {
  const args = process.argv.slice(2);
  if (args.length && (args.length < 3 || args.length > 4)) throw new Error("usage: browser_check.js [ADDRESS FROM TO [mainnet|testnet]]");
  const cases = args.length ? [[args[0], args[1], args[2], args[3] || "mainnet"]] : CASES;
  const nets = await python(["-c", "import json; from n3ledger.rpc import NETWORKS; print(json.dumps(NETWORKS))"]);
  if (nets.code !== 0) throw new Error(nets.stderr);
  const nodes = JSON.parse(nets.stdout), dir = fs.mkdtempSync(path.join(os.tmpdir(), "n3-ledger-browser-"));
  const server = await serve(), origin = `http://127.0.0.1:${server.address().port}`;
  let browser, failed = 0;
  try {
    browser = await (other ? other.launch(process.env.WEBDRIVER) : chromium.launch({ executablePath: process.env.CHROME || undefined }));
    console.log(`${other ? browser.name : "Chrome"} ${browser.version()}, ${new Date().toISOString()}`);
    for (const c of cases) if (!await runCase(browser, origin, nodes[c[3]].map((u) => new URL(u).origin), c, dir)) failed++;
  } finally {
    if (browser) await browser.close();
    server.close();
    fs.rmSync(dir, { recursive: true, force: true });
  }
  console.log(failed ? `${failed} of ${cases.length} case(s) FAILED` : `all ${cases.length} case(s) the same`);
  process.exitCode = failed ? 1 : 0;
})().catch((e) => { console.error(`error: ${e.message}`); process.exitCode = 1; });
