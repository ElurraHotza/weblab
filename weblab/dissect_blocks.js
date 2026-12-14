// Runs in the page (WebDriver execute/sync). Finds page blocks and measures them.
// arguments[0] = [{id, tokens:[...]}]  (strings taken from recorded API responses)
// arguments[1] = search term hint (may be "")
const apis = arguments[0] || [], term = arguments[1] || "";
const doc = document.documentElement, body = document.body;
const vw = doc.clientWidth, vh = doc.clientHeight;
const PW = Math.max(doc.scrollWidth, body.scrollWidth), PH = Math.max(doc.scrollHeight, body.scrollHeight);
const styles = new Map();
function style(e) {
  if (!styles.has(e)) styles.set(e, e.ownerDocument.defaultView.getComputedStyle(e));
  return styles.get(e);
}
function R(e){const r=e.getBoundingClientRect(); return {x:Math.round(r.left+scrollX), y:Math.round(r.top+scrollY), w:Math.round(r.width), h:Math.round(r.height)};}
function vis(e){const r=e.getBoundingClientRect(); if(r.width<2||r.height<2) return false; const s=style(e); return s.visibility==='visible' && s.display!=='none' && Number(s.opacity)>0.05;}
// Text of an element. Some sites render text that innerText does
// not return; then fall back to text nodes whose parent is actually laid out (has client rects).
const rectCache=new Map(); const laid=p=>{ if(!rectCache.has(p)) rectCache.set(p, p.getClientRects().length>0); return rectCache.get(p); };
const SKIPT=new Set(['SCRIPT','STYLE','NOSCRIPT','TEMPLATE','TEXTAREA','OPTION']);
function walkText(e){ const w=document.createTreeWalker(e, NodeFilter.SHOW_TEXT); const parts=[]; let n;
  while((n=w.nextNode())){ const p=n.parentElement; if(!p||SKIPT.has(p.tagName)||!laid(p)) continue; parts.push(n.nodeValue); }
  return parts.join(' '); }
const txtCache=new Map(); let innerTextGaps=0;
function txt(e){ if(txtCache.has(e)) return txtCache.get(e);
  let s=(e.innerText||'').replace(/\s+/g,' ').trim();
  const tc=(e.textContent||'').length;
  if(tc>1.5*s.length+200){ const w=walkText(e).replace(/\s+/g,' ').trim(); if(w.length>1.5*s.length+200){ s=w; e.__scInnerTextGap=true; innerTextGaps++; } }
  txtCache.set(e,s); return s; }
function cls(e){return ((typeof e.className==='string'?e.className:'')+' '+(e.id||'')).toLowerCase();}
function okIdent(s){return /^[A-Za-z_][\w-]*$/.test(s);}
function sel(el){
  const parts=[]; let cur=el;
  for(let i=0;cur&&cur.nodeType===1&&i<7;i++){
    if(cur.id&&okIdent(cur.id)&&document.querySelectorAll('#'+cur.id).length===1){parts.unshift('#'+cur.id);break;}
    const tag=cur.tagName.toLowerCase(); if(tag==='body'||tag==='html'){parts.unshift(tag);break;}
    let s=tag; const c=(typeof cur.className==='string'?cur.className:'').trim().split(/\s+/).filter(okIdent).slice(0,2);
    if(c.length) s+='.'+c.join('.');
    const p=cur.parentElement; if(p){const same=[...p.children].filter(x=>x.tagName===cur.tagName); if(same.length>1) s+=':nth-of-type('+(same.indexOf(cur)+1)+')';}
    parts.unshift(s); cur=p;
  }
  return parts.join(' > ');
}
function links(e){return e.querySelectorAll('a[href]').length;}
function hay(e){
  const imgs=[...e.querySelectorAll('img')].map(i=>(i.currentSrc||i.src||'')+' '+(i.getAttribute('data-src')||''));
  const bgs=[...e.querySelectorAll('[style*="background"]')].map(x=>x.style.backgroundImage||'');
  const hrefs=[...e.querySelectorAll('a[href]')].map(a=>a.href);
  return txt(e)+' '+imgs.join(' ')+' '+bgs.join(' ')+' '+hrefs.join(' ');
}
function apiHits(e){
  const h=hay(e), out={};
  for(const a of apis){ let n=0, ex=null; for(const t of a.tokens){ if(t && h.indexOf(t)>=0){ n++; if(!ex) ex=t; } } if(n>0) out[a.id]={hits:n, example:ex}; }
  return out;
}
function samples(e){
  const w=document.createTreeWalker(e, NodeFilter.SHOW_TEXT); const arr=[]; let n;
  while((n=w.nextNode())){ const p=n.parentElement; if(!p||['SCRIPT','STYLE'].includes(p.tagName)) continue; const t=n.nodeValue.replace(/\s+/g,' ').trim(); if(t.length>=6) arr.push(t.slice(0,18)); if(arr.length>6000) break; }
  if(!arr.length) return [];
  const k=Math.min(9, arr.length), out=[];
  for(let i=0;i<k;i++) out.push(arr[Math.floor(i*(arr.length-1)/Math.max(1,k-1))]);
  return [...new Set(out)];
}
function subtreeClasses(e){
  const cnt={}; const els=[e, ...e.querySelectorAll('*')].slice(0,3000);
  for(const x of els){ const c=(typeof x.className==='string'?x.className:'').trim(); if(!c) continue; for(const k of c.split(/\s+/)) if(okIdent(k)) cnt[k]=(cnt[k]||0)+1; }
  return Object.entries(cnt).sort((a,b)=>b[1]-a[1]).slice(0,30).map(x=>x[0]);
}
function subtreeIds(e){ return [e, ...e.querySelectorAll('[id]')].map(x=>x.id).filter(x=>x&&okIdent(x)).slice(0,15); }
const contains=(a,b)=>a!==b&&a.contains(b);
function pickNonNested(cands, max){
  cands.sort((a,b)=>b.score-a.score); const kept=[];
  for(const c of cands){ if(kept.some(k=>contains(k.el,c.el)||contains(c.el,k.el))) continue; kept.push(c); if(kept.length>=max) break; }
  return kept;
}
const all=[...body.querySelectorAll('*')].filter(e=>!['SCRIPT','STYLE','NOSCRIPT','LINK','META','svg','path','BR','OPTION'].includes(e.tagName));
const visCache=new Map(); const V=e=>{ if(!visCache.has(e)) visCache.set(e, vis(e)); return visCache.get(e); };
const visible = all.filter(V);
const blocks=[];
function add(kind, el, extra){ blocks.push(Object.assign({kind, el}, extra||{})); }
function inRegion(el, ...kinds) {
  return blocks.some(b => kinds.includes(b.kind) && b.el.contains(el));
}

