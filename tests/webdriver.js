// The page over the W3C WebDriver protocol, for browser_check.js: real Safari, and Edge or Chrome with the driver that
// belongs to them. Only Node, no packages. WEBDRIVER is the driver program: safaridriver, msedgedriver or chromedriver.
//
// The form is filled in twice: by the link (?address=...), only to see that it works, then by keyboard and mouse.
// Every file is caught twice as well: as the browser saves it in the Downloads folder, and as the page hands it to the
// browser. Without a saved file the page's one is compared, and the output says so.
"use strict";
const fs = require("fs"), net = require("net"), os = require("os"), path = require("path");
const { spawn } = require("child_process");

const DOWNLOADS = path.join(os.homedir(), "Downloads"), ELEMENT = "element-6066-11e4-a52e-4f735466cecf";
const SAVE_MS = 20000; // how long a download may take
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
const listing = () => (fs.existsSync(DOWNLOADS) ? fs.readdirSync(DOWNLOADS) : []);

const freePort = () => new Promise((done) => {
  const s = net.createServer().listen(0, "127.0.0.1", () => { const { port } = s.address(); s.close(() => done(port)); });
});

async function launch(program) {
  const port = await freePort(), driver = spawn(program, [`--port=${port}`], { stdio: "ignore" });
  let gone = null, session = "";
  driver.on("error", (e) => { gone = e.message; }).on("exit", (code) => { gone ??= `exit code ${code}`; });
  const send = async (method, what, body) => {
    const r = await fetch(`http://localhost:${port}${session}${what}`,
      { method, headers: { "content-type": "application/json" }, body: method === "POST" ? JSON.stringify(body || {}) : undefined });
    const { value } = await r.json();
    if (!r.ok) throw new Error(`${path.basename(program)} ${what}: ${value.error}: ${value.message}`);
    return value;
  };
  const stop = async () => { if (session) await send("DELETE", "").catch(() => {}); driver.kill(); };
  try {
    for (let n = 0; ; n++) {
      if (gone) throw new Error(`${program}: ${gone}`);
      if (await send("GET", "/status").then(() => true, () => false)) break;
      if (n > 60) throw new Error(`${program} does not answer`);
      await wait(500);
    }
    const s = await send("POST", "/session", { capabilities: { alwaysMatch: {} } });
    session = `/session/${s.sessionId}`;
    const c = s.capabilities;
    const js = (script, ...args) => send("POST", "/execute/sync", { script, args });
    const find = async (css) => (await send("POST", "/element", { using: "css selector", value: css }))[ELEMENT];
    return {
      name: c.browserName, version: () => `${c.browserVersion} (${c.platformName}, by WebDriver)`, close: stop, js,
      open: (url) => send("POST", "/url", { url }),
      click: async (css) => send("POST", `/element/${await find(css)}/click`),
      clear: async (css) => send("POST", `/element/${await find(css)}/clear`),
      type: async (css, text) => send("POST", `/element/${await find(css)}/value`, { text }),
    };
  } catch (e) { await stop(); throw e; }
}

const FORM = `return ["address", "from", "to", "network"].map((id) => document.getElementById(id).value);`;
const SET = `const e = document.getElementById(arguments[0]); e.value = arguments[1]; e.dispatchEvent(new Event("input", { bubbles: true }));`;

// Collects what Playwright would report: errors, requests that the page's policy refused, and the files the page makes.
const WATCH = `
  const seen = window.seen = { errors: [], files: [] }, make = URL.createObjectURL;
  performance.setResourceTimingBufferSize(100000);
  addEventListener("error", (e) => seen.errors.push(e.message));
  addEventListener("unhandledrejection", (e) => seen.errors.push(String(e.reason)));
  addEventListener("securitypolicyviolation", (e) => seen.errors.push("the page's policy refused a request to " + e.blockedURI));
  let blob;
  URL.createObjectURL = (b) => { blob = b; return make.call(URL, b); };
  addEventListener("click", (e) => {
    if (!e.target.download) return;
    const file = { name: e.target.download, base64: null }, reader = new FileReader();
    reader.onload = () => { file.base64 = reader.result.split(",")[1]; };
    reader.readAsDataURL(blob);
    seen.files.push(file);
  }, true);`;
