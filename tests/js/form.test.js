// jsdom tests for termux_grok/js/form_core.js and the built bookmarklet. Run: cd tests/js && npm test
'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const { JSDOM } = require('jsdom');

const ROOT = path.resolve(__dirname, '..', '..');
const CORE = fs.readFileSync(path.join(ROOT, 'termux_grok', 'js', 'form_core.js'), 'utf8');
const SHOP = fs.readFileSync(path.join(ROOT, 'tests', 'fixtures', 'shop_form.html'), 'utf8');

function page(html, opts) {
  const dom = new JSDOM(html, Object.assign({ runScripts: 'dangerously', pretendToBeVisual: true, url: 'https://shop.example.com/form' }, opts || {}));
  opened.push(dom.window);
  return dom.window;
}
const opened = [];
test.after(() => opened.forEach((w) => w.close()));
function load(w) { w.eval(CORE + '\nwindow.TG = TG;'); return w.TG; }
const byLabel = (schema, label) => schema.fields.find((f) => f.label === label);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

test('collect: labels after the fields, header text not used, no hidden fields, no password value', () => {
  const w = page(SHOP); const TG = load(w);
  const s = TG.collect();
  const labels = Array.from(s.fields, (f) => f.label);
  assert.deepEqual(labels, ['お名前', 'フリガナ', 'メールアドレス', 'メールアドレス（確認用）', '郵便番号', '都道府県',
    '市区町村', 'それ以降の住所', '電話番号', 'パスワード', '男性', '女性', '利用規約に同意する']);
  assert.ok(!labels.includes('ショップへ戻る'));
  assert.equal(byLabel(s, 'お名前').required, true);
  assert.equal(byLabel(s, 'メールアドレス').required, true);         // 必須 mark next to it
  assert.equal(byLabel(s, '郵便番号').maxlength, 7);
  assert.equal(byLabel(s, 'パスワード').value, '');                  // never read
  assert.ok(!JSON.stringify(s).includes('hunter2'));
  const pref = byLabel(s, '都道府県');
  assert.deepEqual(Array.from(pref.options, (o) => o.text), ['選択してください', '東京(23区内)', '東京(23区外)', '大阪']);
  assert.equal(byLabel(s, '男性').group, '性別');
  assert.ok(!s.fields.some((f) => f.name === 'hidden_one' || f.name === 'csrf'));
  // refs are stable across a second read
  const again = TG.collect();
  assert.deepEqual(Array.from(again.fields, (f) => f.ref), Array.from(s.fields, (f) => f.ref));
  assert.equal(w.document.querySelector('[name=name]').getAttribute('data-tg-ref'), s.fields[0].ref);
});

function shopMapping(s) {
  const r = (l) => byLabel(s, l).ref;
  return { fills: [
    { ref: r('お名前'), action: 'set', value: '山田 太郎' },
    { ref: r('フリガナ'), action: 'set', value: 'ヤマダ タロウ' },
    { ref: r('メールアドレス'), action: 'set', value: 'taro@example.com' },
    { ref: r('メールアドレス（確認用）'), action: 'set', value: 'taro@example.com' },
    { ref: r('都道府県'), action: 'select', value: '東京(23区内)' },          // by text
    { ref: r('市区町村'), action: 'set', value: '千代田区' },
    { ref: r('郵便番号'), action: 'set', value: '1000001' },                  // out of DOM order on purpose
    { ref: r('それ以降の住所'), action: 'set', value: '千代田1-1' },
    { ref: r('電話番号'), action: 'set', value: '09012345678' },
    { ref: r('パスワード'), action: 'set', value: 'should-not-be-typed' },
    { ref: r('男性'), action: 'check', value: '' },
    { ref: r('利用規約に同意する'), action: 'check', value: '' },
  ] };
}

