/*
 * termux-grok bookmarklet loader (v0.2.2). `form bookmarklet` minifies this, puts in the port and
 * token, and makes it a javascript: URL (well under Brave Android's 5,000-character bookmark limit).
 * Lines are joined without line breaks, so every statement ends with ; or a brace.
 *
 * 1. fetch http://127.0.0.1:PORT/tgfill.js (token header) and run it with new Function
 * 1b. if fetch fails (Brave Android blocks a page's requests to 127.0.0.1): the clipboard, if it holds
 *    code signed by `termux-grok form clip` (or `form copy-code`) (HMAC-SHA256, key = the token)
 * 2. if eval is blocked or there is no signed code: <script src=".../tgfill.js?t=TOKEN">
 * 3. if that fails too: a panel that says which step failed and why, with what to do next, and
 *    a. "Bridge tab": opens http://127.0.0.1:PORT/bridge in a new tab (a top-level page, which
 *       Brave Shields and Chrome's Local Network Access do not block like a page's own requests);
 *       the tab sends the code here with postMessage and relays this page's requests to termux-grok
 *    b. "Paste code": runs code copied by `termux-grok form clip` / `form copy-code`, only if its HMAC-SHA256
 *       (key = the token) is right; that code then works in copy / paste mode
 * Both a and b need eval (new Function); a site that blocks eval needs `screen do`.
 */
(function(){
var P=__PORT__,T='__TOKEN__',O='http://127.0.0.1:'+P,d=document,E=[],V=0;
d.addEventListener('securitypolicyviolation',function(e){E.push('CSP blocked '+e.violatedDirective);});
function R(c,B){var f;try{f=new Function('B',c);}catch(e){V=1;E.push('eval: '+e.name);return 0;}f(B);return 1;}
function M(){
var x=d.getElementById('tg-l');if(x){x.remove();}
x=d.createElement('div');x.id='tg-l';
x.style.cssText='position:fixed;z-index:2147483647;left:0;right:0;bottom:0;background:#fff;color:#000;font:14px sans-serif;padding:8px;white-space:pre-wrap';
x.textContent='termux-grok: no code loaded\n- '+E.join('\n- ')+(V?'\nThis site blocks eval: use screen do.':'\nIf Android said the site cannot ask for permission: close overlay / bubble apps (Dashlane, chat bubbles, screen filters, Termux:Float), tap again, Allow.\nChrome: allow local network access.\nBrave (cannot reach 127.0.0.1): run termux-grok form clip in Termux, come back, tap tgfill again. Or:')+'\n';
(V?[]:[['Paste code',function(){C(0);}],['Bridge tab',W]]).concat([['Close',function(){x.remove();}]]).forEach(function(b){var e=d.createElement('button');e.textContent=b[0];e.onclick=b[1];x.appendChild(e);});
d.documentElement.appendChild(x);
}
function W(){
var w=open(O+'/bridge#'+T,'tgbridge');
if(!w){E.push('bridge: popup blocked');return M();}
addEventListener('message',function h(e){if(e.source===w&&e.origin===O&&e.data&&e.data.tg==='code'){removeEventListener('message',h);var x=d.getElementById('tg-l');if(x){x.remove();}if(!R(e.data.code,w)){M();}}});
}
function C(a){
var n=navigator.clipboard,k=window.crypto&&crypto.subtle,u=window.TextEncoder&&new TextEncoder();
(n&&n.readText?n.readText():Promise.reject(0)).catch(function(e){if(a){throw 'cannot read ('+(e&&e.name||'no API')+')';}return prompt('Paste: termux-grok form clip')||'';}).then(function(t){
var m=/^\/\*tgcode:([0-9a-f]{64})\*\/\n/.exec(t);
if(!m){throw 'no signed code (in Termux: termux-grok form clip)';}
if(!k||!u){throw 'needs https';}
var c=t.slice(m[0].length);
return k.importKey('raw',u.encode(T),{name:'HMAC',hash:'SHA-256'},false,['verify']).then(function(K){return k.verify('HMAC',K,new Uint8Array(m[1].match(/../g).map(function(h){return parseInt(h,16);})),u.encode(c));}).then(function(ok){if(!ok){throw 'bad signature, not run';}var x=d.getElementById('tg-l');if(x){x.remove();}if(!R(c)){M();}});
}).catch(function(e){E.push('clipboard: '+e);if(a){S();}else{M();}});
}
function S(){
var s=d.createElement('script');s.src=O+'/tgfill.js?t='+T;
s.onerror=function(){E.push('script tag: load error');M();};
d.documentElement.appendChild(s);
}
try{
fetch(O+'/tgfill.js',{headers:{'X-TG-Token':T},credentials:'omit',cache:'no-store',targetAddressSpace:'loopback'}).then(function(r){
if(!r.ok){E.push('fetch: HTTP '+r.status+(r.status===401?' (token mismatch: make the bookmarklet again)':''));return M();}
return r.text().then(function(c){if(!R(c)){S();}});
},function(e){E.push('fetch: '+e.name+': '+e.message+' (blocked before termux-grok, or serve not running)');C(1);});
}catch(e){E.push('fetch: '+e);C(1);}
})();