const control = 'a[href], button, summary, [role="button"], [role="link"], [role^="menuitem"], [role="tab"], [onclick]';
const navLandmark = 'nav, header, [role="navigation"], [role="menubar"], [role="banner"]';
const footerLandmark = 'footer, [role="contentinfo"]';
const tableSelector = 'table, [role="table"], [role="grid"]';
function action(e) {
  if (e.matches(control) || (e.hasAttribute("tabindex") && e.tabIndex >= 0)) return true;
  return style(e).cursor === "pointer" && e.parentElement && style(e.parentElement).cursor !== "pointer";
}
function inside(outer, inner) {
  return inner.x >= outer.x - 2 && inner.y >= outer.y - 2
    && inner.x + inner.w <= outer.x + outer.w + 2 && inner.y + inner.h <= outer.y + outer.h + 2;
}
function actionTargets(e, bounds, candidates) {
  const kept = [];
  for (const item of candidates) {
    if (!e.contains(item.el) || !inside(bounds, item.rect)) continue;
    if (kept.some(k => k.el.contains(item.el) || inside(k.rect, item.rect))) continue;
    kept.push(item);
  }
  return kept;
}

function hasSurface(css) {
  return css.backgroundColor !== "transparent" && !/^rgba\(.*,\s*0\)$/.test(css.backgroundColor);
}

{
  const candidates = visible.filter(el => (el.matches('[role="contentinfo"], footer') || /(?:^|[-_\s])footer(?:$|[-_\s])/.test(cls(el)))
    && R(el).w >= vw * 0.5 && R(el).y + R(el).h > PH * 0.55)
    .map(el => ({el, score: R(el).w * R(el).h}));
  for (const {el} of pickNonNested(candidates, 1)) add("footer", el);
}

// A tab strip, its surrounding panel, and a table carry different information.
{
  const candidates = [];
  for (const el of visible) {
    const semantic = el.matches('[role="tablist"]');
    if (!semantic && !/(?:^|[-_\s])(?:tabs|tablist|tab-list)(?:$|[-_\s])/.test(cls(el))
        && !el.querySelector(':scope > [role="tab"], :scope > li > [data-toggle="tab"], :scope > li > [data-bs-toggle="tab"]')) continue;
    if (inRegion(el, "footer")) continue;
    const bounds = R(el);
    if (bounds.w < 100 || bounds.h < 16 || bounds.h > 180) continue;
    const tabs = [...el.children].map(child => action(child) ? child : child.querySelector(control))
      .filter(tab => tab && V(tab) && txt(tab).length > 0);
    if (tabs.length < 2) continue;
    const first = R(tabs[0]);
    if (!semantic && !tabs.every(tab => Math.abs(R(tab).y - first.y) < first.h)) continue;
    const selected = tabs.find(tab => tab.matches('[aria-selected="true"], [data-state="active"], .active')
      || tab.parentElement.matches('.active, [aria-selected="true"]'));
    candidates.push({el, score: (semantic ? 100 : 0) + tabs.length, item_count: tabs.length,
      label: selected ? txt(selected).slice(0, 60) : ""});
  }
  for (const {el, label, item_count} of pickNonNested(candidates, Infinity)) add("tabs", el, {label, item_count});

  for (const el of visible) {
    if (!el.matches(tableSelector) || el.matches('[role="presentation"], [role="none"]') || inRegion(el, "footer")
        || R(el).w < 160) continue;
    const rows = [...el.querySelectorAll('tr, [role="row"]')].filter(row => V(row) && row.closest(tableSelector) === el);
    const header = el.tHead && V(el.tHead) ? el.tHead : rows.find(row =>
      row.querySelector(':scope > [role="columnheader"], :scope > th:not([scope="row"])'));
    const columnCount = rows.reduce((max, row) => Math.max(max, [...row.children].filter(cell =>
      V(cell) && cell.matches('th, td, [role="columnheader"], [role="rowheader"], [role="cell"], [role="gridcell"]')).length), 0);
    const rowCount = rows.filter(row => !header?.contains(row)).length;
    if (columnCount < 2 || rowCount < (header ? 1 : 2)) continue;
    add("table", el, {item_count: rowCount, column_count: columnCount});
    if (header) add("table-head", header, {column_count: columnCount});
  }

  for (const {el: strip, label} of blocks.filter(b => b.kind === "tabs")) {
    const tabRect = R(strip);
    for (let el = strip.parentElement; el && el !== body; el = el.parentElement) {
      const rect = R(el);
      if (rect.h < tabRect.h + 32 || rect.w > tabRect.w * 1.3) continue;
      const content = [...el.querySelectorAll('[role="tabpanel"], .tab-content, .tab-pane, ' + tableSelector)]
        .find(part => V(part) && R(part).y >= tabRect.y + tabRect.h - 4 && R(part).w >= tabRect.w * 0.6);
      if (!content) continue;
      if (!blocks.some(b => b.kind === "panel" && b.el === el)) add("panel", el, {label});
      break;
    }
  }
}