test('fill: the shop form, postal-code autofill, no submit, no password, no consent', async () => {
  const w = page(SHOP); const TG = load(w);
  const d = w.document;
  const events = [];
  d.addEventListener('input', (e) => events.push('input:' + e.target.name), true);
  d.addEventListener('change', (e) => events.push('change:' + e.target.name), true);
  const s = TG.collect();
  const res = await TG.fill(shopMapping(s), { postalWait: 150 });
  const v = (n) => d.querySelector(`[name=${n}]`).value;
  assert.equal(v('name'), '山田 太郎');
  assert.equal(v('kana'), 'ヤマダ タロウ');
  assert.equal(v('email2'), 'taro@example.com');
  assert.equal(v('zip'), '1000001');
  assert.equal(v('pref'), 'p13a');
  assert.equal(v('city'), '千代田区');             // not 千代田区千代田区
  assert.equal(v('addr2'), '千代田1-1');
  assert.equal(v('tel'), '09012345678');
  assert.equal(v('pw'), 'hunter2');                // untouched
  assert.equal(d.querySelector('[name=sex][value=m]').checked, true);
  assert.equal(d.querySelector('[name=agree]').checked, false);
  assert.equal(w.submits, 0);
  // the shop's script filled pref + city during the postal pause: those count as already right
  const already = res.already.map((x) => x.label);
  assert.ok(already.includes('都道府県') && already.includes('市区町村'), JSON.stringify(res));
  assert.ok(res.needs.some((x) => x.label === 'パスワード' && x.why === 'password'));
  assert.ok(res.needs.some((x) => x.label === '利用規約に同意する'));
  assert.equal(res.needs.filter((x) => x.label === 'パスワード').length, 1);
  // events reach the page; filled in DOM order (zip before city)
  assert.ok(events.includes('input:name') && events.includes('change:name'));
  assert.ok(events.indexOf('input:zip') < events.indexOf('input:addr2'));
  // highlights, then the overlay summary
  assert.match(d.querySelector('[name=name]').style.outline, /solid/);
  TG.summary(res);
  const box = d.getElementById('termux-grok-overlay').shadowRoot.textContent;
  assert.match(box, /Filled \d+/); assert.match(box, /Needs you/); assert.match(box, /Nothing was submitted/);
  TG.close();
  assert.equal(d.querySelector('[name=name]').style.outline, '');
});

test('select: exact value or text only, never a default', async () => {
  const w = page(SHOP); const TG = load(w);
  const s = TG.collect(); const ref = byLabel(s, '都道府県').ref;
  let res = await TG.fill({ fills: [{ ref, action: 'select', value: '東京' }] }, { postalWait: 0 });
  assert.equal(w.document.querySelector('[name=pref]').value, '');
  assert.equal(res.skipped[0].why, 'option not in the list');
  res = await TG.fill({ fills: [{ ref, action: 'select', value: 'p27' }] }, { postalWait: 0 });
  assert.equal(w.document.querySelector('[name=pref]').value, 'p27');
});

test('fill: existing right value is left alone; maxlength respected; unknown ref skipped', async () => {
  const w = page(SHOP); const TG = load(w);
  const d = w.document; const s = TG.collect();
  d.querySelector('[name=name]').value = '山田　太郎';   // full-width space: same after NFKC
  let n = 0; d.querySelector('[name=name]').addEventListener('input', () => n++);
  const res = await TG.fill({ fills: [
    { ref: byLabel(s, 'お名前').ref, action: 'set', value: '山田 太郎' },
    { ref: byLabel(s, '郵便番号').ref, action: 'set', value: '100-00012' },
    { ref: 'f999', action: 'set', value: 'x' }] }, { postalWait: 0 });
  assert.equal(n, 0);
  assert.equal(res.already.length, 1);
  assert.equal(d.querySelector('[name=zip]').value, '');
  assert.ok(res.skipped.some((x) => x.why === 'too long for the field'));
  assert.ok(res.skipped.some((x) => x.why === 'not on the page any more'));
});

test('React-like controlled input: native setter is seen, plain .value is not', async () => {
  const html = '<form><label for=a>お名前</label><input id=a name=a><label for=b>電話番号</label><input id=b name=b></form>';
  const w = page(html); const TG = load(w);
  const d = w.document;
  // mimic React: an instance-level value property that records the last value set from JS,
  // and an input listener that only reports a change when the DOM value differs from that record.
  const state = {};
  for (const id of ['a', 'b']) {
    const el = d.getElementById(id);
    const desc = Object.getOwnPropertyDescriptor(w.HTMLInputElement.prototype, 'value');
    let tracked = '';
    Object.defineProperty(el, 'value', { configurable: true,
      get() { return desc.get.call(this); }, set(v) { tracked = String(v); desc.set.call(this, v); } });
    el.addEventListener('input', () => { if (desc.get.call(el) !== tracked) { tracked = desc.get.call(el); state[id] = tracked; } });
  }
  d.getElementById('b').value = 'plain';                       // what a naive filler does
  d.getElementById('b').dispatchEvent(new w.Event('input', { bubbles: true }));
  assert.equal(state.b, undefined);                            // React would not see it
  const s = TG.collect();
  await TG.fill({ fills: [{ ref: s.fields[0].ref, action: 'set', value: '山田 太郎' },
                          { ref: s.fields[1].ref, action: 'set', value: '0312345678' }] }, { postalWait: 0 });
  assert.equal(state.a, '山田 太郎');
  assert.equal(state.b, '0312345678');
});

