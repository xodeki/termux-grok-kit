// The bookmarklet loader, end to end against the real `form serve` handler (tests/js/serve_helper.py):
// fetch + new Function; the <script src> fallback; a panel that names the failed step; the bridge tab
// (http://127.0.0.1:PORT/bridge, real page from the server) and the signed "Paste code" route.
// v0.2.4: strict-CSP pages (no eval, no request to 127.0.0.1, inline scripts allowed): inline <script> fallback,
// the bridge tab as the way in, and a text box instead of prompt() for long pastes.
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { spawn, execFileSync } = require('node:child_process');
const { webcrypto } = require('node:crypto');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const SHOP = fs.readFileSync(path.join(ROOT, 'tests', 'fixtures', 'shop_form.html'), 'utf8');
const PAGE_ORIGIN = 'https://shop.example.com';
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
test.after(() => { opened.forEach((w) => { try { w.close(); } catch (e) { /* closed */ } }); helper.stdin.end(); });

function py(expr) {
  const code = `import sys; sys.path.insert(0, ${JSON.stringify(ROOT)}); from termux_grok import form; sys.stdout.write(${expr})`;
  return execFileSync(process.env.PYTHON || 'python3', ['-c', code], { encoding: 'utf8' });
}
function loaderFor(token, port) {
  const out = py(`form.build_loader(${JSON.stringify(token)}, ${port})`);
  assert.ok(out.length < 4700, 'loader length ' + out.length);
  return decodeURIComponent(out.slice('javascript:'.length));
}
const signed = (token) => py(`form.signed_code(${JSON.stringify(token)})`);

// Deliver postMessage between two jsdom windows like a browser: origin + source set, targetOrigin enforced.
function deliverTo(recipient, recipientOrigin, sender, senderOrigin, dropped) {
  return (data, target) => {
    if (target !== '*' && target !== recipientOrigin) { dropped.push(target); return; }
    setTimeout(() => {
      const ev = new recipient.Event('message');
      Object.defineProperty(ev, 'data', { value: data });
      Object.defineProperty(ev, 'origin', { value: senderOrigin });
      Object.defineProperty(ev, 'source', { value: sender });
      recipient.dispatchEvent(ev);
    }, 0);
  };
}

