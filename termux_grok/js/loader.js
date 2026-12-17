/*
 * termux-grok bookmarklet loader (v0.2.5). `form bookmarklet` minifies this, puts in the port and
 * token, and makes it a javascript: URL (well under Brave Android's 5,000-character bookmark limit).
 * Lines are joined without line breaks, so every statement ends with ; or a brace.
 *
 * 1. fetch http://127.0.0.1:PORT/tgfill.js (token header) and run it
 *    (new Function; if the page forbids eval: an inline <script> element, which only needs 'unsafe-inline')
 * 1b. if fetch fails (the page cannot reach 127.0.0.1, e.g. some Brave builds; a CSP with connect-src does
 *    the same): the clipboard, if it holds code signed by `termux-grok form clip` (or `form copy-code`)
 *    (HMAC-SHA256, key = the token)
 * 2. if eval and inline scripts are blocked or there is no signed code: <script src=".../tgfill.js?t=TOKEN">
 * 3. if that fails too: a panel that says which step failed and why, with what to do next, and
 *    a. "Bridge tab": opens http://127.0.0.1:PORT/bridge in a new tab (a top-level page, which
 *       Brave Shields, Chrome's Local Network Access and a page's CSP do not block like a page's own
 *       requests); the tab sends the code here with postMessage and relays this page's requests to
 *       termux-grok. This is the way for strict-CSP sites (connect-src / script-src without 127.0.0.1).
 *    b. "Paste code": runs code copied by `termux-grok form clip` / `form copy-code`, only if its HMAC-SHA256
 *       (key = the token) is right; that code then works in copy / paste mode. When the browser will not
 *       let the page read the clipboard, a text box takes the paste (prompt() cuts long text at about
 *       5,000 characters; the code is about 24,000).
 * Trusted Types (require-trusted-types-for 'script'): a policy "termux-grok" is made once per page; the
 *    inline script text and the script src go through it, and the script carries the page's own nonce
 *    (read from a script[nonce]), so strict nonce-based script-src pages run it too. Every step's error
 *    is pushed to the panel; nothing may die silently.
 * Both a and b need the code to run: new Function, or an inline <script>. A page that forbids both
 * needs `form bookmarklet --full` or `screen do`.
 */
(function(){
var P=__PORT__,T='__TOKEN__',O='http://127.0.0.1:'+P,d=document,w=window,E=[],V=0,Z=0;
d.addEventListener('securitypolicyviolation',function(e){E.push('CSP blocked '+e.violatedDirective);});
function I(x){return x;}
try{Z=w.trustedTypes&&(w.__tgZ=w.__tgZ||trustedTypes.createPolicy('termux-grok',{createScript:I,createScriptURL:I}));}catch(e){E.push('trusted types: '+e.name);}
function N(){var e=d.querySelector('script[nonce]');return e&&(e.nonce||e.getAttribute('nonce'))||'';}
function R(c,B){var f,t,s;try{f=new Function('B',c);}catch(e){E.push('eval: '+e.name);
w.__tgB=B;w.__tgR=0;t='window.__tgR=1;(function(B){'+c+'\n})(window.__tgB)';
try{s=d.createElement('script');s.nonce=N();s.textContent=Z?Z.createScript(t):t;d.documentElement.appendChild(s);s.remove();}catch(y){E.push('inline script: '+y.name);}
delete w.__tgB;if(w.__tgR){delete w.__tgR;return 1;}E.push('inline script: blocked');V=1;return 0;}f(B);return 1;}
function L(m,b,a){var x=d.getElementById('tg-l'),t;if(x){x.remove();}
x=d.createElement('div');x.id='tg-l';
x.style.cssText='position:fixed;z-index:2147483647;left:0;right:0;bottom:0;background:#fff;color:#000;padding:8px;white-space:pre-wrap';
x.textContent=m+'\n';
if(a){t=d.createElement('textarea');t.style.cssText='display:block;width:95%;height:5em;font-size:12px';t.placeholder=a;x.appendChild(t);}
b.concat([['Close',function(){x.remove();}]]).forEach(function(b){var e=d.createElement('button');e.textContent=b[0];e.onclick=b[1];x.appendChild(e);});
d.documentElement.appendChild(x);return t;}
function M(){
var X=/CSP blocked (connect|default)-src/.test(E.join());
L('termux-grok: no code loaded\n- '+E.join('\n- ')+(V?'\nEval, inline scripts (CSP / Trusted Types) are blocked here: use screen do.':(X?'\nThis site\'s CSP blocks localhost: tap Bridge tab (a 2nd tab), then come back here.':'\nAndroid: close overlay / bubble apps (chat bubbles, screen filters), tap again, Allow. Chrome: allow local network access. If the page cannot reach Termux: fallback: run termux-grok form clip, come back, tap again. Or:')),
V?[]:[['Bridge tab',W],['Paste code',function(){C(0);}]]);
}
function W(){
var u=open(O+'/bridge#'+T,'tgbridge');
if(!u){E.push('bridge: popup blocked');return M();}
addEventListener('message',function h(e){if(e.source===u&&e.origin===O&&e.data&&e.data.tg==='code'){removeEventListener('message',h);var x=d.getElementById('tg-l');if(x){x.remove();}if(!R(e.data.code,u)){M();}}});
}
function Q(){return new Promise(function(r){var t=L('Paste the code, then Run.',[['Run',function(){r(t.value);}]],'Paste code');});}
function C(a){
var n=navigator.clipboard,k=w.crypto&&crypto.subtle,u=w.TextEncoder&&new TextEncoder();
(n&&n.readText?n.readText():Promise.reject(0)).catch(function(e){if(a){throw 'cannot read ('+(e&&e.name||'no API')+')';}return Q();}).then(function(t){
var m=/^\/\*tgcode:([0-9a-f]{64})\*\/\n/.exec(t);
if(!m){throw 'no signed code (in Termux: termux-grok form clip)';}
if(!k||!u){throw 'needs https';}
var c=t.slice(m[0].length);
return k.importKey('raw',u.encode(T),{name:'HMAC',hash:'SHA-256'},false,['verify']).then(function(K){return k.verify('HMAC',K,new Uint8Array(m[1].match(/../g).map(function(h){return parseInt(h,16);})),u.encode(c));}).then(function(ok){if(!ok){throw 'bad signature, not run ('+t.length+' chars)';}var x=d.getElementById('tg-l');if(x){x.remove();}if(!R(c)){M();}});
}).catch(function(e){E.push('clipboard: '+e);if(a){S();}else{M();}});
}
function S(){
var s=d.createElement('script'),u=O+'/tgfill.js?t='+T;
try{s.nonce=N();s.src=Z?Z.createScriptURL(u):u;}catch(e){E.push('script tag: '+e.name);return M();}
s.onerror=function(){E.push('script tag: load error');M();};
d.documentElement.appendChild(s);
}
try{
fetch(O+'/tgfill.js',{headers:{'X-TG-Token':T},credentials:'omit',cache:'no-store',targetAddressSpace:'loopback'}).then(function(r){
if(!r.ok){E.push('fetch: HTTP '+r.status+(r.status===401?' (token mismatch: remake the bookmark)':''));return M();}
return r.text().then(function(c){if(!R(c)){S();}});
},function(e){E.push('fetch: '+e.name+': '+e.message+' (blocked, or serve not running)');C(1);}).catch(function(e){E.push('loader: '+e);M();});
}catch(e){E.push('fetch: '+e);C(1);}
})();