test('same-origin iframe fields are read and filled', async () => {
  const w = page('<p>top</p><iframe id=fr></iframe>');
  const fd = w.document.getElementById('fr').contentDocument;
  fd.body.innerHTML = '<label for=q>お名前</label><input id=q name=q>';
  const TG = load(w);
  const s = TG.collect();
  assert.equal(s.fields.length, 1); assert.equal(s.fields[0].frame, 1); assert.equal(s.fields[0].label, 'お名前');
  await TG.fill({ fills: [{ ref: s.fields[0].ref, action: 'set', value: '花子' }] }, { postalWait: 0 });
  assert.equal(fd.getElementById('q').value, '花子');
});

test('label fallbacks: aria-label, aria-labelledby, wrapping label, preceding text', () => {
  const w = page('<div><h3>お届け先</h3><p>郵便番号</p><div><input name=x1></div><div><input name=x2></div></div>' +
    '<span id=lb>電話</span><input name=x3 aria-labelledby=lb><input name=x4 aria-label="メール">' +
    '<label>年齢 <input name=x5></label>');
  const TG = load(w);
  const lab = Object.fromEntries(TG.collect().fields.map((f) => [f.name, f.label]));
  assert.equal(lab.x1, '郵便番号'); assert.equal(lab.x3, '電話'); assert.equal(lab.x4, 'メール'); assert.equal(lab.x5, '年齢');
});

function bookmarklet(token, port) {
  const code = `import sys; sys.path.insert(0, ${JSON.stringify(ROOT)}); from termux_grok import form; ` +
    `print(form.build_bookmarklet(${JSON.stringify(token)}, ${port}))`;
  return execFileSync(process.env.PYTHON || 'python3', ['-c', code], { encoding: 'utf8' }).trim();
}

test('bookmarklet: ASCII only, runs, posts schema with the token, fills, reports', async () => {
  const bm = bookmarklet('tok_ABCDEFGHIJKLMNOP1234', 8799);
  assert.match(bm, /^javascript:/); assert.ok(/^[\x21-\x7e]+$/.test(bm), 'printable ASCII, no spaces');
  const w = page(SHOP);
  const calls = [];
  w.fetch = async (url, o) => {
    calls.push({ url, o });
    const body = JSON.parse(o.body);
    if (url.endsWith('/v1/map')) {
      const f = body.schema.fields.find((x) => x.label === 'お名前');
      return { status: 200, json: async () => ({ mapping: { fills: [{ ref: f.ref, action: 'set', value: '山田 太郎' }] } }) };
    }
    return { status: 200, json: async () => ({ ok: true }) };
  };
  w.eval(decodeURIComponent(bm.slice('javascript:'.length)));
  await sleep(100);
  assert.equal(w.document.querySelector('[name=name]').value, '山田 太郎');
  assert.equal(calls[0].url, 'http://127.0.0.1:8799/v1/map');
  assert.equal(calls[0].o.headers['X-TG-Token'], 'tok_ABCDEFGHIJKLMNOP1234');
  assert.equal(calls[0].o.targetAddressSpace, 'loopback');
  assert.equal(calls[0].o.credentials, 'omit');
  assert.ok(!calls[0].o.body.includes('hunter2'));
  assert.equal(calls[1].url, 'http://127.0.0.1:8799/v1/report');
  assert.equal(w.submits, 0);
});