// A page on https://shop.example.com. blockFetch / blockScript: like Brave Shields' 127.0.0.1 rule;
// blockEval: like a CSP without 'unsafe-eval'.
function page(opts) {
  opts = opts || {};
  const alerts = [], fetches = [], dropped = [], state = {};
  const dom = new JSDOM(SHOP, { runScripts: 'dangerously', resources: 'usable', pretendToBeVisual: true, url: PAGE_ORIGIN + '/form' });
  const w = dom.window;
  opened.push(w);
  w.alert = (m) => alerts.push(m);
  Object.defineProperty(w, 'crypto', { value: webcrypto, configurable: true });
  w.TextEncoder = TextEncoder;
  w.fetch = (u, o) => {
    fetches.push(u);
    if (opts.blockFetch) { return Promise.reject(new TypeError('Failed to fetch')); }
    return fetch(u, { method: o.method, headers: Object.assign({ Origin: PAGE_ORIGIN }, o.headers), body: o.body });
  };
  if (opts.blockEval) {
    w.Function = function () { throw new w.EvalError('Refused to evaluate a string as JavaScript'); };
  }
  if (opts.tt) {   // require-trusted-types-for 'script' (+ a nonce'd page script, like strict-dynamic pages have)
    const sc = w.document.createElement('script');
    sc.setAttribute('nonce', 'abc123');
    w.document.body.appendChild(sc);
    class TS { constructor(v) { this.v = v; } toString() { return this.v; } }
    class TSU { constructor(v) { this.v = v; } toString() { return this.v; } }
    state.TS = TS; state.TSU = TSU;
    w.trustedTypes = { createPolicy(name, rules) {
      if (opts.ttNoPolicy) { throw new w.TypeError('Policy "' + name + '" disallowed.'); }
      return { createScript: (x) => new TS(rules.createScript(x)), createScriptURL: (x) => new TSU(rules.createScriptURL(x)) };
    } };
    w.Function = function () { throw new w.TypeError("This document requires 'TrustedScript' assignment."); };
  }
  if (opts.blockScript || opts.blockInline || opts.tt) {
    const orig = w.document.createElement.bind(w.document);
    const realText = Object.getOwnPropertyDescriptor(w.Node.prototype, 'textContent').set;
    w.document.createElement = (t) => {
      const e = orig(t);
      if (String(t).toLowerCase() === 'script') {
        if (opts.blockScript || opts.tt) {
          Object.defineProperty(e, 'src', { set(v) {
            if (opts.tt && !(v instanceof state.TSU)) { throw new w.TypeError("This document requires 'TrustedScriptURL' assignment."); }
            state.scriptSrc = String(v);
            if (opts.blockScript) { setTimeout(() => e.onerror && e.onerror(new w.Event('error')), 5); }
            else { e.setAttribute('src', String(v)); }
          }, get() { return state.scriptSrc || ''; } });
        }
        if (opts.blockInline || opts.tt) {
          Object.defineProperty(e, 'textContent', { set(v) {
            if (opts.tt && !(v instanceof state.TS)) { throw new w.TypeError("This document requires 'TrustedScript' assignment."); }
            if (opts.blockInline) { state.inlineRefused = (state.inlineRefused || 0) + 1; return; }   // CSP without 'unsafe-inline' / nonce
            state.inlineNonce = e.nonce || e.getAttribute('nonce');
            realText.call(e, String(v));
          }, get() { return ''; } });
        }
      }
      return e;
    };
  }
  // window.open -> the real bridge page from form serve, as a second window with opener = this page
  w.open = (url) => {
    state.opened = url;
    if (opts.noPopup) { return null; }
    const u = new URL(url);
    const html = state.bridgeHtml;
    const bdom = new JSDOM(html, { url, runScripts: 'dangerously', beforeParse(bw) {
      Object.defineProperty(bw, 'opener', { value: opts.coop ? null : w, configurable: true });
      bw.fetch = (p, o) => fetch(new URL(p, u.origin), Object.assign({}, o));
      bw.close = () => { state.bridgeClosed = true; };
      w.postMessage = deliverTo(w, PAGE_ORIGIN, bw, u.origin, dropped);
    } });
    const bw = bdom.window;
    opened.push(bw);
    bw.postMessage = deliverTo(bw, u.origin, w, PAGE_ORIGIN, dropped);
    state.bridge = bw;
    return bw;
  };
  return { w, alerts, fetches, dropped, state };
}
const val = (w, n) => w.document.querySelector(`[name=${n}]`).value;
async function until(fn, ms) { for (let t = 0; t < (ms || 4000); t += 25) { if (fn()) { return true; } await sleep(25); } return false; }
const panel = (w) => w.document.getElementById('tg-l');
const btn = (w, t) => [...panel(w).querySelectorAll('button')].find((b) => b.textContent === t);
const overlayText = (w) => { const h = w.document.getElementById('termux-grok-overlay'); return h ? h.shadowRoot.textContent : ''; };

test('fetch + new Function: the whole flow fills the shop form, no panel', async () => {
  const p = page();
  p.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => val(p.w, 'name') === '山田 太郎'), 'name filled');
  await sleep(700);
  assert.equal(val(p.w, 'tel'), '09012345678');
  assert.equal(val(p.w, 'pref'), 'p13a');
  assert.equal(val(p.w, 'pw'), 'hunter2');
  assert.equal(p.w.document.querySelector('[name=agree]').checked, false);
  assert.equal(p.w.submits, 0);
  assert.equal(panel(p.w), null);
  assert.ok(p.fetches[0].endsWith('/tgfill.js'));
  assert.match(overlayText(p.w), /Filled \d+/);
});

test('eval blocked (CSP without unsafe-eval) -> inline <script> runs the fetched code and fills the form', async () => {
  const p = page({ blockEval: true });
  p.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => val(p.w, 'name') === '山田 太郎'), 'filled through an inline script');
  assert.equal(p.w.document.querySelector('script[src*="tgfill.js"]'), null);   // no second request, no token in a URL
  assert.equal(p.w.__tgB, undefined);
  assert.equal(p.w.__tgR, undefined);
  assert.equal(panel(p.w), null);
});

test('eval and inline scripts blocked -> <script src> with the token fills the form', async () => {
  const p = page({ blockEval: true, blockInline: true });
  p.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => p.w.document.querySelector('script[src*="tgfill.js"]')), 'inline refused, then script tag');
  assert.ok(p.state.inlineRefused >= 1);
  assert.match(p.w.document.querySelector('script[src*="tgfill.js"]').src, /^http:\/\/127\.0\.0\.1:\d+\/tgfill\.js\?t=/);
  assert.ok(await until(() => val(p.w, 'name') === '山田 太郎'), 'filled through the script tag');
});

