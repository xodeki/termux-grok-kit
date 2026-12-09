// The short bookmarklet loader, end to end against the real `form serve` handler (tests/js/serve_helper.py):
// fetch + new Function, the <script src> fallback when eval is blocked, and the alert when nothing works.
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { spawn } = require('node:child_process');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SHOP = fs.readFileSync(path.join(ROOT, 'tests', 'fixtures', 'shop_form.html'), 'utf8');
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const opened = [];
let helper, cfg;

test.before(async () => {
  helper = spawn(process.env.PYTHON || 'python3', [path.join(__dirname, 'serve_helper.py')], { stdio: ['pipe', 'pipe', 'inherit'] });
  cfg = await new Promise((resolve, reject) => {
    let buf = '';
    helper.stdout.on('data', (d) => { buf += d; if (buf.includes('\n')) { resolve(JSON.parse(buf)); } });
    helper.on('error', reject);
    helper.on('exit', (c) => reject(new Error('helper exited ' + c)));
  });
});
test.after(() => { opened.forEach((w) => w.close()); helper.stdin.end(); });

function loaderFor(token, port) {
  const code = `import sys; sys.path.insert(0, ${JSON.stringify(ROOT)}); from termux_grok import form; ` +
    `print(form.build_loader(${JSON.stringify(token)}, ${port}))`;
  const out = require('node:child_process').execFileSync(process.env.PYTHON || 'python3', ['-c', code], { encoding: 'utf8' }).trim();
  return decodeURIComponent(out.slice('javascript:'.length));
}

// A page on https://shop.example.com whose fetch goes to the real local server, as the browser would.
function page(opts) {
  opts = opts || {};
  const alerts = [];
  const fetches = [];
  const dom = new JSDOM(SHOP, { runScripts: 'dangerously', resources: 'usable', pretendToBeVisual: true, url: 'https://shop.example.com/form' });
  const w = dom.window;
  opened.push(w);
  w.alert = (m) => alerts.push(m);
  w.fetch = (u, o) => {
    fetches.push(u);
    if (opts.blockFetch) { return Promise.reject(new TypeError('Failed to fetch')); }   // CSP connect-src
    return fetch(u, { method: o.method, headers: Object.assign({ Origin: 'https://shop.example.com' }, o.headers), body: o.body });
  };
  if (opts.blockEval) {
    w.Function = function () { throw new w.EvalError('Refused to evaluate a string as JavaScript'); };   // CSP unsafe-eval
  }
  return { w, alerts, fetches };
}
const val = (w, n) => w.document.querySelector(`[name=${n}]`).value;
async function until(fn, ms) { for (let t = 0; t < (ms || 4000); t += 50) { if (fn()) { return true; } await sleep(50); } return false; }

test('loader: fetch + new Function, then the whole flow fills the shop form', async () => {
  const p = page();
  p.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => val(p.w, 'name') === '山田 太郎'), 'name filled');
  await sleep(700);                                                      // postal-code pause
  assert.equal(val(p.w, 'tel'), '09012345678');
  assert.equal(val(p.w, 'pref'), 'p13a');
  assert.equal(val(p.w, 'email2'), 'taro@example.com');
  assert.equal(val(p.w, 'pw'), 'hunter2');                               // untouched
  assert.equal(p.w.document.querySelector('[name=agree]').checked, false);
  assert.equal(p.w.submits, 0);
  assert.deepEqual(p.alerts, []);
  assert.ok(p.fetches[0].endsWith('/tgfill.js'));
  assert.ok(p.fetches.some((u) => u.endsWith('/v1/map')));               // the full code then used the same server
  assert.match(p.w.document.getElementById('termux-grok-overlay').shadowRoot.textContent, /Filled \d+/);
});

test('loader: eval blocked (unsafe-eval CSP) -> falls back to a <script src> with the token', async () => {
  const p = page({ blockEval: true });
  p.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => val(p.w, 'name') === '山田 太郎'), 'filled through the script tag');
  const tag = p.w.document.querySelector('script[src*="tgfill.js"]');
  assert.ok(tag, 'a script tag was added');
  assert.match(tag.src, /^http:\/\/127\.0\.0\.1:\d+\/tgfill\.js\?t=/);
  assert.deepEqual(p.alerts, []);
});

test('loader: fetch blocked (connect-src CSP) -> script tag; the page then runs its own copy / paste fallback', async () => {
  const p = page({ blockFetch: true });
  p.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => p.w.document.getElementById('termux-grok-overlay')), 'overlay shown');
  await sleep(200);
  assert.match(p.w.document.getElementById('termux-grok-overlay').shadowRoot.textContent, /copy \/ paste mode/);
  assert.equal(val(p.w, 'name'), '');
  assert.deepEqual(p.alerts, []);
});

test('loader: wrong token -> alert, no code runs, nothing filled', async () => {
  const p = page();
  p.w.eval(loaderFor('W'.repeat(32), cfg.port));
  assert.ok(await until(() => p.alerts.length > 0), 'alert shown');
  assert.match(p.alerts[0], /screen do/);
  assert.match(p.alerts[0], /form serve/);
  assert.equal(p.w.document.getElementById('termux-grok-overlay'), null);
  assert.equal(val(p.w, 'name'), '');
});

test('loader: server not running -> alert', async () => {
  const p = page();
  p.w.eval(loaderFor(cfg.token, 1));                                    // nothing listens on port 1
  assert.ok(await until(() => p.alerts.length > 0, 6000), 'alert shown');
  assert.match(p.alerts[0], /screen do/);
  assert.equal(val(p.w, 'name'), '');
});

test('loader: eval blocked AND script tag blocked -> clear alert', async () => {
  const p = page({ blockEval: true });
  // a script-src CSP: the tag is created but the load fails (onerror)
  const orig = p.w.document.createElement.bind(p.w.document);
  p.w.document.createElement = (t) => {
    const e = orig(t);
    if (String(t).toLowerCase() === 'script') {
      Object.defineProperty(e, 'src', { set() { setTimeout(() => e.onerror && e.onerror(new p.w.Event('error')), 10); }, get() { return ''; } });
    }
    return e;
  };
  p.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => p.alerts.length > 0), 'alert shown');
  assert.match(p.alerts[0], /Some sites block bookmarklets/);
  assert.equal(val(p.w, 'name'), '');
});