{
  const candidates = [];
  for (const el of visible) {
    const rect = R(el);
    if (rect.w < 110 || rect.h < 16 || rect.h > 160 || inRegion(el, "footer", "tabs")) continue;
    const semantic = el.matches('[role="toolbar"]');
    const named = /(?:^|[-_\s])(?:toolbar|tool-bar|action-bar)(?:$|[-_\s])/.test(cls(el));
    const pinned = ["sticky", "fixed"].includes(style(el).position) && rect.w >= 0.65 * vw && rect.h <= 0.19 * vh;
    if (!semantic && !named && !pinned) continue;
    if (!semantic && ![...el.querySelectorAll(control + ', input, select')].some(V)) continue;
    candidates.push({el, score: (semantic ? 100 : 0) + (named ? 10 : 0) + (pinned ? 3 : 0)});
  }
  for (const {el} of pickNonNested(candidates, Infinity)) add("toolbar", el);
}

// Prefer the bar that contains the controls over the surrounding header.
{
  const targets = visible
    .filter(e => action(e) && !e.closest('form, [role="search"]'))
    .map(el => ({el, rect: R(el)}))
    .filter(({rect}) => rect.w >= 12 && rect.h >= 12);
  const candidates = [];
  for (const el of visible) {
    const r = R(el);
    const landmark = el.matches('nav, [role="navigation"], [role="menubar"]');
    if (inRegion(el, "footer", "toolbar", "tabs")) continue;
    if (landmark ? r.w < 55 || r.h < 12 : r.y >= 260 || r.w < 0.5 * vw || r.h < 20 || r.h > 260) continue;
    const named = /nav|menu|header|topbar|toolbar/.test(cls(el)) || el.tagName === "HEADER";
    if (!landmark && !named && (r.w < 0.65 * vw || r.h > 120)) continue;
    const items = actionTargets(el, r, targets);
    if (items.length < (landmark ? 2 : 4)) continue;
    candidates.push({el, landmark, score: items.length + (landmark ? 8 : named ? 1 : 0) - Math.min(r.h / 48, 5),
      count: items.length});
  }
  let inferred = 0;
  for (const item of pickNonNested(candidates, Infinity)) {
    if (!item.landmark && inferred++ >= 2) continue;
    add("nav", item.el, {control_count: item.count});
  }
}

// search
{ const ins=[...document.querySelectorAll('input,textarea')].filter(i=>V(i) && /^(text|search|)$/i.test(i.type||'') && /search|keyword|txt|query|检索|搜索|kw|标题/i.test((i.id||'')+' '+(i.name||'')+' '+(typeof i.className==='string'?i.className:'')+' '+(i.placeholder||'')));
  ins.sort((a,b)=>R(b).w-R(a).w);
  if(ins.length){ const inp=ins[0]; let c=inp.parentElement, btn=null;
    while(c && c!==body){ btn=[...c.querySelectorAll('a,button,input[type=button],input[type=submit],span,i,div')].find(b=>b!==inp && V(b) && /检索|搜索|search|btn-s/i.test((b.innerText||'')+' '+(b.value||'')+' '+(typeof b.className==='string'?b.className:'')+' '+(b.id||''))); if(btn) break; c=c.parentElement; }
    if(c && c!==body){ if(R(c).w<300 && c.parentElement && R(c.parentElement).w<0.95*vw) c=c.parentElement;
      add('search', c, {input_selector: sel(inp), placeholder: (inp.placeholder||'').slice(0,60), button_text: btn? txt(btn).slice(0,20)||(btn.value||''):'' , button_selector: btn? sel(btn):null}); } } }

// Dialog content can be inside a fullscreen wrapper and backdrop.
{
  const candidates = [];
  const hint = /(?:^|[-_\s])(?:dialog|modal|popover|popup|lightbox)(?:$|[-_\s])/;
  const notification = /(?:^|[-_\s])(?:toast|notification|snackbar)(?:$|[-_\s])/;
  for (const el of visible) {
    const semantic = el.matches('dialog[open], [role="dialog"], [role="alertdialog"], [aria-modal="true"], [popover]');
    const named = hint.test(cls(el));
    const r = R(el);
    const parent = el.parentElement;
    const parentRect = parent && R(parent);
    const fixedWrapper = parent && style(parent).position === "fixed" && parentRect.w >= vw * 0.85 && parentRect.h >= vh * 0.7;
    const centered = Math.abs(r.x - scrollX + r.w / 2 - vw / 2) < vw * 0.2
      && Math.abs(r.y - scrollY + r.h / 2 - vh / 2) < vh * 0.32;
    const colored = hasSurface(style(el));
    if (!semantic && !named && !fixedWrapper) continue;
    if (r.w < 88 || r.h < 38 || r.x + r.w <= scrollX || r.x >= scrollX + vw
        || r.y + r.h <= scrollY || r.y >= scrollY + vh) continue;
    if (!semantic && (r.w * r.h >= 0.85 * vw * vh || inRegion(el, "nav", "toolbar", "footer")
        || r.w > vw * 0.8 && r.h < vh * 0.23
        || [el, parent, parent?.parentElement].some(e => e && notification.test(cls(e))))) continue;
    if (!semantic && !named && (!centered || !colored || r.h < 85)) continue;
    let floating = el;
    while (floating && floating !== body && !["absolute", "fixed"].includes(style(floating).position)) {
      floating = floating.parentElement;
    }
    if (!semantic && (!floating || floating === body || txt(el).length < 8)) continue;
    const score = (semantic ? 100 : 0) + (named ? 9 : 0) + (colored ? 12 : 0)
      + (fixedWrapper ? 5 : 0) + Math.sqrt(r.w * r.h) / 45;
    candidates.push({el, score});
  }
  for (const item of pickNonNested(candidates, Infinity)) add("dialog", item.el);
}

function sharesArea(a, b) {
  const w = Math.min(a.x + a.w, b.x + b.w) - Math.max(a.x, b.x);
  const h = Math.min(a.y + a.h, b.y + b.h) - Math.max(a.y, b.y);
  return w > 0 && h > 0 && w * h >= b.w * b.h * 0.5;
}

function shownImage(el) {
  if (el.localName === "use") return el.getAttribute("href") || el.getAttribute("xlink:href") || "";
  if (!el.matches("img, video, input[type=image]")) return "";
  return el.matches("video") ? el.poster : el.currentSrc || el.src || "";
}