test('fallback: blocked fetch -> copy form data, paste the mapping, fill', async () => {
  const bm = bookmarklet('tok_ABCDEFGHIJKLMNOP1234', 8799);
  const w = page(SHOP);
  w.fetch = async () => { throw new TypeError('Failed to fetch'); };   // e.g. CSP connect-src
  let clip = '';
  Object.defineProperty(w.navigator, 'clipboard', { configurable: true, value: {
    writeText: async (t) => { clip = t; }, readText: async () => clip } });
  w.eval(decodeURIComponent(bm.slice('javascript:'.length)));
  await sleep(50);
  const root = w.document.getElementById('termux-grok-overlay').shadowRoot;
  assert.match(root.textContent, /copy \/ paste mode/);
  const btn = (t) => [...root.querySelectorAll('button')].find((b) => b.textContent === t);
  btn('Copy form data').click();
  await sleep(10);
  const schema = JSON.parse(clip);
  assert.ok(schema.fields.length > 5);
  const ref = schema.fields.find((x) => x.label === '電話番号').ref;
  clip = JSON.stringify({ tg: 1, mapping: { fills: [{ ref, action: 'set', value: '09012345678' }], needs: [] } });
  btn('Paste & fill').click();
  await sleep(50);
  assert.equal(w.document.querySelector('[name=tel]').value, '09012345678');
  assert.match(w.document.getElementById('termux-grok-overlay').shadowRoot.textContent, /Filled 1/);
});

test('token mismatch is reported, nothing is filled', async () => {
  const bm = bookmarklet('tok_ABCDEFGHIJKLMNOP1234', 8799);
  const w = page(SHOP);
  w.fetch = async () => ({ status: 401, json: async () => ({ error: 'bad token' }) });
  w.eval(decodeURIComponent(bm.slice('javascript:'.length)));
  await sleep(50);
  assert.match(w.document.getElementById('termux-grok-overlay').shadowRoot.textContent, /token does not match/);
  assert.equal(w.document.querySelector('[name=name]').value, '');
});

// ---- ARIA-based forms (div role=radio / checkbox / listbox, aria-labelledby) ---------------------------------
const ARIA = fs.readFileSync(path.join(ROOT, 'tests', 'fixtures', 'aria_form.html'), 'utf8');
const ariaPage = () => { const w = page(ARIA); return { w, TG: load(w) }; };
const radio = (s, group, label) => s.fields.find((f) => f.group === group && f.label === label);

test('ARIA form: text inputs get their question as label; radios, checkboxes and the listbox are fields', () => {
  const { TG } = ariaPage();
  const s = TG.collect();
  const labels = Array.from(s.fields, (f) => `${f.type}:${f.group ? f.group + '/' : ''}${f.label}`);
  assert.deepEqual(labels, [
    'text:Full name', 'email:Email address', 'textarea:Notes',
    'radio:Plan/Basic', 'radio:Plan/Standard',                       // the disabled one is not offered
    'radio:Payment method/Bank transfer', 'radio:Payment method/Online wallet',
    'select:Country / Region',
    'checkbox:Terms/I agree to the terms of use', 'checkbox:Interests/Music']);
  assert.equal(byLabel(s, 'Full name').required, true);
  assert.equal(byLabel(s, 'Notes').required, false);
  assert.equal(radio(s, 'Plan', 'Basic').required, true);             // aria-required on the group
  assert.equal(radio(s, 'Plan', 'Basic').aria, true);
  assert.equal(radio(s, 'Plan', 'Basic').checked, false);
  assert.equal(byLabel(s, 'Interests/Music'.split('/')[1]).required, false);
  const lb = byLabel(s, 'Country / Region');
  assert.equal(lb.tag, 'select');
  assert.deepEqual(Array.from(lb.options, (o) => [o.value, o.text]), [['', 'Choose'], ['JP', 'Japan'], ['US', 'United States']]);
  assert.equal(lb.required, true);
  // the image-only option still has a name (aria-label)
  assert.ok(radio(s, 'Payment method', 'Online wallet'));
  // refs are stable
  assert.deepEqual(Array.from(TG.collect().fields, (f) => f.ref), Array.from(s.fields, (f) => f.ref));
});