test('wrong token -> panel says HTTP 401 and what to do; no script tag', async () => {
  const p = page();
  p.w.eval(loaderFor('W'.repeat(32), cfg.port));
  assert.ok(await until(() => panel(p.w)), 'panel');
  const t = panel(p.w).textContent;
  assert.match(t, /fetch: HTTP 401 \(token mismatch: remake the bookmark\)/);
  assert.equal(p.w.document.querySelector('script[src*="tgfill.js"]'), null);
  assert.deepEqual(p.alerts, []);
});

test('Shields-like block (fetch and script fail) -> panel names both steps, overlay tip, two fallbacks', async () => {
  const p = page({ blockFetch: true, blockScript: true });
  p.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => panel(p.w)), 'panel');
  const t = panel(p.w).textContent;
  assert.match(t, /fetch: TypeError: Failed to fetch/);
  assert.match(t, /script tag: load error/);
  assert.match(t, /fallback: run termux-grok form clip/);
  assert.match(t, /overlay \/ bubble apps \(chat bubbles, screen filters\)/);
  assert.ok(btn(p.w, 'Bridge tab') && btn(p.w, 'Paste code') && btn(p.w, 'Close'));
  btn(p.w, 'Close').click();
  assert.equal(panel(p.w), null);
});

test('server not running -> fetch error + script error in the panel', async () => {
  const p = page();
  p.w.eval(loaderFor(cfg.token, 1));
  assert.ok(await until(() => panel(p.w), 6000), 'panel');
  assert.match(panel(p.w).textContent, /fetch: TypeError/);
  assert.match(panel(p.w).textContent, /script tag: load error/);
});

test('CSP violation events are shown', async () => {
  const p = page({ blockFetch: true, blockScript: true });
  p.w.eval(loaderFor(cfg.token, cfg.port));
  const ev = new p.w.Event('securitypolicyviolation');
  Object.defineProperty(ev, 'violatedDirective', { value: 'connect-src' });
  p.w.document.dispatchEvent(ev);
  assert.ok(await until(() => panel(p.w)), 'panel');
  assert.match(panel(p.w).textContent, /CSP blocked connect-src/);
});

test('eval, inline and script all blocked -> only "use screen do", no fallbacks that need to run code', async () => {
  const p = page({ blockEval: true, blockScript: true, blockInline: true });
  p.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => panel(p.w)), 'panel');
  const t = panel(p.w).textContent;
  assert.match(t, /eval: EvalError/);
  assert.match(t, /inline script: blocked/);
  assert.match(t, /inline scripts \(CSP \/ Trusted Types\) are blocked here: use screen do/);
  assert.equal(btn(p.w, 'Bridge tab'), undefined);
  assert.equal(btn(p.w, 'Paste code'), undefined);
});

// A strict-CSP shop page: default-src 'self' 'unsafe-inline' <hosts> (no 'unsafe-eval', no 127.0.0.1):
// fetch -> connect-src, <script src> -> script-src-elem, new Function -> unsafe-eval; inline scripts are allowed.
function strictCsp(p) {
  for (const dir of ['connect-src', 'script-src-elem']) {
    const ev = new p.w.Event('securitypolicyviolation');
    Object.defineProperty(ev, 'violatedDirective', { value: dir });
    p.w.document.dispatchEvent(ev);
  }
}

