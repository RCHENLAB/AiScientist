// Numbered boxes for the user-guide screenshots (docs/user_guide/), drawn over the real page.
//
// Injected into the console page by capture_helpers.js; nothing in the app changes, and a reload
// removes it all. __mark(target, label, opts) boxes an element and puts a number badge beside it;
// __clearMarks() removes them; __redact(pairs) swaps real identifiers for the guide's example ones in
// the visible text; __userView(account) hides what only admins and dataset maintainers see.
// A target is a CSS selector, or 'selector::text' for the first visible match containing the text.
// Badge position (opts.side): beside the box on the left (default; right when there is no room),
// 'right', 'above', 'below', or 'corner'; opts.y = 'top' aligns it with the top of a tall box.
window.__q = function (t) {
  const i = t.indexOf('::');
  if (i < 0) return document.querySelector(t);
  const sel = t.slice(0, i), txt = t.slice(i + 2);
  return [...document.querySelectorAll(sel)].find(e => e.offsetParent !== null && (e.textContent || '').includes(txt)) || null;
};
window.__rect = function (t, m) {
  const e = window.__q(t); if (!e) return null; const r = e.getBoundingClientRect(); m = m || 0;
  return { x: Math.max(0, r.left - m), y: Math.max(0, r.top - m), width: r.width + 2 * m, height: r.height + 2 * m };
};
window.__mark = function (target, label, opts) {
  opts = opts || {};
  const el = typeof target === 'string' ? window.__q(target) : target;
  if (!el) throw new Error('mark: no element for ' + target);
  // Under a root CSS zoom, rects come back in zoomed pixels while the overlay's own lengths are zoomed again.
  const z = parseFloat(getComputedStyle(document.documentElement).zoom) || 1;
  const rr = el.getBoundingClientRect();
  const r = { left: rr.left / z, top: rr.top / z, right: rr.right / z, bottom: rr.bottom / z, width: rr.width / z, height: rr.height / z };
  const vw = innerWidth / z, vh = innerHeight / z;
  const pad = opts.pad == null ? 4 : opts.pad;
  let layer = document.getElementById('__marks');
  if (!layer) {
    layer = document.createElement('div');
    layer.id = '__marks';
    layer.style.cssText = 'position:fixed;inset:0;pointer-events:none;z-index:2147483647';
    document.body.appendChild(layer);
  }
  const box = document.createElement('div');
  box.style.cssText = [
    'position:fixed', 'box-sizing:border-box',
    'left:' + (r.left - pad) + 'px', 'top:' + (r.top - pad) + 'px',
    'width:' + (r.width + 2 * pad) + 'px', 'height:' + (r.height + 2 * pad) + 'px',
    'border:3px solid #1f6feb', 'border-radius:' + (opts.radius == null ? 8 : opts.radius) + 'px',
    'box-shadow:0 0 0 3px rgba(31,111,235,.18)'
  ].join(';');
  layer.appendChild(box);
  if (label != null && label !== '') {
    const b = document.createElement('div');
    // Default: the badge sits outside the box, left of it and vertically centred, so it hides no label;
    // it moves to the right when there is no room on the left. 'corner' puts it on the top-left corner.
    const side = opts.side || 'out';
    const size = 26, gap = 6;
    let x, y = r.top + r.height / 2 - size / 2;
    if (side === 'corner') { x = r.left - pad - size / 2; y = r.top - pad - size / 2; }
    else if (side === 'right' || r.left - pad - gap - size < 2) x = r.right + pad + gap;
    else x = r.left - pad - gap - size;
    if (opts.y === 'top') y = Math.max(r.top, 0) + 10;
    if (side === 'above') { x = r.left + r.width / 2 - size / 2; y = r.top - pad - gap - size; }
    if (side === 'below') { x = r.left + r.width / 2 - size / 2; y = r.bottom + pad + gap; }
    x = Math.max(2, Math.min(vw - size - 2, x));
    y = Math.max(2, Math.min(vh - size - 2, y));
    b.textContent = label;
    b.style.cssText = [
      'position:fixed', 'left:' + x + 'px', 'top:' + y + 'px',
      'width:' + size + 'px', 'height:' + size + 'px', 'border-radius:50%',
      'background:#1f6feb', 'color:#fff', 'font:700 14px/26px -apple-system,Helvetica,Arial,sans-serif',
      'text-align:center', 'box-shadow:0 1px 4px rgba(0,0,0,.35)'
    ].join(';');
    layer.appendChild(b);
  }
  return { x: r.left, y: r.top, w: r.width, h: r.height };
};
window.__clearMarks = function () {
  const l = document.getElementById('__marks');
  if (l) l.remove();
};
// Replace real identifiers with the guide's example ones, in visible text and inputs. The last four
// characters of a saved API key, which the key dialog shows, are always masked.
window.__redact = function (pairs) {
  pairs = (pairs || []).concat([[/key …\S{4}/g, 'key …abcd']]);
  const w = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  let n, hits = 0;
  while ((n = w.nextNode())) {
    let t = n.nodeValue, t0 = t;
    for (const [a, b] of pairs) t = a instanceof RegExp ? t.replace(a, b) : t.split(a).join(b);
    if (t !== t0) { n.nodeValue = t; hits++; }
  }
  for (const el of document.querySelectorAll('input')) {
    for (const [a, b] of pairs) if (typeof a === 'string' && el.value && el.value.includes(a)) { el.value = el.value.split(a).join(b); hits++; }
  }
  return hits;
};
// What a regular (non-admin, non-maintainer) account sees: the app renders these only for admins and
// dataset maintainers, so they are hidden for the guide's captures.
window.__userView = function (account) {
  const hide = (el) => { el.style.setProperty('display', 'none', 'important'); };
  document.querySelectorAll('.admin-only, [data-shared-withdraw], [data-shared-panel="publish"], #clusterAddBtn').forEach(hide);
  document.querySelectorAll('#clusterModal [data-act]').forEach(hide);
  const chip = document.getElementById('userChip');
  if (!account) return;
  // the capturing account is an admin one: show the guide's example account instead
  if (chip && chip.textContent.trim()) chip.textContent = account;
  document.querySelectorAll('.account-id strong').forEach((e) => { e.textContent = account; });
  document.querySelectorAll('.account-avatar').forEach((e) => { e.textContent = account.slice(0, 1).toUpperCase(); });
  document.querySelectorAll('.account-id .role-chip').forEach((e) => { e.textContent = 'user'; });
};