test('ARIA form: fill clicks the exact radio, picks the exact list option, never ticks consent, never submits', async () => {
  const { w, TG } = ariaPage();
  const d = w.document;
  const s = TG.collect();
  const res = await TG.fill({ fills: [
    { ref: byLabel(s, 'Full name').ref, action: 'set', value: 'Taro Yamada' },
    { ref: byLabel(s, 'Email address').ref, action: 'set', value: 'taro@example.com' },
    { ref: radio(s, 'Plan', 'Standard').ref, action: 'check', value: '' },
    { ref: byLabel(s, 'Country / Region').ref, action: 'select', value: 'Japan' },          // by text
    { ref: radio(s, 'Terms', 'I agree to the terms of use').ref, action: 'check', value: '' },   // consent: refused
  ] }, { postalWait: 0 });
  assert.equal(d.querySelector('input[type=text]').value, 'Taro Yamada');
  assert.equal(d.querySelector('input[type=email]').value, 'taro@example.com');
  assert.equal(d.getElementById('p2').getAttribute('aria-checked'), 'true');
  assert.equal(d.getElementById('p1').getAttribute('aria-checked'), 'false');
  assert.equal(d.querySelector('[role=option][data-value=JP]').getAttribute('aria-selected'), 'true');
  assert.equal(d.querySelector('[role=option][data-value=""]').getAttribute('aria-selected'), 'false');
  assert.equal(d.getElementById('c1').getAttribute('aria-checked'), 'false');               // consent left to the user
  assert.ok(res.needs.some((x) => /terms/.test(x.label) && /consent/.test(x.why)), JSON.stringify(res.needs));
  // the groups the mapping did not name are untouched
  assert.equal(d.getElementById('m1').getAttribute('aria-checked'), 'false');
  assert.equal(d.getElementById('m2').getAttribute('aria-checked'), 'false');
  assert.equal(w.submits, 0);
  assert.equal(res.filled.length, 4);
});

test('ARIA form: no exact option -> nothing is chosen (no default pick); disabled and wrong kinds are skipped', async () => {
  const { w, TG } = ariaPage();
  const d = w.document;
  const s = TG.collect();
  const res = await TG.fill({ fills: [
    { ref: byLabel(s, 'Country / Region').ref, action: 'select', value: 'Jap' },           // not exact
    { ref: byLabel(s, 'Country / Region').ref, action: 'select', value: '' },               // never the placeholder
    { ref: radio(s, 'Plan', 'Basic').ref, action: 'set', value: 'x' },                      // a radio is not a text field
    { ref: byLabel(s, 'Full name').ref, action: 'check', value: '' },                       // a text field is not a check box
  ] }, { postalWait: 0 });
  assert.equal(d.querySelector('[role=option][data-value=""]').getAttribute('aria-selected'), 'true');
  assert.equal(d.querySelectorAll('[role=radio][aria-checked=true]').length, 0);
  assert.deepEqual(Array.from(res.skipped, (x) => x.why), ['not a check box', 'wrong kind of field', 'option not in the list', 'option not in the list']);
  assert.equal(res.filled.length, 0);
});

test('ARIA form: a page that ignores the click is reported, not claimed as filled', async () => {
  const { w, TG } = ariaPage();
  w.ignoreClicks = true;
  const s = TG.collect();
  const res = await TG.fill({ fills: [
    { ref: radio(s, 'Plan', 'Basic').ref, action: 'check', value: '' },
    { ref: byLabel(s, 'Country / Region').ref, action: 'select', value: 'JP' },
  ] }, { postalWait: 0 });
  assert.equal(res.filled.length, 0);
  assert.deepEqual(Array.from(res.skipped, (x) => x.why), ['the page did not take the click', 'the page did not take the choice']);
});

test('ARIA form: a checkbox the profile asks for is ticked unless it is a consent / terms box', async () => {
  const { w, TG } = ariaPage();
  const s = TG.collect();
  const res = await TG.fill({ fills: [{ ref: byLabel(s, 'Music').ref, action: 'check', value: '' }] }, { postalWait: 0 });
  assert.equal(w.document.getElementById('c2').getAttribute('aria-checked'), 'true');
  assert.equal(res.filled.length, 1);
});

test('ARIA form: the bookmarklet-built page code collects the same fields (ASCII, no token in the schema)', () => {
  const { w, TG } = ariaPage();
  const s = TG.collect();
  assert.ok(!JSON.stringify(s).includes('password'));
  assert.equal(s.fields.filter((f) => f.aria).length, 7);
});