test('strict CSP: the panel says Bridge tab first; the bridge tab fills the form with the inline code', async () => {
  const p = page({ blockFetch: true, blockScript: true, blockEval: true });
  p.state.bridgeHtml = await (await fetch(`http://127.0.0.1:${cfg.port}/bridge`)).text();
  withClipboard(p, '', true);                                           // readText not allowed (NotAllowedError)
  p.w.navigator.clipboard.readText = async () => { const e = new Error('no'); e.name = 'NotAllowedError'; throw e; };
  p.w.eval(loaderFor(cfg.token, cfg.port));
  strictCsp(p);
  assert.ok(await until(() => panel(p.w)), 'panel');
  const t = panel(p.w).textContent;
  assert.match(t, /fetch: TypeError: Failed to fetch/);
  assert.match(t, /clipboard: cannot read \(NotAllowedError\)/);
  assert.match(t, /CSP blocked connect-src/);
  assert.match(t, /CSP blocked script-src-elem/);
  assert.match(t, /script tag: load error/);
  assert.match(t, /This site's CSP blocks localhost: tap Bridge tab/);
  assert.doesNotMatch(t, /fallback: run termux-grok form clip/);
  const names = [...panel(p.w).querySelectorAll('button')].map((b) => b.textContent);
  assert.deepEqual(names, ['Bridge tab', 'Paste code', 'Close']);
  btn(p.w, 'Bridge tab').click();
  assert.ok(await until(() => val(p.w, 'name') === '山田 太郎', 6000), 'filled through the bridge, code run as an inline script');
  await sleep(700);
  assert.equal(val(p.w, 'tel'), '09012345678');
  assert.equal(val(p.w, 'pw'), 'hunter2');
  assert.equal(p.w.document.querySelector('[name=agree]').checked, false);
  assert.equal(p.w.submits, 0);
  assert.equal(panel(p.w), null);
  assert.deepEqual(p.dropped, []);
  assert.deepEqual(p.fetches, [`http://127.0.0.1:${cfg.port}/tgfill.js`]);   // the page itself never talked to localhost again
});

test('strict CSP without unsafe-inline: the bridge tab cannot run the code and the panel says so', async () => {
  const p = page({ blockFetch: true, blockScript: true, blockEval: true, blockInline: true });
  p.state.bridgeHtml = await (await fetch(`http://127.0.0.1:${cfg.port}/bridge`)).text();
  p.w.eval(loaderFor(cfg.token, cfg.port));
  strictCsp(p);
  assert.ok(await until(() => panel(p.w)), 'panel');
  btn(p.w, 'Bridge tab').click();                                       // the code arrives, but nothing can run it
  assert.ok(await until(() => /inline script: blocked/.test(panel(p.w).textContent)), 'said in the panel');
  assert.match(panel(p.w).textContent, /inline scripts \(CSP \/ Trusted Types\) are blocked here: use screen do/);
  assert.ok(!btn(p.w, 'Bridge tab') && !btn(p.w, 'Paste code'));
  assert.equal(val(p.w, 'name'), '');
});

test('bridge tab: the page cannot reach 127.0.0.1 at all, the form is still filled', async () => {
  const p = page({ blockFetch: true, blockScript: true });
  p.state.bridgeHtml = await (await fetch(`http://127.0.0.1:${cfg.port}/bridge`)).text();
  p.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => panel(p.w)), 'panel');
  btn(p.w, 'Bridge tab').click();
  assert.equal(p.state.opened, `http://127.0.0.1:${cfg.port}/bridge#${cfg.token}`);
  assert.ok(await until(() => val(p.w, 'name') === '山田 太郎', 6000), 'filled through the bridge');
  await sleep(700);
  assert.equal(val(p.w, 'tel'), '09012345678');
  assert.equal(p.w.submits, 0);
  assert.equal(panel(p.w), null);
  assert.ok(await until(() => p.state.bridgeClosed, 3000), 'bridge closes after the report');
  assert.equal(p.state.bridge.location.hash, '');                        // token removed from the address bar
  assert.deepEqual(p.dropped, []);                                       // every message had the right targetOrigin
  // the page never fetched anything after the blocked loader request
  assert.deepEqual(p.fetches, [`http://127.0.0.1:${cfg.port}/tgfill.js`]);
});

test('bridge tab: ignores messages from other windows', async () => {
  const html = await (await fetch(`http://127.0.0.1:${cfg.port}/bridge`)).text();
  const fake = new JSDOM('', { url: PAGE_ORIGIN + '/' }).window;
  opened.push(fake);
  const got = [];
  const op = { postMessage: (d) => got.push(d) };
  const bdom = new JSDOM(html, { url: `http://127.0.0.1:${cfg.port}/bridge#${cfg.token}`, runScripts: 'dangerously', beforeParse(bw) {
    Object.defineProperty(bw, 'opener', { value: op, configurable: true });
    bw.fetch = (p, o) => fetch(new URL(p, `http://127.0.0.1:${cfg.port}`), o);
  } });
  opened.push(bdom.window);
  assert.ok(await until(() => got.some((d) => d.tg === 'code')), 'code sent to the opener');
  assert.ok(!got.find((d) => d.tg === 'code').code.includes(cfg.token), 'the code has no token');
  const ev = new bdom.window.Event('message');
  Object.defineProperty(ev, 'data', { value: { tg: 'req', id: 'x', path: '/v1/map', body: { schema: { fields: [] } } } });
  Object.defineProperty(ev, 'origin', { value: PAGE_ORIGIN });
  Object.defineProperty(ev, 'source', { value: fake });                 // not the opener
  bdom.window.dispatchEvent(ev);
  await sleep(300);
  assert.equal(got.filter((d) => d.tg === 'res').length, 0);
});

