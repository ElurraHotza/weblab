/* weblab action recorder (injected only into pages of the filtered site).
 * Records clicks (selector + visible text, no values), inputs (text values;
 * password/hidden/sensitive fields masked), Enter key, scroll, navigation,
 * new tabs. Sends to same-origin /__weblab__/act which the proxy answers
 * locally (never forwarded upstream). */
(function () {
  if (window.__weblabRec) return;
  window.__weblabRec = 1;
  var EP = '/__weblab__/act';
  var pid = Math.random().toString(36).slice(2, 10);
  var inFrame = true; try { inFrame = window.top !== window; } catch (e) { inFrame = true; }
  var q = [], timer = null;
  function flush() {
    timer = null;
    if (!q.length) return;
    var b = JSON.stringify(q); q = [];
    try { if (navigator.sendBeacon && navigator.sendBeacon(EP, new Blob([b], {type: 'text/plain'}))) return; } catch (e) {}
    try { var x = new XMLHttpRequest(); x.open('POST', EP, true); x.send(b); } catch (e) {}
  }
  function send(ev, now) {
    ev.ts = Date.now(); ev.page = pid; ev.url = location.href; if (inFrame) ev.frame = true;
    q.push(ev);
    if (now) flush(); else if (!timer) timer = setTimeout(flush, 300);
  }
  function okIdent(s) { return /^[A-Za-z_][\w-]*$/.test(s); }
  function sel(el) {
    if (!el || el.nodeType !== 1) return null;
    var parts = [], cur = el;
    for (var i = 0; cur && cur.nodeType === 1 && i < 7; i++) {
      if (cur.id && okIdent(cur.id) && document.querySelectorAll('#' + cur.id).length === 1) { parts.unshift('#' + cur.id); break; }
      var tag = cur.tagName.toLowerCase();
      if (tag === 'html' || tag === 'body') { parts.unshift(tag); break; }
      var s = tag;
      var cn = (typeof cur.className === 'string' ? cur.className : '').trim();
      var cls = cn ? cn.split(/\s+/).filter(okIdent).slice(0, 2) : [];
      if (cls.length) s += '.' + cls.join('.');
      var p = cur.parentElement;
      if (p) {
        var same = [].filter.call(p.children, function (c) { return c.tagName === cur.tagName; });
        if (same.length > 1) s += ':nth-of-type(' + (same.indexOf(cur) + 1) + ')';
      }
      parts.unshift(s); cur = p;
    }
    return parts.join(' > ');
  }
  function text(el) {
    if (!el) return '';
    var t = el.innerText || el.getAttribute && (el.getAttribute('title') || el.getAttribute('alt') || el.getAttribute('aria-label')) || '';
    if (!t && el.tagName === 'INPUT' && /^(button|submit)$/i.test(el.type)) t = el.value;
    return String(t).replace(/\s+/g, ' ').trim().slice(0, 40);
  }
  function sensitive(el) {
    var t = (el.type || '').toLowerCase();
    var n = ((el.name || '') + ' ' + (el.id || '') + ' ' + (el.getAttribute('autocomplete') || '') + ' ' + (el.placeholder || '')).toLowerCase();
    return t === 'password' || t === 'hidden' || /pass|pwd|token|secret|card|cvv|captcha|otp|验证码|密码|手机|phone|mobile|email|身份证/.test(n);
  }
  function nav(kind) {
    send({type: 'nav', kind: kind, title: document.title.slice(0, 120), referrer: document.referrer || null}, true);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', function () { nav('load'); });
  else nav('load');
  window.addEventListener('hashchange', function () { nav('hashchange'); });
  window.addEventListener('popstate', function () { nav('popstate'); });
  ['pushState', 'replaceState'].forEach(function (m) {
    var orig = history[m];
    if (!orig) return;
    history[m] = function () { var r = orig.apply(this, arguments); try { nav(m); } catch (e) {} return r; };
  });
  var origOpen = window.open;
  window.open = function (u) {
    try { send({type: 'open', target_url: u ? String(u).slice(0, 500) : null}, true); } catch (e) {}
    return origOpen.apply(this, arguments);
  };
  document.addEventListener('click', function (e) {
    var t = e.target;
    if (!t || t.nodeType !== 1) return;
    var hit = t.closest ? (t.closest('a,button,input,select,label,[onclick],[role=button]') || t) : t;
    var a = t.closest ? t.closest('a') : null;
    send({type: 'click', selector: sel(t), selector_alt: hit !== t ? sel(hit) : null,
          tag: t.tagName.toLowerCase(), text: text(hit),
          href: a ? a.getAttribute('href') : null, link_target: a ? (a.getAttribute('target') || null) : null,
          x: e.clientX, y: e.clientY}, true);
  }, true);
  var pending = {};
  function recordInput(el) {
    var masked = sensitive(el);
    var v = el.value == null ? '' : String(el.value);
    send({type: 'input', selector: sel(el), input_type: (el.type || el.tagName).toLowerCase(),
          name: el.name || null, masked: masked,
          value: masked ? '***' : v.slice(0, 200), length: v.length});
  }
  document.addEventListener('input', function (e) {
    var el = e.target;
    if (!el || !('value' in el)) return;
    var k = sel(el);
    clearTimeout(pending[k]);
    pending[k] = setTimeout(function () { delete pending[k]; recordInput(el); }, 700);
  }, true);
  document.addEventListener('change', function (e) {
    var el = e.target;
    if (!el || !('value' in el)) return;
    var k = sel(el);
    if (pending[k]) { clearTimeout(pending[k]); delete pending[k]; }
    if (/^(checkbox|radio)$/i.test(el.type)) { send({type: 'check', selector: sel(el), checked: !!el.checked}); return; }
    recordInput(el);
  }, true);
  document.addEventListener('keydown', function (e) {
    if (e.key !== 'Enter') return;
    var el = e.target;
    if (el && 'value' in el) {
      var k = sel(el);
      if (pending[k]) { clearTimeout(pending[k]); delete pending[k]; recordInput(el); }
    }
    send({type: 'key', key: 'Enter', selector: sel(el)}, true);
  }, true);
  var lastScroll = 0, scrollT = null;
  window.addEventListener('scroll', function () {
    clearTimeout(scrollT);
    scrollT = setTimeout(function () {
      var y = Math.round(window.scrollY), x = Math.round(window.scrollX);
      if (Math.abs(y - lastScroll) < 80) return;
      lastScroll = y;
      send({type: 'scroll', x: x, y: y, max_y: document.documentElement.scrollHeight});
    }, 600);
  }, {passive: true});
  window.addEventListener('pagehide', function () { send({type: 'leave'}, true); });
})();