// Some sites use a full-size image behind a separately positioned sibling.
function isBackdrop(el, rect) {
  for (let layer = el; layer.parentElement && layer.parentElement !== body; layer = layer.parentElement) {
    if (!inside(rect, R(layer))) break;
    for (const other of layer.parentElement.children) {
      if (other === layer || !V(other)) continue;
      const r = R(other);
      if (r.w < 100 || r.h < 25 || !sharesArea(rect, r)) continue;
      if (blocks.some(b => b.kind === "panel" && other.contains(b.el))
          || (["absolute", "fixed", "sticky"].includes(style(other).position) && (txt(other) || hasSurface(style(other))))) {
        return true;
      }
    }
  }
  return false;
}

function visiblePseudo(el, part) {
  // Firefox can expose the UA fallback style for an image's alt text even
  // when the image loaded. The replaced image does not paint that pseudo box.
  if (el.localName === "img") return null;
  const css = el.ownerDocument.defaultView.getComputedStyle(el, part);
  return ["none", "normal"].includes(css.content) || css.display === "none" || css.visibility !== "visible"
    || Number(css.opacity) === 0 ? null : css;
}

const shortenStyle = value => value?.replace(/url\(["']?data:[^)]*\)/gi, "url(data:…)").slice(0, 1000);
const assetReference = value => value.startsWith("data:") ? "data:…" : value.slice(0, 2000);
function backgroundStyle(css) {
  if (!css || css.backgroundImage.split(",").every(part => part.trim() === "none")) return null;
  return {
    "background-image": shortenStyle(css.backgroundImage),
    "background-size": css.backgroundSize,
    "background-position": css.backgroundPosition,
    "background-repeat": css.backgroundRepeat,
    "background-attachment": css.backgroundAttachment,
  };
}

{
  for (const el of [doc, body, ...visible]) {
    const rect = el === doc ? {x: 0, y: 0, w: PW, h: PH} : R(el);
    if (rect.w < 0.38 * vw || rect.h < 100) continue;
    const css = style(el), asset = shownImage(el);
    const parts = [["", css], ["::before", visiblePseudo(el, "::before")], ["::after", visiblePseudo(el, "::after")]];
    for (const [pseudo, part] of parts) {
      const appearance = backgroundStyle(part);
      if (appearance) add("background", el, {rect, pseudo, appearance});
    }
    if (asset && el.matches("img") && rect.w >= vw * 0.48) {
      const kind = isBackdrop(el, rect) ? "background" : "image";
      add(kind, el, {rect, asset: assetReference(asset),
        appearance: {"object-fit": css.objectFit, "object-position": css.objectPosition}});
    }
  }
}

// Explicit promotion hints or matching campaign assets are needed to label an ad.
{
  const adApis = new Set(apis.filter(a => a.adlike).map(a => String(a.id)));
  const candidates = [];
  for (const el of visible) {
    const r = R(el);
    if (r.w < 120 || r.h < 40 || r.h > 800 || r.w * r.h > 0.4 * PW * PH
        || el.closest(navLandmark + ', ' + footerLandmark) || inRegion(el, "nav", "footer", "toolbar", "tabs", "table")) continue;
    const named = /(?:^|[-_\s])(?:ads?|advert(?:isement|ising)?|promo(?:tion)?|sponsored)(?:$|[-_\s])|广告|推广/.test(
      cls(el) + " " + (el.getAttribute("aria-label") || "")
    );
    const media = el.matches("img, video") || el.querySelector("img, video") || backgroundStyle(style(el));
    if (!media && (!named || !txt(el))) continue;
    const hits = adApis.size && media ? Object.entries(apiHits(el)).filter(([id]) => adApis.has(id))
      .reduce((total, [, hit]) => total + hit.hits, 0) : 0;
    if (named || hits >= 2) candidates.push({el, score: (named ? 10 : 0) + hits - r.w * r.h / 1e6});
  }
  for (const {el} of pickNonNested(candidates, 5)) add("ad", el);
}

// Use groups of visible paragraphs so a short document preview is also recognized.
let detailEl = null;
{
  const prose = new Map();
  const paragraphs = [];
  const paragraphContainers = new Set();
  const skip = navLandmark + ', ' + footerLandmark + ', ' + tableSelector + ', form, button, [role="directory"]';
  for (const el of visible) {
    if (el.closest(skip) || inRegion(el, "nav", "footer", "toolbar", "dialog", "panel", "tabs")) continue;
    if (!el.matches("p, blockquote, pre, div") || [...el.children].some(child =>
      V(child) && !style(child).display.startsWith("inline") && txt(child).length >= 20)) continue;
    const text = txt(el);
    const sentence = /[。！？；]|[.!?;](?:\s|$)/.test(text) || (text.match(/[，,]/g) || []).length >= 2;
    if (text.length < 32 || (!sentence && !(el.matches("p, blockquote") && text.length >= 65))) continue;
    const linkText = [...el.querySelectorAll("a[href]")].reduce((n, link) => n + txt(link).length, 0);
    if (linkText > text.length / 2) continue;
    paragraphs.push(el);
    for (let ancestor = el; ancestor && ancestor !== body; ancestor = ancestor.parentElement) {
      if (ancestor !== el) paragraphContainers.add(ancestor);
      const value = prose.get(ancestor) || {length: 0, paragraphs: 0};
      value.length += text.length;
      value.paragraphs++;
      prose.set(ancestor, value);
    }
  }
  let bestScore = 0;
  for (const [el, evidence] of prose) {
    if (!el.matches('div, article, main, section, figcaption, [role="article"], [role="caption"]') || !V(el)) continue;
    const semantic = el.matches('article, [role="article"]');
    const rect = R(el), length = txt(el).length;
    const share = evidence.length / Math.max(length, 1);
    if (rect.w < Math.min(vw * 0.6, 280) || rect.h < 45 || share < 0.48
        || evidence.length < (semantic ? 55 : 110) || evidence.paragraphs < (semantic ? 1 : 2)
        || blocks.some(b => ["nav", "footer"].includes(b.kind) && el.contains(b.el))) continue;
    const score = Math.sqrt(evidence.length) * Math.min(share, 1) + (semantic ? 8 : 0);
    if (score > bestScore || (score === bestScore && detailEl?.contains(el))) {
      bestScore = score;
      detailEl = el;
    }
  }
  if (detailEl) {
    const container = R(detailEl);
    const proseBounds = boundsOf(paragraphs.filter(el => detailEl.contains(el) && !paragraphContainers.has(el)));
    const rect = inside(container, proseBounds) ? container : proseBounds;
    const caption = detailEl.matches('figcaption, [role="caption"]')
      || /(?:^|[-_\s])caption(?:$|[-_\s])/.test(cls(detailEl));
    add(caption ? "caption" : "detail", detailEl, {rect, text_len: txt(detailEl).length});
  }
}

function boundsOf(items) {
  let left = Infinity, top = Infinity, right = -Infinity, bottom = -Infinity;
  for (const item of items) {
    const r = R(item);
    left = Math.min(left, r.x);
    top = Math.min(top, r.y);
    right = Math.max(right, r.x + r.w);
    bottom = Math.max(bottom, r.y + r.h);
  }
  return {x: left, y: top, w: right - left, h: bottom - top};
}

// Exclude loading skeletons before measuring how many siblings are populated.
{
  const candidates = [];
  const loading = /(?:^|[-_\s])(?:skeleton|shimmer|placeholder|loading)(?:$|[-_\s])/i;
  for (const el of visible) {
    if (el.childElementCount < 4) continue;
    const r = R(el);
    if (r.w < 200 || (r.y < 160 && r.h < 110)) continue;
    if (el.closest(navLandmark + ', ' + footerLandmark + ', ' + tableSelector)
        || inRegion(el, "nav", "footer", "toolbar", "panel", "tabs", "table")
        || blocks.some(b => b.kind === "table" && el.contains(b.el))) continue;
    if (detailEl && (detailEl === el || detailEl.contains(el) || el.contains(detailEl))) continue;
    const byTag = new Map();
    for (const kid of el.children) {
      if (!V(kid)) continue;
      const label = txt(kid) || kid.getAttribute("aria-label") || kid.getAttribute("title") || "";
      if (label.length < 6 && (loading.test(cls(kid)) || kid.matches('[aria-busy="true"], [role="progressbar"]')
          || kid.querySelector('[class*="skeleton"], [class*="shimmer"], [aria-busy="true"]'))) continue;
      if (!byTag.has(kid.tagName)) byTag.set(kid.tagName, []);
      byTag.get(kid.tagName).push({kid, label});
    }
    for (const group of byTag.values()) {
      if (group.length < 4) continue;
      const rows = group.filter(({kid, label}) => label.length >= 6 && (action(kid) || kid.querySelector(control)));
      if (rows.length < 4 || rows.length < 0.6 * group.length) continue;
      const score = rows.reduce((sum, row) => sum + Math.min(row.label.length, 60), 0);
      const mediaCount = rows.filter(({kid}) => kid.querySelector("img, picture, video")).length;
      const items = rows.map(({kid}) => kid);
      candidates.push({el, score, rect: boundsOf(items), item_count: rows.length,
        first_item: rows[0].label.slice(0, 60), kind: mediaCount >= 0.6 * rows.length ? "cards" : "list"});
    }
  }
  for (const item of pickNonNested(candidates, Infinity)) {
    add(item.kind, item.el, {rect: item.rect, item_count: item.item_count, first_item: item.first_item});
  }
}

function elementAppearance(el, css, asset) {
  const appearance = {
    display: css.display, position: css.position, color: css.color,
    "font-size": css.fontSize, "font-family": css.fontFamily,
    "background-color": css.backgroundColor, ...backgroundStyle(css),
  };
  for (const side of ["top", "right", "bottom", "left"]) {
    if (parseFloat(css.getPropertyValue("border-" + side + "-width"))) {
      appearance["border-" + side] = css.getPropertyValue("border-" + side);
    }
  }
  if (css.borderRadius !== "0px") appearance["border-radius"] = css.borderRadius;
  if (css.boxShadow !== "none") appearance["box-shadow"] = css.boxShadow;
  if (css.maskImage && css.maskImage !== "none") {
    appearance["mask-image"] = shortenStyle(css.maskImage);
    appearance["mask-size"] = css.maskSize;
    appearance["mask-position"] = css.maskPosition;
  }
  if (css.opacity !== "1") appearance.opacity = css.opacity;
  if (css.zIndex !== "auto") appearance["z-index"] = css.zIndex;
  if (asset && el.matches("img, video, input[type=image]")) {
    appearance["object-fit"] = css.objectFit;
    appearance["object-position"] = css.objectPosition;
  }
  if (el.namespaceURI === "http://www.w3.org/2000/svg") {
    appearance.fill = shortenStyle(css.fill);
    appearance.stroke = shortenStyle(css.stroke);
    if (css.stroke !== "none") appearance["stroke-width"] = css.strokeWidth;
  }
  return appearance;
}

const svgNamespace = "http://www.w3.org/2000/svg";
const svgShapes = new Set(["path", "line", "rect", "circle", "ellipse", "polygon", "polyline", "use", "text"]);
function graphicsBounds(el, box, css) {
  if (el.namespaceURI !== svgNamespace || !svgShapes.has(el.localName) || css.stroke === "none"
      || box.width > 0 && box.height > 0
      || el.closest("defs, symbol, clipPath, mask, marker, pattern")) return box;
  const matrix = el.getScreenCTM?.();
  const stroke = parseFloat(css.strokeWidth);
  if (!matrix || !stroke) return box;
  const half = stroke / 2;
  const scale = css.vectorEffect === "non-scaling-stroke";
  const x = box.width > 0 ? 0 : half * (scale ? 1 : Math.hypot(matrix.a, matrix.c));
  const y = box.height > 0 ? 0 : half * (scale ? 1 : Math.hypot(matrix.b, matrix.d));
  return {left: box.left - x, right: box.right + x, top: box.top - y, bottom: box.bottom + y};
}

function visualLabel(el, css, rect) {
  if (!rect) return "";
  const small = Math.max(rect[2], rect[3]) <= 96;
  if (el.matches("canvas, video")) return el.tagName === "CANVAS" ? "画布" : "视频";
  if (el.matches("iframe")) return "嵌入页面";
  if (el.matches("hr, line") || Math.min(rect[2], rect[3]) <= 2) return "线条";
  if (el.namespaceURI === svgNamespace) return small ? "图标" : "SVG 图形";
  if (el.matches('img, input[type="image"], [role="img"]')) return small ? "图标" : "图片";
  if (small && (css.maskImage && css.maskImage !== "none" || css.backgroundImage.includes("url(")
      || /(?:^|[-_\s])(?:icon|glyph|iconfont)(?:$|[-_\s])/.test(cls(el)))) return "图标";
  return "";
}

function cssPixels(value) {
  return /^-?(?:\d+(?:\.\d*)?|\.\d+)px$/.test(value) ? parseFloat(value) : null;
}

function cssOffset(value, length) {
  return value?.endsWith("%") ? parseFloat(value) * length / 100 : cssPixels(value);
}

// Include the boxes for every laid-out element, even outside classified regions.
function elementTree() {
  const nodes = [], ids = new Map();
  const measure = document.createElement("canvas").getContext("2d");
  const htmlEscape = s => s.replace(/[&<>"]/g, ch => ({"&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;"}[ch]));
  const voidTags = new Set("area base br col embed hr img input link meta param source track wbr".split(" "));
  const clipRect = (r, clip) => {
    if (!clip) return r;
    return {left: Math.max(r.left, clip.left), top: Math.max(r.top, clip.top),
      right: Math.min(r.right, clip.right), bottom: Math.min(r.bottom, clip.bottom)};
  };
  const toRect = (r, context) => clipRect({
    left: context.x + r.left * context.scaleX, top: context.y + r.top * context.scaleY,
    right: context.x + r.right * context.scaleX, bottom: context.y + r.bottom * context.scaleY,
  }, context.clip);
  // Client sizes use CSS pixels. DOMRects include transforms on the frame and its ancestors.
  function contentBounds(el, rect, context) {
    const scaleX = context.scaleX * (el.offsetWidth ? rect.width / el.offsetWidth : 1);
    const scaleY = context.scaleY * (el.offsetHeight ? rect.height / el.offsetHeight : 1);
    const left = context.x + rect.left * context.scaleX + el.clientLeft * scaleX;
    const top = context.y + rect.top * context.scaleY + el.clientTop * scaleY;
    return {left, top, right: left + el.clientWidth * scaleX, bottom: top + el.clientHeight * scaleY, scaleX, scaleY};
  }
  function rectArray(r) {
    if (r.right <= r.left || r.bottom <= r.top) return null;
    const x = Math.floor(r.left), y = Math.floor(r.top);
    return [x, y, Math.ceil(r.right) - x, Math.ceil(r.bottom) - y];
  }

  // A text node can paint several independent runs, for example across wrapped lines.
  function textRuns(el, context) {
    if (SKIPT.has(el.tagName)) return [];
    const result = [];
    const range = el.ownerDocument.createRange();
    for (const textNode of el.childNodes) {
      if (textNode.nodeType !== 3 || !textNode.data.trim()) continue;
      const text = textNode.data;
      const limit = text.trimEnd().length;
      let start = text.search(/\S/u);
      const boxesFor = (from, to) => {
        range.setStart(textNode, from);
        range.setEnd(textNode, to);
        return [...range.getClientRects()].filter(box => box.width > 0 && box.height > 0);
      };
      const addRun = (from, to, boxes) => {
        const content = text.slice(from, to).trim();
        if (!content) return;
        for (const box of boxes) {
          const rect = rectArray(toRect(box, context));
          if (rect) result.push({text: content, rect, measurement: "range"});
        }
      };
      // Most labels fit in one box. For wrapped text search for the end of each
      // run with short ranges, without measuring every character of the page.
      const whole = boxesFor(start, limit);
      if (whole.length <= 1) {
        addRun(start, limit, whole);
        continue;
      }
      while (start < limit) {
        while (start < limit && /\s/u.test(text[start])) start++;
        if (start === limit) break;
        let good = start, step = 24, stop = Math.min(start + step, limit);
        while (boxesFor(start, stop).length <= 1) {
          good = stop;
          if (stop === limit) break;
          step *= 2;
          stop = Math.min(start + step, limit);
        }
        while (good + 1 < stop) {
          const mid = Math.floor((good + stop) / 2);
          if (boxesFor(start, mid).length <= 1) good = mid;
          else stop = mid;
        }
        let end = good > start ? good : stop;
        // Keep a UTF-16 pair together even if the boundary was probed mid-pair.
        if (/[\uDC00-\uDFFF]/.test(text[end] || "")) {
          end = end - 1 > start ? end - 1 : end + 1;
        }
        const contentEnd = start + text.slice(start, end).trimEnd().length;
        if (contentEnd > start) addRun(start, contentEnd, boxesFor(start, contentEnd));
        start = end;
      }
    }
    return result;
  }

  function nativeLabel(el) {
    if (el.tagName === "IMG" && el.complete && !el.naturalWidth) return el.alt;
    if (el.matches('input[type="submit"], input[type="button"], input[type="reset"]')) return el.value;
    if (el.tagName === "SELECT" && !el.multiple) return el.selectedOptions[0]?.label || "";
    if (el.matches('input[placeholder], textarea[placeholder]') && !el.value) return el.placeholder;
    return "";
  }

  // Generated content cannot be measured with a DOM Range. Use its computed
  // box, or its font metrics and the host's layout for an inline glyph.
  function generatedPart(el, part, css, box, context, text) {
    const content = css.content.startsWith('"') ? css.content.slice(1, -1) : "";
    const edges = (property, a, b, suffix = "") =>
      (cssPixels(css.getPropertyValue(property + "-" + a + suffix)) || 0)
        + (cssPixels(css.getPropertyValue(property + "-" + b + suffix)) || 0);
    const width = cssPixels(css.width), height = cssPixels(css.height);
    const borderX = edges("border", "left", "right", "-width");
    const borderY = edges("border", "top", "bottom", "-width");
    const graphic = css.backgroundImage !== "none" || css.maskImage !== "none" || css.content.startsWith("url(");
    if (!content && !graphic && !hasSurface(css) && !borderX && !borderY && css.boxShadow === "none") return null;
    measure.font = [css.fontStyle, css.fontWeight, css.fontSize, css.fontFamily].join(" ");
    const fontHeight = cssPixels(css.lineHeight) || parseFloat(css.fontSize) || 16;
    const widthWithEdges = (width ?? (content ? measure.measureText(content).width : box.width))
      + (css.boxSizing === "border-box" ? 0 : borderX + edges("padding", "left", "right"));
    const heightWithEdges = (height ?? (content ? fontHeight : box.height))
      + (css.boxSizing === "border-box" ? 0 : borderY + edges("padding", "top", "bottom"));
    const host = style(el);
    let x = box.left + (parseFloat(host.paddingLeft) || 0);
    let y = box.top + Math.max(0, (box.height - heightWithEdges) / 2);
    if (["absolute", "fixed"].includes(css.position)) {
      let parent = el;
      while (parent.parentElement && style(parent).position === "static" && style(parent).transform === "none") parent = parent.parentElement;
      const view = el.ownerDocument.defaultView;
      const containing = css.position === "fixed" && style(parent).transform === "none"
        ? {left: 0, top: 0, right: view.innerWidth, bottom: view.innerHeight} : parent.getBoundingClientRect();
      const width = containing.right - containing.left, height = containing.bottom - containing.top;
      const left = cssOffset(css.left, width), right = cssOffset(css.right, width);
      const top = cssOffset(css.top, height), bottom = cssOffset(css.bottom, height);
      if (left !== null) x = containing.left + left;
      else if (right !== null) x = containing.right - right - widthWithEdges;
      if (top !== null) y = containing.top + top;
      else if (bottom !== null) y = containing.bottom - bottom - heightWithEdges;
    } else if (text.length) {
      const edge = (part === "::after" ? text.at(-1) : text[0]).rect;
      const atStart = (part === "::before") === (host.direction !== "rtl");
      const margin = parseFloat(atStart ? css.marginRight : css.marginLeft) || 0;
      x = (edge[0] - context.x) / context.scaleX
        + (atStart ? -widthWithEdges - margin : edge[2] / context.scaleX + margin);
      y = (edge[1] - context.y + edge[3] / 2) / context.scaleY - heightWithEdges / 2;
    }
    let geometry = {left: x, top: y, right: x + widthWithEdges, bottom: y + heightWithEdges};
    if (css.transform !== "none") {
      const matrix = new el.ownerDocument.defaultView.DOMMatrixReadOnly(css.transform);
      const [originX, originY] = css.transformOrigin.split(" ");
      const ox = cssOffset(originX, widthWithEdges) ?? widthWithEdges / 2;
      const oy = cssOffset(originY, heightWithEdges) ?? heightWithEdges / 2;
      const corners = [[0, 0], [widthWithEdges, 0], [0, heightWithEdges], [widthWithEdges, heightWithEdges]]
        .map(([left, top]) => matrix.transformPoint({x:left - ox, y:top - oy}));
      const xs = corners.map(c => x + ox + c.x / (c.w || 1));
      const ys = corners.map(c => y + oy + c.y / (c.w || 1));
      geometry = {left:Math.min(...xs), top:Math.min(...ys), right:Math.max(...xs), bottom:Math.max(...ys)};
    }
    const rect = rectArray(toRect(geometry, context));
    const glyph = Boolean(content) && !/[\p{Letter}\p{Number}]/u.test(content) && Array.from(content).length <= 2;
    return {part, rect, content, measurement: "estimated", kind: graphic || glyph ? "图标" : content ? "生成文字" : "装饰",
      style: {content: shortenStyle(css.content), ...elementAppearance(el, css, "")}};
  }

  function listMarker(el, css, box, context, text) {
    if (css.display !== "list-item" || (css.listStyleType === "none" && css.listStyleImage === "none")) return null;
    const marker = el.ownerDocument.defaultView.getComputedStyle(el, "::marker");
    if (marker.content === "none" || marker.content === '""') return null;
    const font = parseFloat(marker.fontSize) || parseFloat(css.fontSize) || 16;
    const size = Math.min(font, Math.max(1, box.height));
    const leading = css.direction === "rtl" ? box.right : box.left;
    const inside = css.listStylePosition === "inside";
    const x = css.direction === "rtl" ? leading + (inside ? -size : 1) : leading + (inside ? 0 : -size - 1);
    const y = text.length ? (text[0].rect[1] - context.y) / context.scaleY : box.top;
    const rect = rectArray(toRect({left:x, top:y, right:x + size, bottom:y + size}, context));
    return {kind:"列表标记", part:"::marker", rect, measurement:"estimated",
      style:{content:shortenStyle(marker.content), color:marker.color, "font-size":marker.fontSize,
        "list-style-type":css.listStyleType, "list-style-image":shortenStyle(css.listStyleImage)}};
  }

  function visit(el, parent, nth, context, boundary = "") {
    const index = nodes.length;
    ids.set(el, index);
    const tag = el.localName;
    const r = el.getBoundingClientRect();
    const css = style(el);
    const definition = el.namespaceURI === svgNamespace && el.matches("defs, symbol, clipPath, mask, marker, pattern");
    const painted = context.painted && !definition && css.display !== "none" && Number(css.opacity) !== 0;
    const root = el === doc;
    const rect = painted && css.visibility === "visible"
      ? root ? [0, 0, PW, PH] : rectArray(toRect(graphicsBounds(el, r, css), context))
      : null;
    const boxes = rect && !root ? [...el.getClientRects()] : [];
    const fragments = boxes.length > 1 ? boxes.map(box => rectArray(toRect(box, context))).filter(Boolean) : null;
    const asset = rect ? shownImage(el) : "";
    const z = Number(css.zIndex);
    const position = css.position;
    const stacking = position !== "static" || (css.zIndex !== "auto" && el.parentElement
      && /flex|grid/.test(style(el.parentElement).display)) || css.transform !== "none" || css.isolation === "isolate"
      || Number(css.opacity) < 1;
    const text = SKIPT.has(el.tagName) ? "" : [...el.childNodes].filter(n => n.nodeType === 3)
      .map(n => n.nodeValue).join(" ").replace(/\s+/g, " ").trim();
    const label = text || el.getAttribute("aria-label") || el.getAttribute("alt") || el.getAttribute("title")
      || el.getAttribute("placeholder") || "";
    const attrs = [...el.attributes].map(({name, value}) => {
      if (name === "value" && el.matches('input[type="hidden"], input[type="password"]')) value = "[已隐去]";
      if (value.length > 200) value = value.slice(0, 200) + "…";
      return " " + name + '="' + htmlEscape(value) + '"';
    }).join("");
    let childrenClip = context.clip;
    if (el !== el.ownerDocument.documentElement && el !== el.ownerDocument.body) {
      const clipX = /^(hidden|clip|auto|scroll)$/.test(css.overflowX);
      const clipY = /^(hidden|clip|auto|scroll)$/.test(css.overflowY);
      if (clipX || clipY) {
        const bounds = contentBounds(el, r, context);
        childrenClip = clipRect({left: clipX ? bounds.left : -Infinity, right: clipX ? bounds.right : Infinity,
          top: clipY ? bounds.top : -Infinity, bottom: clipY ? bounds.bottom : Infinity}, context.clip);
      }
    }
    const childContext = {...context, clip: childrenClip, painted};
    const visibleText = painted && css.visibility === "visible" ? textRuns(el, childContext) : [];
    if (rect && !visibleText.length) {
      const label = nativeLabel(el);
      if (label) visibleText.push({text: label, rect, measurement: "control"});
    }
    const decorations = [];
    if (rect) {
      for (const part of ["::before", "::after"]) {
        const pseudo = visiblePseudo(el, part);
        const decoration = pseudo && generatedPart(el, part, pseudo, r, context, visibleText);
        if (decoration) decorations.push(decoration);
      }
      const marker = listMarker(el, css, r, context, visibleText);
      if (marker) decorations.push(marker);
    }
    const content = htmlEscape(text.slice(0, 500) + (text.length > 500 || el.children.length ? "…" : ""));
    nodes.push({
      parent, nth, boundary, tag, id: el.id, label: label.slice(0, 140), text, rect,
      style: rect || visibleText.length ? elementAppearance(el, css, asset) : null,
      kind: visualLabel(el, css, rect),
      ...(fragments?.length && {fragments}),
      ...(el.matches('input[type="checkbox"],input[type="radio"]') && {checked:el.checked}),
      ...(visibleText.length && {text_fragments: visibleText}),
      ...(stacking && {layer: Number.isFinite(z) ? z : 0}),
      ...(asset && {asset: assetReference(asset)}),
      ...(decorations.length && {decorations}),
      html: "<" + tag + attrs + ">" + (voidTags.has(tag) ? "" : content + "</" + tag + ">"),
    });
    visitChildren(el.children, index, childContext);
    if (el.shadowRoot) visitChildren(el.shadowRoot.children, index, childContext, "shadow");
    if (tag === "iframe" && rect) {
      const child = el.contentDocument?.documentElement;
      if (!child) {
        nodes[index].frame_unavailable = true;
        return;
      }
      const bounds = contentBounds(el, r, context);
      const {scaleX, scaleY} = bounds;
      const x = bounds.left + parseFloat(css.paddingLeft) * scaleX;
      const y = bounds.top + parseFloat(css.paddingTop) * scaleY;
      const clip = clipRect({left:x, top:y, right:bounds.right - parseFloat(css.paddingRight) * scaleX,
        bottom:bounds.bottom - parseFloat(css.paddingBottom) * scaleY}, context.clip);
      visit(child, index, 1, {x, y, scaleX, scaleY, clip, painted}, "frame");
    }
  }

  function visitChildren(children, parent, context, boundary = "") {
    const counts = new Map();
    for (const child of children) {
      const nth = (counts.get(child.localName) || 0) + 1;
      counts.set(child.localName, nth);
      visit(child, parent, nth, context, boundary);
    }
  }

  visit(doc, null, 1, {x: scrollX, y: scrollY, scaleX: 1, scaleY: 1, clip: null, painted: true});
  return {nodes, ids};
}

const {nodes, ids} = elementTree();
return {
  url: location.href, title: document.title, page_w: PW, page_h: PH, viewport_w: vw, viewport_h: vh,
  text_len: txt(body).length, elements: nodes, document_html: doc.outerHTML,
  blocks: blocks.map(b=>{ const e=b.el; const o=Object.assign({}, b); delete o.el;
    const visual = ["background", "image"].includes(b.kind);
    const ownClasses = (typeof e.className === "string" ? e.className : "").trim().split(/\s+/).filter(okIdent);
    return Object.assign(o, {selector: sel(e) + (b.pseudo || ""), element: ids.get(e), tag: e.tagName.toLowerCase(), rect: b.rect || R(e),
      html: visual ? nodes[ids.get(e)].html : e.outerHTML.slice(0, 9000), text: visual ? "" : txt(e).slice(0, 600), innertext_gap: !!e.__scInnerTextGap, term_count: term? txt(e).split(term).length-1 : 0, count_hint: (txt(e).slice(0,400).match(/共\s*[\d,]+\s*(篇|条|项|个结果)|[\d,]+\s*results/i)||[''])[0],
      text_samples: visual ? [] : samples(e), classes: visual ? ownClasses : subtreeClasses(e), own_classes: ownClasses,
      ids: visual ? [e.id].filter(okIdent) : subtreeIds(e), links: visual ? 0 : links(e),
      imgs: [...e.querySelectorAll('img')].map(i=>i.currentSrc||i.src).filter(Boolean).slice(0,10),
      img_count: visual ? Number(Boolean(b.asset)) : e.querySelectorAll('img').length, api_hits: visual ? {} : apiHits(e)}); })
};