test('bridge tab without an opener (COOP) explains what to do', async () => {
  const p = page({ blockFetch: true, blockScript: true, coop: true });
  p.state.bridgeHtml = await (await fetch(`http://127.0.0.1:${cfg.port}/bridge`)).text();
  p.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => panel(p.w)), 'panel');
  btn(p.w, 'Bridge tab').click();
  assert.match(p.state.bridge.document.getElementById('s').textContent, /Paste code/);
  assert.equal(val(p.w, 'name'), '');
});

test('popup blocked -> said in the panel', async () => {
  const p = page({ blockFetch: true, blockScript: true, noPopup: true });
  p.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => panel(p.w)), 'panel');
  btn(p.w, 'Bridge tab').click();
  assert.ok(await until(() => /bridge: popup blocked/.test(panel(p.w).textContent)));
});

function withClipboard(p, text, noRead) {
  Object.defineProperty(p.w.navigator, 'clipboard', { configurable: true, value: {
    writeText: async (t) => { p.state.clip = t; }, readText: noRead ? undefined : async () => p.state.clip } });
  p.state.clip = text;
}

function clipAnswer(token, formJson) {
  return execFileSync(process.env.PYTHON || 'python3', [path.join(__dirname, 'clip_helper.py'), token], { input: formJson, encoding: 'utf8' });
}

test('Brave flow: no localhost at all; tap -> form data copied; Termux answers; tap again -> filled', async () => {
  const p = page({ blockFetch: true, blockScript: true });
  withClipboard(p, signed(cfg.token));                                  // `form clip` put the code there
  const loader = loaderFor(cfg.token, cfg.port);
  p.w.eval(loader);                                                     // tap 1
  assert.ok(await until(() => /form data copied/.test(overlayText(p.w))), 'code ran from the clipboard by itself');
  assert.equal(panel(p.w), null);                                       // no error panel, no extra tap
  const formData = JSON.parse(p.state.clip);
  assert.ok(formData.fields.length > 5);
  assert.ok(!p.state.clip.includes('hunter2'));
  assert.match(overlayText(p.w), /tap tgfill again/);
  p.state.clip = clipAnswer(cfg.token, p.state.clip);                  // Termux: form clip maps it
  assert.ok(p.state.clip.startsWith('/*tgcode:'));
  p.w.eval(loader);                                                     // tap 2
  assert.ok(await until(() => val(p.w, 'name') === '山田 太郎'), 'filled on the second tap');
  await sleep(700);
  assert.equal(val(p.w, 'tel'), '09012345678');
  assert.equal(val(p.w, 'pref'), 'p13a');
  assert.equal(val(p.w, 'pw'), 'hunter2');
  assert.equal(p.w.document.querySelector('[name=agree]').checked, false);
  assert.equal(p.w.submits, 0);
  assert.match(overlayText(p.w), /Filled \d+/);
  assert.equal(p.fetches.filter((u) => u.includes('/v1/')).length, 0);   // never talked to 127.0.0.1
});

test('Brave flow: an answer made for another page is not used there', async () => {
  const a = page({ blockFetch: true, blockScript: true });
  withClipboard(a, signed(cfg.token));
  a.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => /form data copied/.test(overlayText(a.w))));
  const answerForA = clipAnswer(cfg.token, a.state.clip);
  const b = page({ blockFetch: true, blockScript: true });              // another tab / a reloaded page
  withClipboard(b, answerForA);
  b.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => /form data copied/.test(overlayText(b.w))), 'starts over with its own form data');
  assert.equal(val(b.w, 'name'), '');
  const madeFor = /"schema_id": "([^"]+)"/.exec(answerForA)[1];
  assert.notEqual(JSON.parse(b.state.clip).id, madeFor);
});