const RESULT = `
  const $ = (id) => document.getElementById(id);
  return { hidden: $("result").hidden, status: $("status").textContent, verdict: $("verdict").className, text: $("verdict").textContent,
           checks: [...document.querySelectorAll("#checks li")].map((x) => x.textContent), errors: seen.errors,
           asked: performance.getEntriesByType("resource").map((r) => r.name) };`;

async function until(test, ms) {
  for (const end = Date.now() + ms; ;) {
    const got = await test();
    if (got || Date.now() > end) return got;
    await wait(250);
  }
}

async function fill(browser, origin, [address, from, to, network], errors) {
  const want = JSON.stringify([address, from, to, network]);
  await browser.open(`${origin}/?${new URLSearchParams({ address, from, to, network })}`);
  const linked = JSON.stringify(await browser.js(FORM));
  if (linked !== want) errors.push(`the link filled in ${linked} instead of ${want}`);
  await browser.open(`${origin}/`);
  await browser.js(WATCH);
  // Dates as in the USA, like the hosted runners. In Safari typed digits stay in the month until Tab goes to the day.
  const tab = browser.name === "Safari" ? "\uE004" : "";
  for (const [n, id, value, keys] of [[0, "address", address, address],
    ...[[1, "from", from], [2, "to", to]].map(([n, id, day]) => [n, id, day, [day.slice(5, 7), day.slice(8), day.slice(0, 4)].join(tab)])]) {
    for (let left = 3; ; left--) { // through safaridriver a typed character is missing now and then
      await browser.clear(`#${id}`);
      await browser.type(`#${id}`, keys);
      const typed = (await browser.js(FORM))[n];
      if (typed === value) break;
      console.log(`    typing ${value} gave "${typed}"; ${left > 1 ? "typed again" : "set by script"}`);
      if (left > 1) continue;
      await browser.js(SET, id, value);
      break;
    }
  }
  await browser.click(`#network option[value=${network}]`);
  const form = JSON.stringify(await browser.js(FORM));
  if (form !== want) throw new Error(`the form has ${form} instead of ${want}`);
}

async function save(browser, n, button, file) { // -> the file's name
  const before = new Set(listing());
  await browser.click(button);
  const made = await until(() => browser.js(`return seen.files[${n}]?.base64 ? seen.files[${n}] : null`), SAVE_MS);
  if (!made) throw new Error(`${button} made no file`);
  const bytes = Buffer.from(made.base64, "base64");
  // the browser writes under another name first, so wait for a name that stays and a size that is right
  const fresh = () => listing().filter((f) => !before.has(f));
  const saved = await until(() => fresh().find((f) => f === made.name && fs.statSync(path.join(DOWNLOADS, f)).size >= bytes.length), SAVE_MS);
  if (!saved) {
    console.log(`    ${button}: no ${made.name} in ${DOWNLOADS} (new there: ${fresh().join(", ") || "nothing"}); compared as read from the page`);
    fs.writeFileSync(file, bytes);
    return made.name;
  }
  fs.copyFileSync(path.join(DOWNLOADS, saved), file);
  fs.rmSync(path.join(DOWNLOADS, saved));
  if (!fs.readFileSync(file).equals(bytes)) throw new Error(`${saved} was not saved as the page made it`);
  console.log(`    ${button}: saved by the browser as ${saved}`);
  return saved;
}

async function runPage(browser, origin, c, dir) {
  const errors = [];
  await fill(browser, origin, c, errors);
  await browser.click("#run");
  if (!await until(() => browser.js(`return !document.getElementById("run").disabled`), 600000)) throw new Error("no result after 10 minutes");
  const r = await browser.js(RESULT);
  const out = { origins: new Set(r.asked.filter((u) => !/^(data|blob):/.test(u)).map((u) => new URL(u).origin)), errors: [...errors, ...r.errors],
                verdict: r.verdict, text: r.text, checks: r.checks };
  if (r.hidden) return { ...out, error: r.status };
  for (const [n, kind, button] of [[0, "events", "#save-events"], [1, "transactions", "#save-rows"]]) {
    if (await browser.js(`return document.querySelector("${button}").disabled`)) return { ...out, error: r.text };
    const file = path.join(dir, `page-${kind}.csv`);
    out[kind] = { name: await save(browser, n, button, file), path: file };
  }
  return out;
}

module.exports = { launch, runPage };
