"""Browser-side candidate extraction for Tier-1 grounding.

One ``page.evaluate`` call enumerates the elements that could satisfy an
interaction of a given *kind*, tags each with ``data-qa-cand=N`` so Python can
re-locate it, and returns the accessibility-relevant features the scorer
needs. Nothing here knows about any particular page, journey or mutation.
"""
from __future__ import annotations

CANDIDATES_JS = r"""
(kind) => {
  document.querySelectorAll('[data-qa-cand]').forEach(e => e.removeAttribute('data-qa-cand'));
  document.querySelectorAll('[data-qa-reveal]').forEach(e => e.removeAttribute('data-qa-reveal'));
  const SELECTORS = {
    click: 'button, a[href], input[type=submit], input[type=button], input[type=reset], summary, [role=button], [role=link], [role=tab], [role=menuitem]',
    fill: 'input:not([type=hidden]):not([type=submit]):not([type=button]):not([type=reset]):not([type=checkbox]):not([type=radio]), textarea, [contenteditable=true], [role=textbox], [role=spinbutton]',
    select: 'select, [role=combobox], [role=listbox]',
    read: '[id], [data-testid], [data-field], [aria-label], output, [role=status], [role=alert], td, dd, h1, h2, h3',
  };
  const SKIP_READ = new Set(['HTML','BODY','MAIN','HEADER','NAV','FORM','TABLE','TBODY','THEAD','TR','SCRIPT','STYLE','TEMPLATE','SELECT','OPTION','INPUT','TEXTAREA','BUTTON','A','SUMMARY','DETAILS','UL','OL']);
  const clean = s => (s || '').replace(/\s+/g, ' ').trim();
  const implicitRole = el => {
    const t = el.tagName.toLowerCase(), type = (el.getAttribute('type') || '').toLowerCase();
    if (t === 'button' || t === 'summary') return 'button';
    if (t === 'a' && el.hasAttribute('href')) return 'link';
    if (t === 'select') return el.multiple ? 'listbox' : 'combobox';
    if (t === 'textarea') return 'textbox';
    if (t === 'input') {
      if (['submit','button','reset','image'].includes(type)) return 'button';
      if (type === 'number') return 'spinbutton';
      if (type === 'checkbox') return 'checkbox';
      if (type === 'radio') return 'radio';
      return 'textbox';
    }
    if (/^h[1-6]$/.test(t)) return 'heading';
    if (t === 'output') return 'status';
    return null;
  };
  const labelText = el => {
    const parts = [];
    if (el.labels) for (const l of el.labels) parts.push(l.innerText);
    const lb = el.getAttribute('aria-labelledby');
    if (lb) for (const id of lb.split(/\s+/)) { const r = document.getElementById(id); if (r) parts.push(r.innerText); }
    return clean(parts.join(' '));
  };
  const contextLabel = el => {
    // Row header / definition term / preceding short sibling: how a human reads a value's meaning.
    const tr = el.closest('tr');
    if (tr) { const th = tr.querySelector('th'); if (th && !th.contains(el)) return clean(th.innerText); }
    const dd = el.closest('dd');
    if (dd && dd.previousElementSibling && dd.previousElementSibling.tagName === 'DT') return clean(dd.previousElementSibling.innerText);
    const prev = el.previousElementSibling;
    if (prev && clean(prev.innerText).length > 0 && clean(prev.innerText).length <= 40) return clean(prev.innerText);
    return '';
  };
  const isVisible = el => {
    const r = el.getBoundingClientRect(); const cs = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && cs.visibility !== 'hidden' && cs.display !== 'none';
  };
  const revealer = el => {
    // A collapsed disclosure or an inactive tab panel hides the element; the
    // revealer is the control a user would click to expose it.
    const d = el.closest('details:not([open])');
    if (d) { const s = d.querySelector(':scope > summary'); if (s && s !== el && !s.contains(el)) return s; }
    const p = el.closest('[role=tabpanel]');
    if (p && (p.hidden || p.getAttribute('aria-hidden') === 'true' || !isVisible(p)) && p.id) {
      const tab = document.querySelector('[role=tab][aria-controls="' + p.id + '"]'); if (tab) return tab;
    }
    return null;
  };
  const out = [];
  let n = 0, r = 0;
  for (const el of document.querySelectorAll(SELECTORS[kind])) {
    if (el.closest('template')) continue;
    if (kind === 'read') {
      if (SKIP_READ.has(el.tagName)) continue;
      const txt = clean(el.innerText);
      if (!txt || txt.length > 120 || el.querySelectorAll('*').length > 6) continue;
    }
    const visible = isVisible(el);
    const rv = visible ? null : revealer(el);
    if (!visible && !rv) continue;
    let revealId = null;
    if (rv) { if (!rv.hasAttribute('data-qa-reveal')) rv.setAttribute('data-qa-reveal', String(r++)); revealId = rv.getAttribute('data-qa-reveal'); }
    el.setAttribute('data-qa-cand', String(n));
    const rect = el.getBoundingClientRect();
    out.push({
      idx: n++, tag: el.tagName.toLowerCase(), id: el.id || '', name: el.getAttribute('name') || '',
      type: (el.getAttribute('type') || '').toLowerCase(), testid: el.getAttribute('data-testid') || '',
      field: el.getAttribute('data-field') || '', role: el.getAttribute('role') || implicitRole(el) || '',
      aria_label: clean(el.getAttribute('aria-label')), label: labelText(el),
      text: clean(el.innerText).slice(0, 120), placeholder: clean(el.getAttribute('placeholder')),
      title: clean(el.getAttribute('title')), context: kind === 'read' ? contextLabel(el) : '',
      visible, reveal: revealId, reveal_text: rv ? clean(rv.innerText).slice(0, 60) : '',
      disabled: !!el.disabled, x: Math.round(rect.x), y: Math.round(rect.y), w: Math.round(rect.width), h: Math.round(rect.height),
    });
  }
  return out;
}
"""

BUSY_JS = r"""
() => !!document.querySelector('[aria-busy="true"], [role="progressbar"], .spinner, .loading')
"""

# Set-of-marks overlay for Tier 2: numbered boxes over *existing* candidates, removed after the screenshot.
MARKS_ADD_JS = r"""
(cands) => {
  const layer = document.createElement('div'); layer.id = '__qa_marks'; layer.style.cssText = 'position:fixed;inset:0;pointer-events:none;z-index:2147483647';
  for (const c of cands) {
    const el = document.querySelector('[data-qa-cand="' + c.idx + '"]'); if (!el) continue;
    const r = el.getBoundingClientRect();
    const box = document.createElement('div');
    box.style.cssText = `position:fixed;left:${r.x}px;top:${r.y}px;width:${r.width}px;height:${r.height}px;border:2px solid #e00;`;
    const tag = document.createElement('div'); tag.textContent = String(c.idx);
    tag.style.cssText = `position:fixed;left:${r.x}px;top:${Math.max(0, r.y - 16)}px;background:#e00;color:#fff;font:bold 12px monospace;padding:0 3px;`;
    layer.appendChild(box); layer.appendChild(tag);
  }
  document.body.appendChild(layer);
}
"""
MARKS_REMOVE_JS = "() => { const l = document.getElementById('__qa_marks'); if (l) l.remove(); }"