test('Brave flow: a changed answer (signature over code AND mapping) is refused', async () => {
  const p = page({ blockFetch: true, blockScript: true });
  withClipboard(p, signed(cfg.token));
  p.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => /form data copied/.test(overlayText(p.w))));
  const ans = clipAnswer(cfg.token, p.state.clip);
  p.state.clip = ans.replace('\\u5c71\\u7530', '\\u7530\\u5c71');      // swap 山田 -> 田山 inside the signed part
  assert.notEqual(p.state.clip, ans);
  p.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => panel(p.w) && /bad signature, not run/.test(panel(p.w).textContent)));
  assert.equal(val(p.w, 'name'), '');
});

test('Paste code button: signed code from the panel, clipboard copy refused -> Copy form data / Paste & fill', async () => {
  const p = page({ blockFetch: true, blockScript: true });
  withClipboard(p, 'something else');
  p.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => panel(p.w)), 'panel');
  assert.match(panel(p.w).textContent, /clipboard: no signed code \(in Termux: termux-grok form clip\)/);
  p.state.clip = signed(cfg.token);
  p.w.navigator.clipboard.writeText = async () => { throw new Error('denied'); };
  btn(p.w, 'Paste code').click();
  assert.ok(await until(() => /copy \/ paste mode/.test(overlayText(p.w))), 'copy / paste panel of the real code');
  assert.equal(panel(p.w), null);
  const root = p.w.document.getElementById('termux-grok-overlay').shadowRoot;
  const b = (t) => [...root.querySelectorAll('button')].find((x) => x.textContent === t);
  const box = root.querySelectorAll('textarea');
  const schema = JSON.parse(box[0].value);
  const ref = schema.fields.find((x) => x.label === 'お名前').ref;
  box[1].value = JSON.stringify({ tg: 1, mapping: { fills: [{ ref, action: 'set', value: '山田 太郎' }] } });
  b('Paste & fill').click();
  assert.ok(await until(() => val(p.w, 'name') === '山田 太郎'));
  assert.equal(p.fetches.length, 1);
});

test('Paste code: a changed byte, another token or other text is never run', async () => {
  const good = signed(cfg.token);
  const cases = [
    [good.replace('TG.run(c)', 'window.PWNED=1;TG.run(c)'), /bad signature, not run/],
    [signed('Q'.repeat(32)), /bad signature, not run/],
    ['window.PWNED=1', /no signed code/],
    ['', /no signed code/],
    ['/*tgcode:' + '0'.repeat(64) + '*/\nwindow.PWNED=1', /bad signature, not run/],
  ];
  for (const [clip, re] of cases) {
    const p = page({ blockFetch: true, blockScript: true });
    withClipboard(p, clip);
    p.w.eval(loaderFor(cfg.token, cfg.port));
    assert.ok(await until(() => panel(p.w)), 'panel');
    btn(p.w, 'Paste code').click();
    assert.ok(await until(() => re.test(panel(p.w).textContent)), String(re));
    assert.equal(p.w.PWNED, undefined);
    assert.equal(p.w.document.getElementById('termux-grok-overlay'), null);
  }
});

test('Paste code: without clipboard read access a text box takes the paste (prompt() would cut long text)', async () => {
  const p = page({ blockFetch: true, blockScript: true });
  withClipboard(p, '', true);
  const code = signed(cfg.token);
  assert.ok(code.length > 20000, 'the real code is long: ' + code.length);
  let prompts = 0;
  p.w.prompt = () => { prompts++; return code.slice(0, 5000); };         // what a cut-off prompt would return
  p.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => panel(p.w)), 'panel');
  btn(p.w, 'Paste code').click();
  assert.ok(await until(() => panel(p.w).querySelector('textarea')), 'a text box, not prompt()');
  const box = panel(p.w).querySelector('textarea');
  assert.equal(prompts, 0);
  box.value = code;
  btn(p.w, 'Run').click();
  assert.ok(await until(() => /form data copied|copy \/ paste mode|Read \d+ field/.test(overlayText(p.w))));
  assert.equal(panel(p.w), null);
});

test('Paste code: a paste that was cut short is refused and the panel says how long it was', async () => {
  const p = page({ blockFetch: true, blockScript: true });
  withClipboard(p, '', true);
  const code = signed(cfg.token);
  p.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => panel(p.w)), 'panel');
  btn(p.w, 'Paste code').click();
  assert.ok(await until(() => panel(p.w).querySelector('textarea')), 'text box');
  panel(p.w).querySelector('textarea').value = code.slice(0, 5000);
  btn(p.w, 'Run').click();
  assert.ok(await until(() => /bad signature, not run \(5000 chars\)/.test(panel(p.w).textContent)));
  assert.equal(p.w.document.getElementById('termux-grok-overlay'), null);
});

test('Paste code via the text box also works when eval is blocked (inline script)', async () => {
  const p = page({ blockFetch: true, blockScript: true, blockEval: true });
  withClipboard(p, '', true);
  p.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => panel(p.w)), 'panel');
  btn(p.w, 'Paste code').click();
  assert.ok(await until(() => panel(p.w).querySelector('textarea')), 'text box');
  panel(p.w).querySelector('textarea').value = signed(cfg.token);
  btn(p.w, 'Run').click();
  assert.ok(await until(() => /form data copied|copy \/ paste mode|Read \d+ field/.test(overlayText(p.w))));
  assert.equal(panel(p.w), null);
});

test('Paste code on a page without WebCrypto (http) is refused', async () => {
  const p = page({ blockFetch: true, blockScript: true });
  withClipboard(p, signed(cfg.token));
  Object.defineProperty(p.w, 'crypto', { value: {}, configurable: true });
  p.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => panel(p.w)), 'panel');
  btn(p.w, 'Paste code').click();
  assert.ok(await until(() => /needs https/.test(panel(p.w).textContent)));
  assert.equal(p.w.document.getElementById('termux-grok-overlay'), null);
});

// ---- Trusted Types (require-trusted-types-for 'script') + nonce, as on strict hosted-form pages ----------------
test('Trusted Types page (eval refused): the code runs as a nonce\'d inline script made with a policy; the form is filled', async () => {
  const p = page({ tt: true });
  p.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => val(p.w, 'name') === '山田 太郎'), 'filled');
  await sleep(700);
  assert.equal(val(p.w, 'tel'), '09012345678');
  assert.equal(p.state.inlineNonce, 'abc123');              // the page's own nonce, so a nonce-based script-src lets it run
  assert.equal(p.w.document.querySelector('[name=agree]').checked, false);
  assert.equal(p.w.submits, 0);
  assert.equal(panel(p.w), null);
  assert.equal(p.w.__tgB, undefined);
  assert.equal(p.w.__tgR, undefined);
});

test('Trusted Types page, a second tap reuses the one policy (no "policy already exists" error)', async () => {
  const p = page({ tt: true });
  let made = 0;
  const mk = p.w.trustedTypes.createPolicy;
  p.w.trustedTypes.createPolicy = (n, r) => { if (++made > 1) { throw new p.w.TypeError('Policy with name "' + n + '" already exists.'); } return mk(n, r); };
  p.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => val(p.w, 'name') === '山田 太郎'));
  p.w.document.querySelector('[name=name]').value = '';
  p.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => val(p.w, 'name') === '山田 太郎'), 'second tap works too');
  assert.equal(made, 1);
});

test('Trusted Types page that refuses inline scripts and script tags: the panel says so (no silent failure)', async () => {
  const p = page({ tt: true, blockInline: true, blockScript: true });
  p.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => panel(p.w)), 'panel');
  const t = panel(p.w).textContent;
  assert.match(t, /eval: TypeError/);
  assert.match(t, /inline script: blocked/);
  assert.match(t, /script tag: load error/);
  assert.match(t, /use screen do/);
  assert.equal(val(p.w, 'name'), '');
});

test('Trusted Types page that refuses our policy: every step is named in the panel (an exception never dies silently)', async () => {
  const p = page({ tt: true, ttNoPolicy: true });
  p.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => panel(p.w)), 'panel');
  const t = panel(p.w).textContent;
  assert.match(t, /trusted types: TypeError/);
  assert.match(t, /eval: TypeError/);
  assert.match(t, /inline script: TypeError/);
  assert.match(t, /script tag: TypeError/);
  assert.equal(val(p.w, 'name'), '');
});

test('an exception inside the loader\'s fetch chain shows up in the panel', async () => {
  const p = page();
  p.w.Response && (p.w.Response = undefined);
  const real = p.w.fetch;
  p.w.fetch = (u, o) => real(u, o).then((r) => ({ ok: true, text: () => { throw new p.w.Error('boom'); } }));
  p.w.eval(loaderFor(cfg.token, cfg.port));
  assert.ok(await until(() => panel(p.w)), 'panel');
  assert.match(panel(p.w).textContent, /loader: Error: boom/);
});
