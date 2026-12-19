/* VFE Shield 1.0 UI. No framework, no innerHTML with data: every value goes through textContent (h()). */
'use strict';
(() => {
const $ = (s, r = document) => r.querySelector(s);
const S = { me: null, csrf: '', route: '', timers: new Set(), fonts: null };

// ------------------------------------------------------------------------------------------ helpers
// DOM methods would print a conditional's null as the text "null": drop empty children everywhere
for (const m of ['replaceChildren', 'append', 'prepend']) {
  const orig = Element.prototype[m];
  Element.prototype[m] = function (...k) { return orig.apply(this, k.filter((x) => x !== null && x !== undefined && x !== false)); };
}
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'text') el.textContent = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'style') el.style.cssText = v;               // CSSOM, allowed by the strict CSP (attributes are not)
    else el.setAttribute(k, v === true ? '' : v);
  }
  for (const c of kids.flat()) if (c !== null && c !== undefined && c !== false) el.append(c.nodeType ? c : document.createTextNode(String(c)));
  return el;
}
const ico = (n) => h('span', { class: 'ico ico-' + n, 'aria-hidden': 'true' });
const fmtDate = (t) => t ? new Date(t * 1000).toLocaleString('vi-VN', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' }) : '—';
const fmtMoney = (n) => (n === null || n === undefined || n === '') ? '—' : Number(n).toLocaleString('vi-VN') + ' đ';
const plural = (n, w) => n + ' ' + w;
// show unreadable code points (private use, control) as a visible box instead of nothing
const visible = (t) => [...(t || '')].map((c) => { const n = c.codePointAt(0); return (n < 0x20 && c !== String.fromCharCode(10)) || (n >= 0xE000 && n <= 0xF8FF) || n >= 0xF0000 ? '▯' : c; }).join('');

function toast(msg, ms = 3800) {
  const t = $('#toast'); t.textContent = msg; t.hidden = false;
  clearTimeout(t._h); t._h = setTimeout(() => (t.hidden = true), ms);
}
class ApiError extends Error { constructor(status, err) { super(err.message || 'Lỗi'); this.status = status; this.code = err.code; this.extra = err; } }
async function api(path, opts = {}) {
  const init = { method: opts.method || 'GET', headers: {}, credentials: 'same-origin' };
  if (init.method !== 'GET') init.headers['X-CSRF'] = S.csrf;
  if (opts.json !== undefined) { init.headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(opts.json); }
  if (opts.form) init.body = opts.form;
  if (opts.idem) init.headers['Idempotency-Key'] = opts.idem;
  let r;
  const tel = window.shieldTelemetry;                         // usage counts + error reports (telemetry.js)
  try { r = await fetch('/api' + path, init); } catch (e) { if (tel) tel.api(init.method, path, 0, null); throw new ApiError(0, { code: 'offline', message: 'Không kết nối được máy chủ Shield trên máy này. Kiểm tra cửa sổ Mo-Shield còn chạy.' }); }
  if (r.status === 401 && !path.startsWith('/login')) { showLogin(); throw new ApiError(401, { code: 'unauthenticated', message: 'Cần đăng nhập' }); }
  const ct = r.headers.get('Content-Type') || '';
  const body = ct.includes('json') ? await r.json() : await r.blob();
  if (tel) { try { tel.api(init.method, path, r.status, ct.includes('json') ? body : null); } catch {} }
  // a guest reached an action that needs an identity (Trace, trial, API keys, backup, over the guest quota)
  if (r.status === 403 && body && body.error && body.error.code === 'email_required') askEmail(body.error.message);
  if (!r.ok) throw new ApiError(r.status, (body && body.error) || { message: 'Lỗi ' + r.status });
  return body;
}
const newKey = () => (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random().toString(16).slice(2));
function errBox(e) {
  const box = h('div', { class: 'notice error', role: 'alert' }, e.message || String(e));
  if (e.code === 'plan_required') box.append(' ', h('a', { href: '#/settings', class: 'text-btn' }, S.me && S.me.sandbox_billing ? 'Xem gói (sandbox)' : 'Xem gói'));
  if (e.code === 'email_required') box.append(' ', h('button', { type: 'button', class: 'text-btn', onclick: () => askEmail(e.message) }, 'Nhập email'));
  return box;
}
function confirmDialog(title, body, ok = 'Đồng ý', danger = false) {
  return new Promise((res) => {
    const d = $('#confirm'); $('#confirm-title').textContent = title; $('#confirm-body').textContent = body;
    const b = $('#confirm-ok'); b.textContent = ok; b.className = 'btn primary' + (danger ? ' danger' : '');
    d.returnValue = ''; d.showModal();
    d.addEventListener('close', () => res(d.returnValue === 'ok'), { once: true });
  });
}
function copyBtn(value, label) {
  return h('button', { class: 'id-chip', type: 'button', title: 'Sao chép ' + value, onclick: async () => {
    try { await navigator.clipboard.writeText(value); toast('Đã sao chép ' + value); } catch { toast(value); }
  } }, label || value, ico('copy'));
}
function toggle(label, help, checked, onChange, disabled) {
  const b = h('button', { type: 'button', class: 'toggle', role: 'switch', 'aria-checked': String(!!checked), disabled: disabled || null },
    h('span', { class: 'knob', 'aria-hidden': 'true' }), h('span', {}, h('b', {}, label), help ? h('small', {}, help) : null));
  b.addEventListener('click', () => { const v = b.getAttribute('aria-checked') !== 'true'; b.setAttribute('aria-checked', String(v)); onChange && onChange(v); });
  b.value = () => b.getAttribute('aria-checked') === 'true';
  return b;
}
function segmented(options, value, onChange) {
  const wrap = h('div', { class: 'segmented', role: 'radiogroup' });
  for (const [v, label] of options) {
    const b = h('button', { type: 'button', role: 'radio', 'aria-checked': String(v === value), class: v === value ? 'selected' : '' }, label);
    b.addEventListener('click', () => { for (const x of wrap.children) { x.classList.remove('selected'); x.setAttribute('aria-checked', 'false'); } b.classList.add('selected'); b.setAttribute('aria-checked', 'true'); onChange(v); });
    wrap.append(b);
  }
  wrap.addEventListener('keydown', (e) => {
    if (!['ArrowLeft', 'ArrowRight'].includes(e.key)) return;
    const items = [...wrap.children]; const i = items.indexOf(document.activeElement);
    const n = items[(i + (e.key === 'ArrowRight' ? 1 : items.length - 1)) % items.length]; n.focus(); n.click(); e.preventDefault();
  });
  return wrap;
}
// a listbox picker instead of a native <select> (VFE UI rule), keyboard: arrows, Enter, Escape, type-ahead
function picker(items, value, onChange, placeholder = 'Chọn…') {
  const wrap = h('div', { class: 'picker' });
  const btn = h('button', { type: 'button', class: 'picker-btn', 'aria-haspopup': 'listbox', 'aria-expanded': 'false' });
  const list = h('div', { class: 'popover', role: 'listbox', hidden: true, tabindex: '-1' });
  let cur = value;
  const label = () => { const it = items.find((x) => x.value === cur); btn.replaceChildren(h('span', {}, it ? it.label : placeholder), ico('chevron')); };
  const close = () => { list.hidden = true; btn.setAttribute('aria-expanded', 'false'); };
  const pick = (v) => { cur = v; label(); close(); btn.focus(); onChange && onChange(v); };
  const open = () => {
    list.replaceChildren(...items.map((it) => h('button', { type: 'button', role: 'option', 'aria-selected': String(it.value === cur), onclick: () => pick(it.value) }, h('span', {}, it.label), it.hint ? h('small', {}, it.hint) : null)));
    list.hidden = false; btn.setAttribute('aria-expanded', 'true');
    (list.querySelector('[aria-selected=true]') || list.firstChild)?.focus();
  };
  btn.addEventListener('click', () => (list.hidden ? open() : close()));
  btn.addEventListener('keydown', (e) => { if (e.key === 'ArrowDown') { open(); e.preventDefault(); } });
  list.addEventListener('keydown', (e) => {
    const opts = [...list.children]; const i = opts.indexOf(document.activeElement);
    if (e.key === 'ArrowDown') { opts[Math.min(i + 1, opts.length - 1)].focus(); e.preventDefault(); }
    else if (e.key === 'ArrowUp') { opts[Math.max(i - 1, 0)].focus(); e.preventDefault(); }
    else if (e.key === 'Escape') { close(); btn.focus(); }
    else if (e.key.length === 1) { const m = opts.find((o) => o.textContent.toLowerCase().startsWith(e.key.toLowerCase())); m && m.focus(); }
  });
  document.addEventListener('click', (e) => { if (!wrap.contains(e.target)) close(); });
  wrap.append(btn, list); label();
  wrap.set = (newItems, v) => { items = newItems; cur = v; label(); };
  wrap.get = () => cur;
  return wrap;
}
function dropzone({ accept, multiple, title, help, onFiles, id }) {
  const input = h('input', { type: 'file', accept, multiple: multiple || null, hidden: true, id: id || null });
  const z = h('label', { class: 'dropzone', tabindex: '0', role: 'button' },
    h('span', { class: 'drop-icon' }, ico('upload')), h('span', {}, h('strong', {}, title), h('small', {}, help)),
    h('span', { class: 'drop-hint' }, 'hoặc bấm để chọn tệp'), input);
  input.addEventListener('change', () => { if (input.files.length) onFiles([...input.files]); input.value = ''; });
  z.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { input.click(); e.preventDefault(); } });
  z.addEventListener('dragover', (e) => { e.preventDefault(); z.classList.add('drag'); });
  z.addEventListener('dragleave', () => z.classList.remove('drag'));
  z.addEventListener('drop', (e) => { e.preventDefault(); z.classList.remove('drag'); const f = [...e.dataTransfer.files]; if (f.length) onFiles(multiple ? f : f.slice(0, 1)); });
  return z;
}
const STATUS = {
  queued: ['Đang chờ', 'info'], running: ['Đang chạy', 'info'], done: ['Xong', 'ok'], failed: ['Không thành công', 'bad'], cancelled: ['Đã huỷ', ''],
  issuing: ['Đang phát hành', 'info'], ready: ['Sẵn sàng', 'ok'], delivered: ['Đã giao', 'ok'], refused: ['Bị từ chối', 'bad'],
  withdrawn: ['Đã thu hồi', ''], interrupted: ['Bị gián đoạn', 'bad'], registering: ['Đang đăng ký', 'info'],
  insufficient: ['Văn bản quá ngắn', 'warn'], partial: ['Một phần', 'warn'], auditing: ['Đang kiểm', 'info'], ok: ['Hỗ trợ', 'ok'],
};
const tag = (st) => { const [t, c] = STATUS[st] || [st, '']; return h('span', { class: 'tag ' + c }, t); };
const KIND = { protect: 'Bảo vệ tài liệu', register: 'Đăng ký tài liệu Trace', issue: 'Phát hành bản có dấu', verify: 'Đối chiếu bản nghi vấn', audit: 'Kiểm cấu trúc tài liệu', font: 'Kiểm font' };

// poll a job until it ends; onTick(job) updates the UI with the real stage and progress the worker reports
function watchJob(id, onTick) {
  return new Promise((resolve) => {
    let stop = false;
    const tick = async () => {
      if (stop) return;
      try {
        const j = await api('/jobs/' + id);
        onTick && onTick(j);
        if (['done', 'failed', 'cancelled'].includes(j.status)) { stop = true; S.timers.delete(t); return resolve(j); }
      } catch (e) { if (e.status === 401) { stop = true; return; } }
      t.h = setTimeout(tick, 800);
    };
    const t = { h: null, stop: () => { stop = true; clearTimeout(t.h); } };
    S.timers.add(t); tick();
  });
}
function jobCard(title) {
  const fill = h('div', { style: 'width:2%' });
  const stage = h('div', { class: 'stage', role: 'status' }, 'Đang xếp hàng…');
  const state = h('span', {}, h('span', { class: 'spinner', 'aria-hidden': 'true' }));
  const card = h('div', { class: 'job' }, h('div', { class: 'job-top' }, h('b', {}, title), state), h('div', { class: 'progress-track' }, fill), stage);
  card.update = (j) => {
    fill.style.width = Math.max(2, Math.round((j.progress || 0) * 100)) + '%';
    stage.textContent = j.status === 'queued' ? 'Đang chờ tác vụ trước xong…' : (j.stage || '…');
    if (['done', 'failed', 'cancelled'].includes(j.status)) state.replaceChildren(tag(j.status));
  };
  return card;
}

// ------------------------------------------------------------------------------------------ shell
function loginStep(step) {             // 'email': ask for the address; 'code': ask for the mailed 6-digit code
  const code = step === 'code';
  $('#login-email').readOnly = code;
  $('#login-code-field').hidden = !code; $('#login-back').hidden = !code;
  $('#login-btn').textContent = code ? 'Đăng nhập' : 'Gửi mã';
  $('#login-hint').textContent = code ? 'Đã gửi mã tới ' + $('#login-email').value.trim() + '. Mã có hiệu lực 10 phút.'
    : 'Nhập email, Shield gửi cho bạn mã 6 số. Không cần mật khẩu.';
  (code ? $('#login-code') : $('#login-email')).focus();
}
function showLogin(reason, canGoBack) {
  for (const t of S.timers) t.stop(); S.timers.clear();
  $('#app').hidden = true; $('#login').hidden = false; $('#login-code').value = ''; loginStep('email');
  $('#login-reason').textContent = reason || ''; $('#login-reason').hidden = !reason;
  $('#login-guest').hidden = !canGoBack;
  $('#login-vfe').hidden = !(S.vfe && S.vfe.enabled);
  if (S.turnstile) turnstileShow();
}
// Cloudflare Turnstile before a code is mailed, only when the server has it configured (it says so in /session)
function turnstileShow() {
  let box = $('#login-turnstile');
  if (!box) { box = document.createElement('div'); box.id = 'login-turnstile'; $('#login-btn').before(box); }
  const render = () => {
    if (S.tsWidget != null) { window.turnstile.reset(S.tsWidget); return; }
    S.tsWidget = window.turnstile.render(box, { sitekey: S.turnstile, language: 'vi' });
  };
  if (window.turnstile) return render();
  if (S.tsLoading) return;
  S.tsLoading = true;
  const sc = document.createElement('script');
  sc.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
  sc.async = true; sc.onload = render;
  document.head.append(sc);
}
function turnstileToken() {
  try { return S.turnstile && window.turnstile && S.tsWidget != null ? window.turnstile.getResponse(S.tsWidget) || '' : undefined; }
  catch { return ''; }
}
// a guest asked for an e-mail by an action: the same sign-in, with a way back to what they were doing
function askEmail(reason) {
  if (!S.me || !S.me.guest) return;
  showLogin(reason || 'Nhập email để tiếp tục.', true);
}
$('#login-guest').addEventListener('click', () => { $('#login').hidden = true; $('#app').hidden = false; route(); });
$('#login-vfe').addEventListener('click', async () => {
  const err = $('#login-error'); err.hidden = true;
  const tok = await vfeToken();
  if (!tok) {
    window.open(S.vfe.origin + '/pro.html', '_blank', 'noopener');
    err.textContent = 'Chưa thấy bạn đăng nhập ở vietfont.vn. Đăng nhập ở thẻ vừa mở, rồi quay lại bấm nút này lần nữa.'; err.hidden = false;
    return;
  }
  try { const r = await api('/login/vfe', { method: 'POST', json: { token: tok } }); S.csrf = r.csrf; await boot(); toast('Đã đăng nhập bằng tài khoản VFE · gói ' + r.plan); }
  catch (x) { err.textContent = x.message; err.hidden = false; }
});
// plan sync with vietfont.vn: a nonce from Shield, a signed token from vietfont.vn (its own session cookie), and
// Shield checks the token on its server. Nothing the page says about a plan is believed.
async function vfeToken() {
  try {
    const n = await api('/vfe/nonce');
    const r = await fetch(n.endpoint, { method: 'POST', credentials: 'include', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ nonce: n.nonce }) });
    if (!r.ok) return null;
    const j = await r.json();
    return typeof j.token === 'string' ? j.token : null;
  } catch { return null; }
}
async function syncVfe(manual) {
  // the server asks vietfont.vn itself for the e-mail it verified (no VFE login needed in this browser); without that,
  // fall back to the browser token, which needs a vietfont.vn session
  const lookup = !!(S.vfe && S.vfe.lookup);
  const tok = lookup ? null : await vfeToken();
  if (!lookup && !tok) { if (manual) toast('Chưa thấy bạn đăng nhập ở vietfont.vn. Đăng nhập ở đó rồi bấm đồng bộ lại.', 7000); return; }
  try {
    await api('/vfe/sync', { method: 'POST', json: tok ? { token: tok } : {} }); await boot();
    if (manual) { const ws = S.me.workspace; toast(ws.vfe_active ? 'Đã đồng bộ: gói ' + planLabel(ws.plan_base) + ' từ tài khoản VFE' : 'Đã kiểm: email này chưa có gói trả phí ở vietfont.vn', 6000); }
  } catch (e) { if (manual || e.code === 'vfe_other_account') toast(e.message, 8000); }
}
$('#login-back').addEventListener('click', () => { $('#login-error').hidden = true; $('#login-code').value = ''; loginStep('email'); });
$('#login-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  const err = $('#login-error'); err.hidden = true; $('#login-btn').disabled = true;
  const email = $('#login-email').value.trim();
  try {
    if ($('#login-code-field').hidden) {
      try { await api('/login/start', { method: 'POST', json: { email, turnstile: turnstileToken() } }); }
      finally { if (S.tsWidget != null && window.turnstile) window.turnstile.reset(S.tsWidget); }
      loginStep('code');
    } else {
      const r = await api('/login/verify', { method: 'POST', json: { email, code: $('#login-code').value } });
      S.csrf = r.csrf; $('#login-code').value = ''; await boot();
    }
  } catch (x) { err.textContent = x.message; err.hidden = false; }
  $('#login-btn').disabled = false;
});
async function boot() {
  let st, syncLater = false;
  try {
    st = await api('/session');
    S.vfe = st.vfe || { enabled: false };
    S.turnstile = st.turnstile || '';
    // signed in to VFE Pro on vietfont.vn: open with that account and its plan, no second login
    if (S.vfe.enabled && !S.vfeTried && (!st.authenticated || st.guest)) {
      S.vfeTried = true;
      const tok = await vfeToken();
      if (tok) { try { await api('/login/vfe', { method: 'POST', json: { token: tok } }); st = await api('/session'); } catch { /* guest or e-mail below */ } }
    }
    if (!st.authenticated) {
      if (!st.guest_access) return showLogin();
      await api('/session/guest', { method: 'POST' });   // no e-mail needed to start
    }
    S.me = await api('/me');
    syncLater = S.vfe.enabled && st.vfe_sync_due && !st.guest && !S.vfeTried;
  } catch (e) { if (e.status !== 401) { showLogin(); $('#login-error').textContent = e.message; $('#login-error').hidden = false; } return; }
  S.csrf = S.me.csrf; S.fonts = null;
  $('#login').hidden = true; $('#app').hidden = false;
  $('#user-name').textContent = S.me.open_demo ? 'Bản thử của bạn' : S.me.auth === 'off' ? 'Máy này' : S.me.guest ? 'Khách · chưa đăng nhập' : S.me.user.email;
  $('#side-ws').textContent = S.me.workspace.name + ' · ' + S.me.role_label;
  $('#side-plan').textContent = planText(S.me.workspace);
  $('#sandbox-tag').hidden = !S.me.sandbox_billing;
  buildUserMenu(); route();
  if (syncLater) { S.vfeTried = true; syncVfe(false); }   // refresh the synced plan in the background
}
const planLabel = (id) => (S.me.plans.tiers.find((t) => t.id === id) || {}).label || id;
function planText(ws) {
  if (ws.guest) return 'Khách · ' + S.me.caps['protect.per_day'] + ' lượt/ngày, không cần email';
  if (ws.trial_active) return 'Dùng thử ' + planLabel(ws.plan_effective) + ' · còn ' + trialDaysLeft(ws) + ' ngày';
  if (ws.vfe_active) return 'Gói ' + planLabel(ws.plan_effective) + ' · từ tài khoản VFE';
  return 'Gói ' + planLabel(ws.plan) + (S.me.sandbox_billing ? ' (sandbox)' : '');
}
// one box: the plan in force, where it comes from, and what is left when a trial ends
function planStatus(ws) {
  if (ws.guest) return h('div', { class: 'notice info' }, planText(ws) + '. Nhập email để dùng gói Free (' + S.me.plans.tiers.find((t) => t.id === 'free').caps['protect.per_day'] + ' lượt mỗi ngày) và dùng thử Max.');
  const email = S.me.user.email;
  const head = h('strong', {}, 'Đang dùng gói ' + planLabel(ws.plan_effective) + (ws.trial_active ? ' (dùng thử, còn ' + trialDaysLeft(ws) + ' ngày)' : ''));
  const src = ws.vfe_active ? 'Gói ' + planLabel(ws.plan_base) + ' từ tài khoản VFE ' + email + ', tự kiểm lại mỗi lần bạn mở Shield.'
    : S.vfe && S.vfe.lookup ? 'Email ' + email + ' chưa có gói trả phí ở vietfont.vn. Vừa mua Pro / Max bằng email này? Bấm đồng bộ.'
    : 'Gói đi theo tài khoản VFE cùng email (vietfont.vn). Đã mua Pro / Max? Đăng nhập vietfont.vn bằng email này rồi bấm đồng bộ.';
  const end = ws.trial_active ? ' Hết dùng thử sẽ về gói ' + planLabel(ws.plan_base) + ', dữ liệu vẫn giữ nguyên.' : '';
  return h('div', { class: 'notice ' + (ws.vfe_active || ws.trial_active ? 'ok' : 'info') }, head, h('br'), src + end);
}
function trialDaysLeft(ws) { return Math.max(1, Math.ceil(((ws.trial_until || 0) * 1000 - Date.now()) / 86400000)); }
function trialBox(ws, owner) {          // Max trial: once per workspace, then back to its own plan, data kept
  const t = S.me.plans.trial;
  if (ws.trial_active) return h('div', { class: 'notice ok' }, 'Đang dùng thử gói Max, còn ' + trialDaysLeft(ws) + ' ngày. Hết hạn sẽ về gói ' + planLabel(ws.plan_base) + ', dữ liệu vẫn giữ nguyên.');
  if (!ws.trial_available) return null;
  return h('div', { class: 'notice info' }, 'Dùng thử đủ tính năng Max (Trace, phát hành hàng loạt, đối chiếu, API) trong ' + t.days + ' ngày, không cần thanh toán. ',
    h('button', { class: 'btn primary small', type: 'button', disabled: !owner || null, onclick: async () => {
      try { await api('/billing/trial', { method: 'POST' }); toast('Đã bật dùng thử Max ' + t.days + ' ngày'); await boot(); } catch (e) { toast(e.message, 6000); }
    } }, 'Bật dùng thử ' + t.days + ' ngày'));
}
function buildUserMenu() {
  const m = $('#user-menu');
  if (S.me.open_demo) {               // no accounts: nothing to switch or sign out of
    m.replaceChildren(h('div', { class: 'pop-label' }, 'Bản xem thử mở'),
      h('p', { class: 'field-help', style: 'padding:0 .8rem .6rem;max-width:260px' }, 'Không cần tài khoản. Dữ liệu chỉ ở trong trình duyệt này và bị xoá khi máy chủ khởi động lại. Không tải lên tài liệu thật hay bí mật.'));
    return;
  }
  if (S.me.guest) {
    m.replaceChildren(h('div', { class: 'pop-label' }, 'Bạn đang dùng không cần email'),
      h('p', { class: 'field-help', style: 'padding:0 .8rem .6rem;max-width:280px' }, 'Bảo vệ được ngay, ' + S.me.caps['protect.per_day'] + ' lượt mỗi ngày. Nhập email để lưu lại tài liệu, dùng Trace, dùng thử Max hoặc tạo khoá API.'),
      h('button', { role: 'menuitem', type: 'button', onclick: () => { m.hidden = true; askEmail('Nhập email để lưu những gì bạn đã làm và dùng gói Free.'); } }, 'Lưu bằng email'),
      S.vfe && S.vfe.enabled ? h('button', { role: 'menuitem', type: 'button', onclick: () => { m.hidden = true; askEmail('Đăng nhập bằng tài khoản VFE (vietfont.vn) để dùng gói bạn đã mua.'); } }, 'Dùng tài khoản VFE') : null);
    return;
  }
  m.replaceChildren(h('div', { class: 'pop-label' }, 'Không gian làm việc'),
    ...S.me.workspaces.map((w) => h('button', { role: 'menuitem', type: 'button', onclick: async () => {
      await api('/workspace/switch', { method: 'POST', json: { workspace_id: w.id } }); m.hidden = true; await boot(); toast('Đã chuyển sang ' + w.name);
    } }, (w.id === S.me.workspace.id ? '✓ ' : '') + w.name, h('small', { class: 'muted' }, ' · ' + planLabel(w.plan_effective || w.plan)))),
    ...(S.me.auth === 'off'             // sign-in is off on this machine: nothing to sign out of
      ? [h('hr'), h('p', { class: 'field-help', style: 'padding:0 .8rem .6rem;max-width:260px' }, 'Đăng nhập đang tắt trên máy này: ai mở trang này trên máy đều vào được.')]
      : [h('hr'), S.vfe && S.vfe.enabled ? h('button', { role: 'menuitem', type: 'button', onclick: () => { m.hidden = true; syncVfe(true); } }, 'Đồng bộ gói từ VFE') : null,
        h('button', { role: 'menuitem', type: 'button', onclick: async () => { await api('/logout', { method: 'POST' }); S.vfeTried = true; S.me = null; showLogin(); } }, 'Đăng xuất')]));
}
$('#user-btn').addEventListener('click', () => { const m = $('#user-menu'); m.hidden = !m.hidden; $('#user-btn').setAttribute('aria-expanded', String(!m.hidden)); if (!m.hidden) m.querySelector('button')?.focus(); });
document.addEventListener('click', (e) => { if (!e.target.closest('.menu-wrap')) $('#user-menu').hidden = true; });
$('#theme-btn').addEventListener('click', () => {
  const dark = document.documentElement.getAttribute('data-theme') !== 'dark';
  document.documentElement.classList.add('vn-theme-anim');
  if (dark) document.documentElement.setAttribute('data-theme', 'dark'); else document.documentElement.removeAttribute('data-theme');
  try { localStorage.setItem('vfe-theme', dark ? 'dark' : 'light'); } catch {}
  $('#theme-btn').setAttribute('aria-pressed', String(dark));
});
$('#theme-btn').setAttribute('aria-pressed', String(document.documentElement.getAttribute('data-theme') === 'dark'));
const setNav = (open) => { document.body.classList.toggle('nav-open', open); $('#scrim').hidden = !open; $('#menu-btn').setAttribute('aria-expanded', String(open)); };
$('#menu-btn').addEventListener('click', () => setNav(!document.body.classList.contains('nav-open')));
$('#scrim').addEventListener('click', () => setNav(false));
document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') { setNav(false); $('#user-menu').hidden = true; }
  if (e.key === '/' && !/INPUT|TEXTAREA/.test(document.activeElement.tagName)) { const s = $('#view input[type=search]'); if (s) { s.focus(); e.preventDefault(); } }
});

const ROUTES = {
  '': ['overview', 'Tổng quan', viewOverview], protect: ['protect', 'Bảo vệ', viewProtect], trace: ['trace', 'Truy vết', viewTrace],
  library: ['library', 'Thư viện tài liệu', viewLibrary], copies: ['copies', 'Bản phát hành', viewCopies],
  verify: ['verify', 'Đối chiếu', viewVerify], activity: ['activity', 'Hoạt động', viewActivity], settings: ['settings', 'Thiết lập', viewSettings],
};
function route() {
  if (!S.me) return;
  for (const t of S.timers) t.stop(); S.timers.clear();
  const raw = location.hash.replace(/^#\/?/, '');
  const [path, qs] = raw.split('?');
  const parts = path.split('/').filter(Boolean);
  const r = ROUTES[parts[0] || ''] || ROUTES[''];
  for (const a of document.querySelectorAll('.nav')) a.classList.toggle('active', a.dataset.route === r[0]);
  for (const a of document.querySelectorAll('.nav')) a.toggleAttribute('aria-current', a.dataset.route === r[0]);
  $('#crumb').textContent = r[1];
  document.title = r[1] + ' · Shield · Vietnamese Font Editor';
  setNav(false);
  if (window.shieldTelemetry) window.shieldTelemetry.view(r[0]);
  const view = $('#view'); view.replaceChildren(h('div', { class: 'skeleton', 'aria-busy': 'true' }));
  const params = new URLSearchParams(qs || '');
  Promise.resolve(r[2](view, parts.slice(1), params)).catch((e) => view.replaceChildren(errBox(e)));
  view.focus({ preventScroll: true }); window.scrollTo(0, 0);
}
window.addEventListener('hashchange', route);
const caps = () => S.me.caps;
const canOperate = () => ['owner', 'operator'].includes(S.me.role);
function upsell(feature, text) {
  const tier = { trace: 'Max', verify: 'Max', 'protect.upload': 'Pro', 'protect.batch': 'Pro', 'fonts.custom': 'Pro' }[feature] || 'Pro';
  if (S.me.guest) {
    return h('div', { class: 'panel upsell' }, h('div', {}, h('h3', {}, text), h('p', { class: 'muted' }, 'Cần email (và gói ' + tier + '). Tài khoản mới được dùng thử Max ' + S.me.plans.trial.days + ' ngày; những gì bạn đã làm vẫn được giữ.')),
      h('button', { class: 'btn primary', type: 'button', onclick: () => askEmail('Nhập email để dùng ' + text.toLowerCase() + '.') }, 'Nhập email'));
  }
  return h('div', { class: 'panel upsell' }, h('div', {}, h('h3', {}, text), h('p', { class: 'muted' }, 'Cần gói ' + tier + '. ' + (S.me.sandbox_billing
    ? 'Trong bản xem thử, chủ không gian làm việc đổi gói ở Thiết lập (sandbox, không thu tiền).'
    : 'Gói đi theo tài khoản VFE của bạn (vietfont.vn): mua hoặc nâng cấp ở đó, Shield tự đồng bộ.'))),
    h('a', { class: 'btn', href: '#/settings' }, 'Mở Thiết lập'));
}
async function fonts(force) { if (!S.fonts || force) S.fonts = await api('/fonts'); return S.fonts; }

// ------------------------------------------------------------------------------------------ overview
async function viewOverview(v) {
  const o = await api('/overview');
  const lim = o.usage_today;
  v.replaceChildren(
    h('div', { class: 'page-head' }, h('div', {}, h('span', { class: 'eyebrow' }, 'Shield 1.0 · bản xem thử trên máy'),
      h('h1', {}, 'Bảo vệ và truy vết tài liệu của bạn'),
      h('p', { class: 'lead' }, 'Shield dựng lại văn bản thành PDF hoặc HTML không sao chép được chữ, và cấp cho mỗi người nhận một bản PDF mang dấu riêng để nhận ra bản nào bị chia sẻ.'))),
    h('div', { class: 'action-cards' },
      h('a', { class: 'action-card', href: '#/protect' }, h('span', { class: 'drop-icon' }, ico('shield')), h('span', {}, h('strong', {}, 'Bảo vệ một tài liệu'), h('small', {}, 'Nhập văn bản hoặc tải PDF, DOCX, PPTX. Xuất PDF và HTML đã qua kiểm tra hiển thị.'))),
      h('a', { class: 'action-card', href: '#/trace' }, h('span', { class: 'drop-icon' }, ico('trace')), h('span', {}, h('strong', {}, 'Phát hành bản có dấu Trace'), h('small', {}, 'Mỗi người nhận một bản PDF riêng. Phát hành một bản hoặc cả danh sách CSV.'))),
      h('a', { class: 'action-card', href: '#/verify' }, h('span', { class: 'drop-icon' }, ico('verify')), h('span', {}, h('strong', {}, 'Đối chiếu bản nghi vấn'), h('small', {}, 'Thả PDF hoặc ảnh chụp trang để tìm bản phát hành liên quan.')))),
    h('div', { class: 'stats' },
      h('div', {}, h('small', {}, 'Tài liệu Trace'), h('strong', {}, o.documents)),
      h('div', {}, h('small', {}, 'Bản đã phát hành'), h('strong', {}, (o.releases.ready || 0) + (o.releases.delivered || 0))),
      h('div', {}, h('small', {}, 'Lượt đối chiếu'), h('strong', {}, o.verifications)),
      h('div', {}, h('small', {}, 'Bảo vệ hôm nay'), h('strong', {}, lim.protect + ' / ' + lim.protect_limit))),
    h('div', { class: 'grid-2' },
      h('section', { class: 'panel' }, h('div', { class: 'panel-head' }, h('h2', {}, 'Tác vụ gần đây'), o.running ? h('span', { class: 'tag info' }, o.running + ' đang chạy') : null),
        o.recent_jobs.length ? h('ul', { class: 'activity-list' }, o.recent_jobs.map((j) => h('li', {}, h('time', {}, fmtDate(j.created)), h('span', {}, KIND[j.kind] || j.kind, j.title ? ' · ' + j.title : '', ' ', tag(j.status)))))
          : h('p', { class: 'muted' }, 'Chưa có tác vụ nào. Bắt đầu với “Bảo vệ một tài liệu”.')),
      limitsPanel()));
}
function limitsPanel() {
  const yes = (t) => h('li', { class: 'yes' }, ico('check'), h('span', {}, t));
  const no = (t) => h('li', { class: 'no' }, ico('x'), h('span', {}, t));
  return h('section', { class: 'panel' }, h('h2', {}, 'Shield làm được gì, không làm được gì'),
    h('ul', { class: 'limits' },
      yes('Chặn sao chép, tìm kiếm và trích chữ trực tiếp từ PDF/HTML do Shield tạo; giữ đúng font và dấu tiếng Việt.'),
      yes('Mỗi bản PDF Trace mang dấu riêng: khi một bản bị chia sẻ nguyên trạng, Shield chỉ ra đó là bản nào, hoặc nói rõ “chưa đủ bằng chứng”.'),
      no('Không chống được người chịu chụp màn hình rồi nhận dạng chữ (OCR), hay người có công cụ phân tích font.'),
      no('Dấu Trace gỡ được bởi chính người nhận nếu họ cố tình; kết quả chỉ ra bản phát hành, không chỉ ra người làm rò rỉ.'),
      no('Chưa đo trên Firefox, Safari, điện thoại, in rồi quét. Dấu câu trên trang HTML vẫn đọc được.')));
}

// ------------------------------------------------------------------------------------------ fonts
// each card shows the sample in its own face: a tiny subset served by the app, loaded through the FontFace API
const loadedFaces = new Set();
function fontSample(f) {
  const el = h('span', { class: 'sample' }, 'Ẩn đậm');
  const fam = 'shield-' + f.id;
  if (!loadedFaces.has(fam) && 'FontFace' in window) {
    loadedFaces.add(fam);
    new FontFace(fam, 'url(/api/fonts/' + f.id + '/preview)').load().then((ff) => document.fonts.add(ff)).catch(() => loadedFaces.delete(fam));
  }
  el.style.fontFamily = '"' + fam + '", var(--font-ui)';
  return el;
}
function fontGrid(list, selected, onPick) {
  const grid = h('div', { class: 'font-grid', role: 'radiogroup', 'aria-label': 'Font' });
  for (const f of list) {
    const b = h('button', { type: 'button', class: 'font-choice', role: 'radio', 'aria-pressed': String(f.id === selected), 'aria-checked': String(f.id === selected) },
      fontSample(f), h('b', {}, f.family + (f.style && f.style !== 'Regular' ? ' ' + f.style : '')),
      h('small', {}, f.bundled ? 'Có sẵn · OFL' : 'Của bạn · ' + (f.licence === 'ofl' ? 'OFL' : 'bạn xác nhận quyền')),
      f.vn_ok ? null : h('small', { class: 'tag warn' }, 'thiếu chữ Việt'));
    b.addEventListener('click', () => { for (const x of grid.children) { x.setAttribute('aria-pressed', 'false'); x.setAttribute('aria-checked', 'false'); } b.setAttribute('aria-pressed', 'true'); b.setAttribute('aria-checked', 'true'); onPick(f.id); });
    grid.append(b);
  }
  return grid;
}
function fontSection(state, onChange) {
  const wrap = h('div');
  const draw = async (force) => {
    const list = await fonts(force);
    if (!state.font_id || !list.find((f) => f.id === state.font_id)) state.font_id = list[0] && list[0].id;
    const custom = caps()['fonts.custom'];
    let ack = false;
    const status = h('div');
    const add = custom ? h('div', { class: 'sub-block' }, h('h3', {}, 'Dùng font của bạn'),
      toggle('Tôi có quyền sửa và nhúng font này', 'Font ngoài giấy phép OFL cần bạn xác nhận. Thông tin bản quyền của font được giữ trong tệp xuất.', false, (x) => (ack = x)),
      dropzone({ accept: '.ttf,.otf,.woff,.woff2', title: 'Thêm font của bạn', help: 'TTF, OTF, WOFF, WOFF2 · tối đa 30 MB · Shield kiểm font trước khi dùng', onFiles: async ([file]) => {
        const fd = new FormData(); fd.append('file', file); fd.append('licence_ack', ack ? '1' : '0');
        const card = jobCard('Kiểm font ' + file.name); status.replaceChildren(card);
        try {
          const r = await api('/fonts', { method: 'POST', form: fd });
          const j = await watchJob(r.job_id, card.update);
          if (j.status === 'done') { state.font_id = r.font_id; toast('Đã thêm font ' + (j.result.family || '')); await draw(true); onChange && onChange(); }
          else status.replaceChildren(errBox(j.error || (j.result && j.result.error) || { message: 'Font bị từ chối' }));
        } catch (e) { status.replaceChildren(errBox(e)); }
      } }), status)
      : h('p', { class: 'field-help', style: 'margin-top:.8rem' }, 'Dùng font của bạn: gói Pro trở lên.');
    wrap.replaceChildren(fontGrid(list, state.font_id, (id) => { state.font_id = id; onChange && onChange(); }), add);
  };
  draw();
  return wrap;
}

// ------------------------------------------------------------------------------------------ source (text / upload)
function sourceSection(state, { multiple } = {}) {
  const box = h('div');
  const body = h('div');
  const draw = (mode) => {
    state.mode = mode; state.upload_ids = []; state.audit_ok = false;
    if (mode === 'text') {
      const cnt = h('div', { class: 'char-count' });
      const ta = h('textarea', { class: 'input', placeholder: 'Dán hoặc gõ văn bản. Các đoạn cách nhau bằng một dòng trống.', 'aria-label': 'Văn bản cần bảo vệ', spellcheck: 'false' });
      ta.value = state.text || '';
      const upd = () => { state.text = ta.value; cnt.textContent = ta.value.length.toLocaleString('vi-VN') + ' / ' + caps()['protect.max_chars'].toLocaleString('vi-VN') + ' ký tự'; };
      ta.addEventListener('input', upd); upd();
      body.replaceChildren(ta, cnt);
    } else {
      if (!caps()['protect.upload']) { body.replaceChildren(upsell('protect.upload', 'Tải lên PDF, DOCX, PPTX')); return; }
      const list = h('div');
      body.replaceChildren(dropzone({ accept: '.pdf,.docx,.pptx,.txt', multiple, title: multiple ? 'Thả một hoặc nhiều tài liệu' : 'Thả tài liệu vào đây',
        help: 'PDF, DOCX, PPTX, TXT · tối đa 30 MB · Shield kiểm cấu trúc trước, từ chối nếu sẽ làm mất hình, bảng, công thức', onFiles: async (files) => {
          for (const file of files.slice(0, multiple ? (caps()['protect.batch_files'] || 1) : 1)) list.append(await auditFile(file, state));
        } }), list);
    }
  };
  box.append(segmented([['text', 'Nhập văn bản'], ['upload', 'Tải tệp lên']], state.mode || 'text', draw), h('div', { style: 'height:.8rem' }), body);
  draw(state.mode || 'text');
  return box;
}
async function auditFile(file, state) {
  const card = jobCard('Kiểm cấu trúc ' + file.name);
  const out = h('div', {}, card);
  try {
    const fd = new FormData(); fd.append('file', file);
    const r = await api('/uploads', { method: 'POST', form: fd });
    const j = await watchJob(r.job_id, card.update);
    const u = await api('/uploads/' + r.upload_id);
    const a = u.audit || {};
    if (u.status === 'ok') {
      let ok = false;
      const preview = h('details', {}, h('summary', {}, 'Xem ' + (a.paragraph_count || 0) + ' đoạn văn Shield đọc được'),
        h('ol', { class: 'field-help' }, (a.preview || []).map((p) => h('li', {}, p.length > 240 ? p.slice(0, 240) + '…' : p))));
      const conf = toggle('Nội dung đọc ra đúng và đủ', 'Shield dựng lại tài liệu từ văn bản này: bố cục trang gốc, cỡ chữ, đậm/nghiêng không giữ.', false, (x) => {
        ok = x; state.confirmed = state.confirmed || {}; state.confirmed[r.upload_id] = x;
      });
      state.upload_ids.push(r.upload_id);
      out.replaceChildren(h('div', { class: 'result' }, h('div', { class: 'result-head' }, h('h3', {}, file.name), h('span', { class: 'row' }, tag('ok'), h('span', { class: 'muted' }, (a.kind || '').toUpperCase() + ' · ' + plural(a.words || 0, 'từ')))),
        h('div', { class: 'result-body' }, (a.notes || []).length ? h('ul', { class: 'field-help' }, a.notes.map((n) => h('li', {}, n))) : null, preview, h('div', { style: 'height:.6rem' }), conf)));
    } else {
      const reasons = a.reasons || [(a.error && a.error.message) || 'Không xử lý được tài liệu này'];
      out.replaceChildren(h('div', { class: 'result' }, h('div', { class: 'result-head' }, h('h3', {}, file.name), tag('refused')),
        h('div', { class: 'result-body' }, h('p', {}, 'Shield không xử lý tài liệu này để tránh tạo bản sai nội dung:'), h('ul', {}, reasons.map((x) => h('li', {}, x))),
          h('p', { class: 'field-help' }, 'Bạn có thể dán phần văn bản cần bảo vệ vào ô “Nhập văn bản”.'))));
    }
  } catch (e) { out.replaceChildren(errBox(e)); }
  return out;
}
function sourcePayload(state) {
  if (state.mode === 'upload') {
    const ids = (state.upload_ids || []).filter((u) => state.confirmed && state.confirmed[u]);
    if (!ids.length) throw new ApiError(400, { message: (state.upload_ids || []).length ? 'Xác nhận “Nội dung đọc ra đúng và đủ” cho tài liệu trước khi tiếp tục.' : 'Tải lên một tài liệu được hỗ trợ trước.' });
    return ids;
  }
  if (!(state.text || '').trim()) throw new ApiError(400, { message: 'Nhập văn bản cần bảo vệ.' });
  return null;
}

// ------------------------------------------------------------------------------------------ protect
async function viewProtect(v) {
  const st = { mode: 'text', outputs: { pdf: true, html: true }, a11y: S.me.workspace.settings.a11y || 'none' };
  const results = h('div', { id: 'protect-results', 'aria-live': 'polite' });
  const go = h('button', { class: 'btn primary large', type: 'button' }, ico('shield'), 'Bảo vệ tài liệu');
  const warn = h('div');
  go.addEventListener('click', async () => {
    warn.replaceChildren();
    try {
      const outputs = Object.keys(st.outputs).filter((k) => st.outputs[k]);
      if (!outputs.length) throw new ApiError(400, { message: 'Chọn ít nhất một đầu ra.' });
      const ups = sourcePayload(st);
      go.disabled = true;
      if (ups && ups.length > 1) {
        const r = await api('/protect/batch', { method: 'POST', json: { upload_ids: ups, font_id: st.font_id, outputs, a11y: st.a11y } });
        for (const id of r.job_ids) runProtect(id, results, 'Tài liệu ' + (r.job_ids.indexOf(id) + 1) + '/' + r.job_ids.length);
      } else {
        const r = await api('/protect', { method: 'POST', json: { source: ups ? { upload_id: ups[0] } : { text: st.text }, font_id: st.font_id, outputs, a11y: st.a11y, title: st.title || '' } });
        runProtect(r.job_id, results, st.title || (ups ? 'Tài liệu tải lên' : 'Văn bản nhập'));
      }
    } catch (e) { warn.replaceChildren(errBox(e)); }
    go.disabled = false;
  });
  const titleIn = h('input', { class: 'input', placeholder: 'Ví dụ: Chương 1 — Bản đọc thử', maxlength: '120', 'aria-label': 'Tên tài liệu' });
  titleIn.addEventListener('input', () => (st.title = titleIn.value));
  v.replaceChildren(
    h('div', { class: 'page-head' }, h('div', {}, h('span', { class: 'eyebrow' }, 'Shield Protect'), h('h1', {}, 'Bảo vệ tài liệu'),
      h('p', { class: 'lead' }, 'Văn bản được dựng lại bằng font bạn chọn: người đọc thấy chữ như thường, còn sao chép hay trích chữ chỉ ra ký tự vô nghĩa.'))),
    h('div', { class: 'layout-side' },
      h('div', {},
        h('section', { class: 'panel step' }, h('span', { class: 'step-n' }, '1'), h('div', { class: 'step-body' }, h('h2', {}, 'Nội dung'),
          h('label', { class: 'field-label' }, 'Tên tài liệu (tuỳ chọn)'), titleIn, h('div', { style: 'height:.8rem' }), sourceSection(st, { multiple: !!caps()['protect.batch'] }))),
        h('section', { class: 'panel step' }, h('span', { class: 'step-n' }, '2'), h('div', { class: 'step-body' }, h('h2', {}, 'Font'), fontSection(st))),
        h('section', { class: 'panel step' }, h('span', { class: 'step-n' }, '3'), h('div', { class: 'step-body' }, h('h2', {}, 'Đầu ra'),
          h('div', { class: 'toggles' },
            toggle('PDF', 'Trang A4, font nhúng, không có lớp chữ. Kiểm bằng MuPDF trước khi xuất.', true, (x) => (st.outputs.pdf = x)),
            toggle('HTML', 'Trang web tự chứa. Kiểm ngắt dòng và điểm ảnh trong Chromium; dấu câu vẫn đọc được.', true, (x) => (st.outputs.html = x))),
          h('div', { style: 'height:1rem' }), h('span', { class: 'field-label' }, 'Trình đọc màn hình (HTML)'),
          segmented([['none', 'Ẩn văn bản'], ['label', 'Cho đọc qua ARIA']], st.a11y, (x) => (st.a11y = x)),
          h('p', { class: 'field-help' }, '“Cho đọc qua ARIA” giúp người khiếm thị, nhưng cũng trả lại văn bản cho công cụ đọc ARIA. PDF bảo vệ không có lớp chữ nên trình đọc màn hình không đọc được.'),
          warn, h('div', { class: 'row' }, go)))),
      h('aside', { class: 'side-sticky' }, limitsPanel(), h('section', { class: 'panel' }, h('h3', {}, 'Mỗi tệp xuất đều được kiểm'),
        h('p', { class: 'field-help' }, 'Shield so bản bảo vệ với bản dựng bằng font gốc. Bản nào khác về hình chữ hay ngắt dòng thì không được xuất: bạn sẽ thấy lý do thay vì một tệp sai.')))),
    results);
}
async function runProtect(jobId, into, title) {
  // older runs fold away (newest first, at most 5 kept) so a page of results never piles up
  into.querySelectorAll(':scope > details.run').forEach((d, i) => { d.open = false; if (i >= 4) d.remove(); });
  const card = jobCard(title); into.prepend(card);
  card.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
  const j = await watchJob(jobId, card.update);
  const res = j.result || {};
  const box = h('details', { class: 'run' }, h('summary', {}, h('b', {}, title || 'Bảo vệ'), h('span', { class: 'muted' }, ' · ' + fmtDate(Date.now() / 1000))));
  box.open = true;
  if (j.status !== 'done' && !(res.artifacts || []).length) {
    box.append(errBox(j.error || res.error || { message: 'Không tạo được tệp bảo vệ' }));
  }
  for (const a of res.artifacts || []) box.append(artifactResult(a));
  for (const r of res.refused || []) {
    box.append(h('div', { class: 'result' }, h('div', { class: 'result-head' }, h('h3', {}, (r.kind || '').toUpperCase() + ' không được xuất'), tag('refused')),
      h('div', { class: 'result-body' }, h('p', {}, plainRefusal(r)), (r.failures || []).length ? h('details', {}, h('summary', {}, 'Chi tiết kỹ thuật'), h('ul', { class: 'field-help' }, r.failures.map((f) => h('li', {}, f)))) : null)));
  }
  card.replaceWith(box);
}
function plainRefusal(r) {
  const m = r.message || '';
  if (r.code === 'fidelity_failure' && r.kind === 'html') return 'Trang HTML bảo vệ hiển thị hoặc ngắt dòng khác bản gốc trong Chromium (thường do số âm trong ngoặc, chuỗi số liệu tài chính…), nên Shield không xuất. Bản PDF không bị ảnh hưởng.';
  if (r.code === 'fidelity_failure') return 'Bản bảo vệ không giống bản gốc khi hiển thị, nên Shield không xuất tệp này.';
  if (r.code === 'missing_glyphs') return 'Font chưa có đủ chữ cho văn bản này (' + m.slice(0, 160) + '). Chọn font khác.';
  if (r.code === 'licence_refused') return 'Giấy phép của font không cho phép sửa hoặc nhúng. Chọn font khác.';
  return m || 'Không xuất được.';
}
function artifactResult(a) {
  const url = '/api/artifacts/' + a.artifact_id;
  const head = h('div', { class: 'result-head' }, h('h3', {}, a.kind === 'pdf' ? 'PDF được bảo vệ' : 'Trang HTML được bảo vệ'),
    h('div', { class: 'row' }, tag('done'), h('a', { class: 'btn primary small', href: url, download: '' }, ico('download'), 'Tải ' + a.kind.toUpperCase())));
  const gate = h('div', { class: 'gate' }, ico('check'), h('span', {}, 'Đã qua kiểm tra hiển thị: ' + (a.gate.engines || '') + '.'));
  const body = h('div', { class: 'result-body' }, gate);
  if (a.kind === 'pdf') {
    if (a.before_png && a.after_png) body.append(h('div', { class: 'compare' },
      h('figure', {}, h('img', { src: '/api/artifacts/' + a.before_png + '?inline=1', alt: 'Trang 1 dựng bằng font gốc' }), h('figcaption', {}, 'Trước: font gốc, có lớp chữ')),
      h('figure', {}, h('img', { src: '/api/artifacts/' + a.after_png + '?inline=1', alt: 'Trang 1 bản bảo vệ' }), h('figcaption', {}, 'Sau: bản bảo vệ (' + (a.pages || 1) + ' trang)'))));
    body.append(h('div', { class: 'extract' },
      h('div', {}, h('span', { class: 'field-label' }, 'PDF thường: sao chép ra đúng chữ'), h('pre', {}, (a.extract_before || '').trim() || '—')),
      h('div', {}, h('span', { class: 'field-label' }, 'Bản bảo vệ: sao chép ra thế này'), h('pre', {}, visible(a.extract_after).trim() || '(không có chữ nào trích được)'))));
  } else {
    body.append(h('iframe', { class: 'html-frame', src: url + '?inline=1', title: 'Xem trước trang HTML được bảo vệ', sandbox: '', loading: 'lazy' }),
      h('div', { class: 'extract' }, h('div', {}, h('span', { class: 'field-label' }, 'Chữ trong mã trang (đoạn đầu)'), h('pre', {}, visible(a.dom_sample))),
        h('div', {}, h('span', { class: 'field-label' }, 'Cần biết'), h('pre', {}, 'Chữ cái và số được mã hoá (▯). Dấu câu, khoảng trắng vẫn ở dạng thường để trình duyệt ngắt dòng đúng. Chế độ: ' + (a.mode || 'remap') + '.'))));
  }
  return h('div', { class: 'result' }, head, body);
}

// ------------------------------------------------------------------------------------------ library
async function viewLibrary(v, parts, params) {
  if (!caps().trace) { v.replaceChildren(h('div', { class: 'page-head' }, h('div', {}, h('span', { class: 'eyebrow' }, 'Shield Trace'), h('h1', {}, 'Thư viện tài liệu'))), upsell('trace', 'Thư viện tài liệu Trace')); return; }
  if (parts[0] === 'new') return viewNewDocument(v);
  if (parts[0]) return viewDocument(v, parts[0]);
  const docs = await api('/documents' + (params.get('archived') ? '?archived=1' : ''));
  const search = h('input', { type: 'search', class: 'input', placeholder: 'Tìm theo tên hoặc mã DOC- (phím /)', 'aria-label': 'Tìm tài liệu' });
  const grid = h('div', { class: 'doc-list' });
  const draw = () => {
    const q = search.value.toLowerCase();
    const items = docs.filter((d) => !q || d.title.toLowerCase().includes(q) || d.id.toLowerCase().includes(q));
    grid.replaceChildren(...(items.length ? items.map(docCard) : [h('div', { class: 'empty' }, h('span', {}, 'ă'), h('h3', {}, docs.length ? 'Không có tài liệu khớp' : 'Chưa có tài liệu Trace'),
      h('p', {}, 'Đăng ký một tài liệu để phát hành bản PDF có dấu riêng cho từng người nhận.'))]));
  };
  search.addEventListener('input', draw);
  v.replaceChildren(h('div', { class: 'page-head' }, h('div', {}, h('span', { class: 'eyebrow' }, 'Shield Trace'), h('h1', {}, 'Thư viện tài liệu'),
    h('p', { class: 'lead' }, 'Mỗi tài liệu có mã DOC- riêng và nhiều phiên bản. Bản phát hành gắn với một phiên bản cụ thể.')),
    h('a', { class: 'btn primary large', href: '#/library/new' }, ico('plus'), 'Tài liệu mới')),
    h('div', { class: 'row', style: 'margin-bottom:1rem' }, h('div', { style: 'flex:1;min-width:220px' }, search),
      h('a', { class: 'btn subtle', href: params.get('archived') ? '#/library' : '#/library?archived=1' }, params.get('archived') ? 'Ẩn tài liệu lưu trữ' : 'Hiện cả tài liệu lưu trữ')), grid);
  draw();
}
function docCard(d) {
  const ver = d.version;
  return h('a', { class: 'doc-card', href: '#/library/' + d.id }, h('span', { class: 'mono muted' }, d.id), h('h3', {}, d.title),
    h('span', { class: 'meta' }, plural(d.versions, 'phiên bản') + ' · ' + plural(d.releases, 'bản phát hành') + ' · cập nhật ' + fmtDate(d.updated)),
    h('span', { class: 'foot' }, ver ? capTag(ver.capacity) : h('span', { class: 'tag info' }, 'Chưa có phiên bản sẵn sàng'), d.archived ? h('span', { class: 'tag' }, 'Lưu trữ') : null));
}
function capTag(c) { return h('span', { class: 'tag ' + ({ good: 'ok', tight: 'warn', insufficient: 'bad' }[c.level] || '') }, c.label); }
function capMeter(c) {
  const pct = c.positions ? Math.min(100, Math.round(c.positions / 8)) : 0;
  return h('div', {}, h('div', { class: 'meter ' + c.level }, h('span', { style: 'width:' + pct + '%' })), h('small', { class: 'muted' }, c.label + (c.help ? ' — ' + c.help : '')));
}
function versionForm(onDone, submitLabel, extra) {
  const st = { mode: 'text' };
  const note = h('input', { class: 'input', maxlength: '300', placeholder: 'Ví dụ: sửa lỗi chính tả chương 2', 'aria-label': 'Ghi chú phiên bản' });
  const warn = h('div'); const prog = h('div');
  const go = h('button', { class: 'btn primary', type: 'button' }, submitLabel);
  go.addEventListener('click', async () => {
    warn.replaceChildren();
    try {
      const ups = sourcePayload(st);
      if (ups && ups.length > 1) throw new ApiError(400, { message: 'Một phiên bản dùng một tài liệu.' });
      go.disabled = true;
      const body = Object.assign({ source: ups ? { upload_id: ups[0] } : { text: st.text }, font_id: st.font_id, note: note.value }, extra ? extra() : {});
      const r = await onDone(body);
      const card = jobCard('Đăng ký tài liệu Trace'); prog.replaceChildren(card);
      const j = await watchJob(r.job_id, card.update);
      if (j.status === 'done') { toast('Đã đăng ký phiên bản'); location.hash = '#/library/' + (r.document_id || j.meta.document_id); }
      else { prog.replaceChildren(errBox(j.error || (j.result && j.result.error) || { message: 'Không đăng ký được' })); go.disabled = false; }
    } catch (e) { warn.replaceChildren(errBox(e)); go.disabled = false; }
  });
  return h('div', {}, h('section', { class: 'panel step' }, h('span', { class: 'step-n' }, '1'), h('div', { class: 'step-body' }, h('h2', {}, 'Nội dung'), sourceSection(st, { multiple: false }))),
    h('section', { class: 'panel step' }, h('span', { class: 'step-n' }, '2'), h('div', { class: 'step-body' }, h('h2', {}, 'Font'), fontSection(st))),
    h('section', { class: 'panel step' }, h('span', { class: 'step-n' }, '3'), h('div', { class: 'step-body' }, h('h2', {}, 'Đăng ký'),
      h('label', { class: 'field-label' }, 'Ghi chú phiên bản'), note,
      h('p', { class: 'field-help' }, 'Shield dựng tài liệu ở chế độ unit với dấu yshift và mã Tardos, rồi đo số vị trí mang dấu. Cần ít nhất ' + S.me.trace_min_positions + ' vị trí (khoảng 100 từ) để phát hành.'),
      warn, h('div', { class: 'row' }, go), prog)));
}
function viewNewDocument(v) {
  const title = h('input', { class: 'input', maxlength: '160', placeholder: 'Ví dụ: Sổ tay biên tập — bản đọc thử', 'aria-label': 'Tên tài liệu', required: true });
  v.replaceChildren(h('div', { class: 'page-head' }, h('div', {}, h('a', { class: 'text-btn', href: '#/library' }, ico('back'), 'Thư viện'), h('h1', {}, 'Tài liệu Trace mới'),
    h('p', { class: 'lead' }, 'Đăng ký văn bản và font một lần; sau đó phát hành bao nhiêu bản tuỳ ý, mỗi bản mang dấu riêng.'))),
    h('section', { class: 'panel' }, h('label', { class: 'field-label' }, 'Tên tài liệu'), title),
    versionForm((body) => { if (!title.value.trim()) throw new ApiError(400, { message: 'Đặt tên cho tài liệu.' }); return api('/documents', { method: 'POST', json: Object.assign(body, { title: title.value }) }); }, 'Đăng ký tài liệu'));
}
async function viewDocument(v, id) {
  const d = await api('/documents/' + id);
  const st = d.stats || {};
  const verList = h('div');
  for (const ver of d.versions) {
    const cur = ver.id === d.current_version;
    verList.append(h('div', { class: 'version' },
      ver.preview_artifact ? h('img', { src: '/api/artifacts/' + ver.preview_artifact + '?inline=1', alt: 'Trang đầu phiên bản ' + ver.number }) : h('div', { class: 'thumb-empty' }),
      h('div', {}, h('div', { class: 'row' }, h('b', {}, 'Phiên bản ' + ver.number), cur ? h('span', { class: 'tag info' }, 'Đang dùng') : null, tag(ver.status), copyBtn(ver.id)),
        h('div', { class: 'muted' }, (ver.font_family || '') + ' · ' + plural(ver.words, 'từ') + ' · ' + fmtDate(ver.created) + (ver.note ? ' · ' + ver.note : '')),
        ver.status === 'ready' || ver.status === 'insufficient' ? capMeter(ver.capacity) : null,
        ver.status === 'failed' ? h('div', { class: 'notice error' }, ((ver.error && JSON.parse(ver.error).message) || 'Đăng ký không thành công')) : null),
      h('div', { class: 'cell-actions' },
        ver.status === 'ready' ? h('a', { class: 'btn primary small', href: '#/trace?version=' + ver.id }, 'Phát hành') : null,
        ver.status === 'ready' && !cur ? h('button', { class: 'btn small', type: 'button', onclick: async () => { await api('/documents/' + id + '/current', { method: 'POST', json: { version_id: ver.id } }); route(); } }, 'Dùng bản này') : null)));
  }
  const newVer = h('div');
  const nvBtn = h('button', { class: 'btn', type: 'button', onclick: () => { nvBtn.hidden = true; newVer.replaceChildren(h('h2', { style: 'margin:1rem 0' }, 'Phiên bản mới'), versionForm((body) => api('/documents/' + id + '/versions', { method: 'POST', json: body }).then((r) => Object.assign(r, { document_id: id })), 'Đăng ký phiên bản')); } }, ico('plus'), 'Phiên bản mới');
  v.replaceChildren(h('div', { class: 'page-head' }, h('div', {}, h('a', { class: 'text-btn', href: '#/library' }, ico('back'), 'Thư viện'), h('h1', {}, d.title),
    h('p', { class: 'muted row' }, copyBtn(d.id), 'tạo ' + fmtDate(d.created), d.archived ? h('span', { class: 'tag' }, 'Lưu trữ') : null)),
    h('div', { class: 'project-actions' }, d.current_version ? h('a', { class: 'btn primary', href: '#/trace?version=' + d.current_version }, 'Phát hành bản mới') : null,
      h('a', { class: 'btn', href: '#/copies?document=' + d.id }, 'Xem bản phát hành'),
      canOperate() ? h('button', { class: 'btn subtle', type: 'button', onclick: async () => {
        if (!d.archived && !await confirmDialog('Lưu trữ tài liệu?', 'Tài liệu ẩn khỏi danh sách; các bản đã phát hành vẫn đối chiếu được.', 'Lưu trữ')) return;
        await api('/documents/' + id + '/archive', { method: 'POST', json: { archived: !d.archived } }); route(); } }, d.archived ? 'Bỏ lưu trữ' : 'Lưu trữ') : null)),
    h('div', { class: 'stats' }, h('div', {}, h('small', {}, 'Phiên bản'), h('strong', {}, d.versions.length)), h('div', {}, h('small', {}, 'Sẵn sàng'), h('strong', {}, st.ready || 0)),
      h('div', {}, h('small', {}, 'Đã giao'), h('strong', {}, st.delivered || 0)), h('div', {}, h('small', {}, 'Bị từ chối / thu hồi'), h('strong', {}, (st.refused || 0) + (st.withdrawn || 0)))),
    h('div', { class: 'section-head' }, h('h2', {}, 'Phiên bản'), nvBtn), verList, newVer);
}

// ------------------------------------------------------------------------------------------ trace (distribution)
async function viewTrace(v, parts, params) {
  const head = h('div', { class: 'page-head' }, h('div', {}, h('span', { class: 'eyebrow' }, 'Shield Trace'), h('h1', {}, 'Phát hành bản có dấu'),
    h('p', { class: 'lead' }, 'Mỗi người nhận có một bản PDF riêng với mã CPY- riêng. Tên, email, số tiền chỉ lưu ở đây để bạn tra cứu, không nằm trong dấu.')));
  if (!caps().trace) { v.replaceChildren(head, upsell('trace', 'Phát hành bản có dấu Trace')); return; }
  const docs = (await api('/documents')).filter((d) => d.current_version);
  if (!docs.length) { v.replaceChildren(head, h('div', { class: 'empty' }, h('span', {}, 'ă'), h('h3', {}, 'Chưa có tài liệu sẵn sàng'), h('p', {}, 'Đăng ký tài liệu trong Thư viện trước.'), h('p', {}, h('a', { class: 'btn primary', href: '#/library/new' }, 'Tài liệu mới')))); return; }
  const want = params.get('version');
  const verOpts = [];
  for (const d of docs) verOpts.push({ value: d.current_version, label: d.title, hint: 'v' + (d.version ? d.version.number : '?') });
  let vid = want || verOpts[0].value;
  if (want && !verOpts.find((o) => o.value === want)) verOpts.unshift({ value: want, label: 'Phiên bản ' + want.slice(0, 13) + '…', hint: '' });
  const capBox = h('div'); const form = h('div'); const out = h('div', { 'aria-live': 'polite' });
  const pick = picker(verOpts, vid, (x) => { vid = x; drawCap(); });
  async function drawCap() {
    const d = docs.find((x) => x.current_version === vid);
    capBox.replaceChildren(d && d.version ? capMeter(d.version.capacity) : h('p', { class: 'muted' }, 'Phiên bản đã chọn'));
  }
  drawCap();
  let mode = 'one';
  const drawForm = () => { form.replaceChildren(mode === 'one' ? oneForm() : csvForm()); };
  const issue = async (recipients) => {
    const card = jobCard('Phát hành ' + plural(recipients.length, 'bản')); out.prepend(card);
    const r = await api('/versions/' + vid + '/releases', { method: 'POST', json: { recipients }, idem: newKey() });
    const j = await watchJob(r.job_id, card.update);
    card.replaceWith(await batchResult(r.batch_id, j));
  };
  function oneForm() {
    const f = {};
    const field = (k, label, ph, type = 'text') => { const i = h('input', { class: 'input', type, placeholder: ph, 'aria-label': label }); i.addEventListener('input', () => (f[k] = i.value)); return h('label', { class: 'field' }, label, i); };
    const warn = h('div');
    const go = h('button', { class: 'btn primary', type: 'button' }, 'Phát hành 1 bản');
    go.addEventListener('click', async () => { warn.replaceChildren(); go.disabled = true; try { await issue([f]); } catch (e) { warn.replaceChildren(errBox(e)); } go.disabled = false; });
    return h('div', {}, h('div', { class: 'field-row' }, field('recipient_ref', 'Mã người nhận', 'Tự đặt nếu để trống (R-0001…)'), field('recipient_name', 'Tên (chỉ lưu ở đây)', 'Nguyễn Văn A'),
      field('recipient_contact', 'Liên hệ (chỉ lưu ở đây)', 'email hoặc số điện thoại'), field('order_ref', 'Mã đơn hàng', 'DH-…'), field('amount', 'Số tiền (đồng)', '149000'), field('paid_at', 'Thời gian thanh toán', '2026-12-11 09:30')),
      h('p', { class: 'field-help' }, 'Không bắt buộc có đơn hàng. Dữ liệu cá nhân được xoá sau thời hạn lưu trong Thiết lập.'), warn, h('div', { class: 'row' }, go));
  }
  function csvForm() {
    if (!caps()['trace.csv']) return upsell('trace', 'Phát hành hàng loạt từ CSV');
    const prev = h('div');
    return h('div', {}, dropzone({ accept: '.csv,text/csv', title: 'Thả tệp CSV danh sách người nhận', help: 'Dòng đầu là tên cột: ma_nguoi_nhan, ten, email, ma_don, so_tien, thoi_gian · tối đa ' + caps()['trace.batch_max'] + ' dòng', onFiles: async ([file]) => {
      const fd = new FormData(); fd.append('file', file);
      try {
        const r = await api('/releases/csv', { method: 'POST', form: fd });
        const go = h('button', { class: 'btn primary', type: 'button', disabled: r.errors.length || !r.rows.length ? true : null }, 'Phát hành ' + plural(r.rows.length, 'bản'));
        go.addEventListener('click', async () => { go.disabled = true; try { await issue(r.rows); prev.replaceChildren(); } catch (e) { prev.append(errBox(e)); go.disabled = false; } });
        prev.replaceChildren(r.errors.length ? h('div', { class: 'notice error' }, h('b', {}, 'Cần sửa CSV: '), r.errors.join('; ')) : null,
          h('div', { class: 'table-wrap', style: 'margin:.8rem 0' }, h('table', { class: 'data' }, h('thead', {}, h('tr', {}, ['Mã người nhận', 'Tên', 'Liên hệ', 'Mã đơn', 'Số tiền'].map((x) => h('th', {}, x)))),
            h('tbody', {}, r.rows.slice(0, 50).map((x) => h('tr', {}, h('td', {}, x.recipient_ref), h('td', {}, x.recipient_name), h('td', {}, x.recipient_contact), h('td', {}, x.order_ref), h('td', { class: 'num' }, fmtMoney(x.amount))))))),
          r.rows.length > 50 ? h('p', { class: 'muted' }, '… và ' + (r.rows.length - 50) + ' dòng nữa') : null, h('div', { class: 'row' }, go));
      } catch (e) { prev.replaceChildren(errBox(e)); }
    } }), prev);
  }
  v.replaceChildren(head, h('div', { class: 'layout-side' }, h('div', {},
    h('section', { class: 'panel step' }, h('span', { class: 'step-n' }, '1'), h('div', { class: 'step-body' }, h('h2', {}, 'Tài liệu'), pick, h('div', { style: 'height:.5rem' }), capBox)),
    h('section', { class: 'panel step' }, h('span', { class: 'step-n' }, '2'), h('div', { class: 'step-body' }, h('h2', {}, 'Người nhận'),
      segmented([['one', 'Một bản'], ['csv', 'Hàng loạt từ CSV']], mode, (x) => { mode = x; drawForm(); }), h('div', { style: 'height:.8rem' }), form)), out),
    h('aside', { class: 'side-sticky' }, h('section', { class: 'panel' }, h('h3', {}, 'Trước khi gửi'), h('ul', { class: 'limits' },
      h('li', { class: 'yes' }, ico('check'), h('span', {}, 'Mỗi bản được kiểm hiển thị (MuPDF) và kiểm đúng từng byte trước khi cho tải.')),
      h('li', { class: 'yes' }, ico('check'), h('span', {}, 'Mã CPY- ngẫu nhiên, không lặp lại kể cả khi thử lại hay khôi phục sao lưu.')),
      h('li', { class: 'no' }, ico('x'), h('span', {}, 'Người nhận cố tình có thể gỡ dấu của chính bản mình. Từ 5 bản trộn lại trở lên không đảm bảo nhận ra.')),
      h('li', { class: 'no' }, ico('x'), h('span', {}, 'Bản chưa tải xuống có thể thu hồi; bản đã giao thì không.')))))));
  drawForm();
}
async function batchResult(bid, job) {
  const b = await api('/batches/' + bid);
  const rows = await api('/releases?batch=' + bid);
  const box = h('div', { class: 'result' }, h('div', { class: 'result-head' }, h('h3', {}, 'Lượt phát hành ' + bid),
    h('div', { class: 'row' }, tag(b.status), b.done ? h('a', { class: 'btn primary small', href: '/api/batches/' + bid + '/zip' }, ico('download'), 'Tải ZIP (' + b.done + ')') : null)),
    h('div', { class: 'result-body' }, b.failed ? h('div', { class: 'notice' }, b.failed + ' bản không được phát hành (đã kiểm và từ chối, không có tệp nào sai được giao).') : null,
      job && job.error && !b.done ? errBox(job.error) : null, releaseTable(rows, { compact: true })));
  return box;
}
function releaseTable(rows, { compact } = {}) {
  if (!rows.length) return h('div', { class: 'empty' }, h('span', {}, 'ă'), h('h3', {}, 'Chưa có bản phát hành'), h('p', {}, 'Phát hành từ trang Truy vết.'));
  return h('div', { class: 'table-wrap stack-wrap' }, h('table', { class: 'data stack' },
    h('thead', {}, h('tr', {}, ['Mã bản', compact ? null : 'Tài liệu', 'Người nhận', 'Đơn hàng', 'Trạng thái', 'Ngày', ''].filter((x) => x !== null).map((x) => h('th', {}, x)))),
    h('tbody', {}, rows.map((r) => h('tr', {},
      h('td', { class: 'id', 'data-label': 'Mã bản' }, h('a', { href: '#/copies/' + r.id }, r.id)),
      compact ? null : h('td', { class: 'doc', 'data-label': 'Tài liệu' }, h('div', { class: 'clip', title: r.document_title }, r.document_title), h('div', { class: 'muted' }, 'phiên bản ' + r.version_number)),
      h('td', { class: 'who', 'data-label': 'Người nhận' }, h('div', { class: 'clip', title: r.recipient_ref }, r.recipient_ref),
        r.recipient_name ? h('div', { class: 'muted clip', title: r.recipient_name }, r.recipient_name) : null),
      h('td', { class: 'nowrap', 'data-label': 'Đơn hàng' }, h('div', { class: 'clip', title: r.order_ref || '' }, r.order_ref || '—'), r.amount ? h('div', { class: 'muted' }, fmtMoney(r.amount)) : null),
      h('td', { class: 'nowrap', 'data-label': 'Trạng thái' }, tag(r.status)), h('td', { class: 'muted nowrap', 'data-label': 'Ngày' }, fmtDate(r.issued || r.created)),
      h('td', {}, h('div', { class: 'cell-actions' }, ['ready', 'delivered'].includes(r.status) ? h('a', { class: 'btn small', href: '/api/releases/' + r.id + '/file', title: 'Tải PDF ' + r.id }, ico('download'), 'PDF') : null)))))));
}

// ------------------------------------------------------------------------------------------ copies
async function viewCopies(v, parts, params) {
  const head = h('div', { class: 'page-head' }, h('div', {}, h('span', { class: 'eyebrow' }, 'Shield Trace'), h('h1', {}, 'Bản phát hành'),
    h('p', { class: 'lead' }, 'Tra cứu theo mã CPY-, mã người nhận hoặc mã đơn. Mỗi lần tải xuống đều được ghi vào nhật ký.')));
  if (!caps().trace) { v.replaceChildren(head, upsell('trace', 'Quản lý bản phát hành')); return; }
  if (parts[0]) return viewCopy(v, parts[0]);
  const search = h('input', { type: 'search', class: 'input', placeholder: 'Tìm mã bản, người nhận, đơn hàng', title: 'Phím tắt: /', 'aria-label': 'Tìm bản phát hành' });
  search.value = params.get('q') || '';
  let status = params.get('status') || '';
  const list = h('div');
  const draw = async () => {
    list.replaceChildren(h('div', { class: 'skeleton' }));
    const q = new URLSearchParams({ q: search.value, status, document: params.get('document') || '' });
    try { list.replaceChildren(releaseTable(await api('/releases?' + q))); } catch (e) { list.replaceChildren(errBox(e)); }
  };
  let t; search.addEventListener('input', () => { clearTimeout(t); t = setTimeout(draw, 250); });
  const lookup = h('input', { class: 'input mono', placeholder: 'CPY-XXXX-XXXX-XXXX-XXXX-X', 'aria-label': 'Tra mã bản phát hành' });
  const lookOut = h('div');
  const lookGo = async () => { lookOut.replaceChildren(); try { const r = await api('/lookup?id=' + encodeURIComponent(lookup.value)); location.hash = '#/copies/' + r.id; } catch (e) { lookOut.replaceChildren(errBox(e)); } };
  lookup.addEventListener('keydown', (e) => { if (e.key === 'Enter') lookGo(); });
  const batches = await api('/batches');
  v.replaceChildren(head,
    h('section', { class: 'panel' }, h('h3', {}, 'Tra cứu mã Trace'), h('div', { class: 'row' }, h('div', { style: 'flex:1;min-width:240px' }, lookup), h('button', { class: 'btn', type: 'button', onclick: lookGo }, 'Tra cứu')), lookOut),
    h('div', { class: 'row', style: 'margin-bottom:1rem' }, h('div', { style: 'flex:1;min-width:240px' }, search),
      segmented([['', 'Tất cả'], ['ready', 'Sẵn sàng'], ['delivered', 'Đã giao'], ['refused', 'Bị từ chối'], ['withdrawn', 'Thu hồi']], status, (x) => { status = x; draw(); }),
      h('a', { class: 'btn subtle', href: '/api/releases/export.csv' + (params.get('document') ? '?document=' + params.get('document') : '') }, ico('download'), 'Xuất CSV')),
    params.get('document') ? h('p', { class: 'muted' }, 'Đang lọc theo tài liệu ', h('span', { class: 'mono' }, params.get('document')), ' · ', h('a', { class: 'text-btn', href: '#/copies' }, 'bỏ lọc')) : null,
    list,
    h('div', { class: 'section-head', style: 'margin-top:1.6rem' }, h('h2', {}, 'Các lượt phát hành')),
    batches.length ? h('div', { class: 'table-wrap stack-wrap' }, h('table', { class: 'data stack' }, h('thead', {}, h('tr', {}, ['Lượt', 'Tài liệu', 'Số bản', 'Sẵn sàng', 'Từ chối', 'Trạng thái', 'Ngày', ''].map((x) => h('th', {}, x)))),
      h('tbody', {}, batches.map((b) => h('tr', {}, h('td', { class: 'id', 'data-label': 'Lượt' }, b.id),
        h('td', { class: 'doc', 'data-label': 'Tài liệu' }, h('div', { class: 'clip', title: b.document_title }, b.document_title), h('div', { class: 'muted' }, 'phiên bản ' + b.version_number)),
        h('td', { class: 'num', 'data-label': 'Số bản' }, b.count),
        h('td', { class: 'num', 'data-label': 'Sẵn sàng' }, b.done), h('td', { class: 'num', 'data-label': 'Từ chối' }, b.failed), h('td', { class: 'nowrap', 'data-label': 'Trạng thái' }, tag(b.status)), h('td', { class: 'muted nowrap', 'data-label': 'Ngày' }, fmtDate(b.created)),
        h('td', {}, h('div', { class: 'cell-actions' }, h('a', { class: 'btn small', href: '#/copies?q=&batch=' + b.id, onclick: (e) => { e.preventDefault(); list.replaceChildren(h('div', { class: 'skeleton' })); api('/releases?batch=' + b.id).then((r) => list.replaceChildren(releaseTable(r))); } }, 'Xem'),
          b.done ? h('a', { class: 'btn small', href: '/api/batches/' + b.id + '/zip' }, 'ZIP') : null))))))) : h('p', { class: 'muted' }, 'Chưa có lượt phát hành.'));
  draw();
}
async function viewCopy(v, id) {
  const r = await api('/releases/' + id);
  const act = h('div', { class: 'project-actions' });
  if (['ready', 'delivered'].includes(r.status)) act.append(h('a', { class: 'btn primary', href: '/api/releases/' + id + '/file' }, ico('download'), 'Tải PDF'));
  if (r.status === 'ready') act.append(h('button', { class: 'btn', type: 'button', onclick: async () => { await api('/releases/' + id + '/delivered', { method: 'POST' }); toast('Đã đánh dấu đã giao'); route(); } }, 'Đánh dấu đã giao'));
  if (r.status === 'ready' && canOperate()) act.append(h('button', { class: 'btn subtle danger-text', type: 'button', onclick: async () => {
    if (!await confirmDialog('Thu hồi bản này?', 'Chỉ thu hồi được bản chưa tải xuống. Bản thu hồi không bao giờ bị chỉ ra khi đối chiếu.', 'Thu hồi', true)) return;
    try { await api('/releases/' + id + '/withdraw', { method: 'POST' }); toast('Đã thu hồi'); route(); } catch (e) { toast(e.message, 6000); } } }, 'Thu hồi'));
  const row = (k, val) => h('tr', {}, h('th', { scope: 'row' }, k), h('td', {}, val));
  v.replaceChildren(h('div', { class: 'page-head' }, h('div', {}, h('a', { class: 'text-btn', href: '#/copies' }, ico('back'), 'Bản phát hành'), h('h1', { class: 'mono', style: 'font-size:24px' }, r.id),
    h('p', { class: 'row' }, tag(r.status), copyBtn(r.id, 'Sao chép mã'))), act),
    h('div', { class: 'table-wrap' }, h('table', { class: 'data' }, h('tbody', {},
      row('Tài liệu', h('a', { href: '#/library/' + r.document_id }, r.document_title + ' · phiên bản ' + r.version_number)),
      row('Mã người nhận', r.recipient_ref), row('Tên', r.recipient_name || (r.contact_purged ? '(đã xoá theo thời hạn lưu)' : '—')),
      row('Liên hệ', r.recipient_contact || '—'), row('Mã đơn hàng', r.order_ref || '—'), row('Số tiền', fmtMoney(r.amount)),
      row('Thời gian thanh toán', r.paid_at || '—'), row('Lượt phát hành', r.batch_id || '—'), row('Phát hành lúc', fmtDate(r.issued)),
      row('Đã giao', fmtDate(r.delivered)), r.error ? row('Lý do', r.error) : null))),
    h('p', { class: 'field-help' }, 'Dấu trong tệp PDF không chứa tên, liên hệ hay số tiền: chỉ mã ngẫu nhiên của bản này liên kết tới các thông tin trên.'));
}

// ------------------------------------------------------------------------------------------ verify
async function viewVerify(v) {
  const head = h('div', { class: 'page-head' }, h('div', {}, h('span', { class: 'eyebrow' }, 'Shield Trace'), h('h1', {}, 'Đối chiếu bản nghi vấn'),
    h('p', { class: 'lead' }, 'Thả tệp PDF hoặc ảnh chụp trang bạn tìm thấy. Shield đọc dấu và cho biết nó khớp bản phát hành nào, hoặc chưa đủ bằng chứng.')));
  if (!caps().verify) { v.replaceChildren(head, upsell('verify', 'Đối chiếu bản nghi vấn')); return; }
  if (!canOperate()) { v.replaceChildren(head, h('div', { class: 'notice info' }, 'Chỉ chủ hoặc người vận hành của không gian làm việc mới đối chiếu được. Kết quả đối chiếu là thông tin nhạy cảm.')); return; }
  const docs = (await api('/documents')).filter((d) => d.current_version);
  const items = [];
  for (const d of docs) { const full = await api('/documents/' + d.id); for (const ver of full.versions.filter((x) => x.status === 'ready')) items.push({ value: ver.id, label: d.title + ' · v' + ver.number, hint: ver.id === d.current_version ? 'đang dùng' : '' }); }
  if (!items.length) { v.replaceChildren(head, h('div', { class: 'empty' }, h('span', {}, 'ă'), h('h3', {}, 'Chưa có tài liệu để đối chiếu'), h('p', {}, 'Phát hành ít nhất một bản trước.'))); return; }
  let vid = items[0].value, file = null;
  const pages = h('input', { class: 'input', value: '1', 'aria-label': 'Trang trong ảnh', placeholder: '1 hoặc 1,2,3' });
  const fileBox = h('div'); const out = h('div', { 'aria-live': 'polite' });
  const go = h('button', { class: 'btn primary large', type: 'button', disabled: true }, ico('verify'), 'Đối chiếu');
  const isImg = () => file && /\.(png|jpe?g)$/i.test(file.name);
  const pageField = h('label', { class: 'field', hidden: true }, 'Ảnh chụp là trang số mấy của tài liệu?', pages, h('small', { class: 'muted' }, 'Thử nhiều trang (vd. 1,2,3) thì ngưỡng nhận nhầm được chia đều, nên cần nhiều dấu hơn.'));
  const dz = dropzone({ accept: '.pdf,.png,.jpg,.jpeg', title: 'Thả tệp nghi vấn', help: 'PDF hoặc ảnh PNG/JPEG chụp trang PDF · ảnh nên rõ nét, không thu nhỏ', onFiles: ([f]) => {
    file = f; fileBox.replaceChildren(h('p', { class: 'row' }, ico('file'), f.name, h('span', { class: 'muted' }, Math.round(f.size / 1024) + ' KB'))); go.disabled = false; pageField.hidden = !isImg(); } });
  go.addEventListener('click', async () => {
    go.disabled = true; out.replaceChildren();
    const fd = new FormData(); fd.append('file', file); fd.append('version_id', vid); fd.append('pages', isImg() ? pages.value : '1');
    try {
      const r = await api('/verify', { method: 'POST', form: fd });
      if (r.repeated) { out.replaceChildren(h('div', { class: 'notice info' }, 'Tệp này đã được đối chiếu với phiên bản này: Shield trả lại kết quả cũ (mỗi tệp một quyết định).'), verdictCard(r)); }
      else {
        const card = jobCard('Đối chiếu ' + file.name); out.replaceChildren(card);
        await watchJob(r.job_id, card.update);
        out.replaceChildren(verdictCard(await api('/verifications/' + r.verification_id)));
      }
      drawHistory();
    } catch (e) { out.replaceChildren(errBox(e)); }
    go.disabled = false;
  });
  const hist = h('div');
  async function drawHistory() {
    const rows = await api('/verifications');
    hist.replaceChildren(rows.length ? h('div', { class: 'table-wrap' }, h('table', { class: 'data' }, h('thead', {}, h('tr', {}, ['Lượt', 'Tài liệu', 'Loại tệp', 'Kết quả', 'Bản khớp', 'Lúc'].map((x) => h('th', {}, x)))),
      h('tbody', {}, rows.map((r) => h('tr', {}, h('td', { class: 'id' }, h('a', { href: '#', onclick: async (e) => { e.preventDefault(); out.replaceChildren(verdictCard(await api('/verifications/' + r.id))); out.scrollIntoView({ behavior: 'smooth' }); } }, r.id)),
        h('td', {}, r.document_title), h('td', {}, r.evidence_kind === 'pdf' ? 'PDF' : 'Ảnh'), h('td', {}, decisionTag(r.decision, r.status)),
        h('td', { class: 'id' }, r.matched_copy_id ? h('a', { href: '#/copies/' + r.matched_copy_id }, r.matched_copy_id) : '—'), h('td', { class: 'muted' }, fmtDate(r.created))))))) : h('p', { class: 'muted' }, 'Chưa có lượt đối chiếu.'));
  }
  v.replaceChildren(head, h('div', { class: 'layout-side' }, h('div', {},
    h('section', { class: 'panel step' }, h('span', { class: 'step-n' }, '1'), h('div', { class: 'step-body' }, h('h2', {}, 'Tài liệu gốc'), picker(items, vid, (x) => (vid = x)))),
    h('section', { class: 'panel step' }, h('span', { class: 'step-n' }, '2'), h('div', { class: 'step-body' }, h('h2', {}, 'Tệp nghi vấn'), dz, fileBox, pageField, h('div', { class: 'row' }, go))), out),
    h('aside', { class: 'side-sticky' }, h('section', { class: 'panel' }, h('h3', {}, 'Đọc kết quả thế nào'), h('ul', { class: 'limits' },
      h('li', { class: 'yes' }, ico('check'), h('span', {}, '“Khớp một bản phát hành”: xác suất nhận nhầm không quá 1 phần triệu.')),
      h('li', { class: 'no' }, ico('x'), h('span', {}, 'Kết quả chỉ ra bản phát hành, không chứng minh ai làm rò rỉ.')),
      h('li', { class: 'no' }, ico('x'), h('span', {}, '“Chưa đủ bằng chứng” không có nghĩa là vô can: tệp có thể đã bị chỉnh, thu nhỏ hoặc quá ngắn.')),
      h('li', { class: 'no' }, ico('x'), h('span', {}, 'Ảnh thu nhỏ, ảnh điện thoại, bản in–quét: chưa đo thật, thường ra “chưa đủ bằng chứng”.')))))),
    h('div', { class: 'section-head', style: 'margin-top:1.6rem' }, h('h2', {}, 'Lịch sử đối chiếu')), hist);
  drawHistory();
}
function decisionTag(d, status) {
  if (status === 'running') return tag('running');
  if (status === 'failed') return tag('failed');
  if (d === 'copy identified') return h('span', { class: 'tag info' }, 'Khớp một bản');
  if (d && d.startsWith('several')) return h('span', { class: 'tag warn' }, 'Khớp nhiều bản');
  return h('span', { class: 'tag warn' }, 'Chưa đủ bằng chứng');
}
function verdictCard(r) {
  if (r.status === 'failed') return errBox((r.result && r.result.error) || { message: 'Không đối chiếu được tệp này' });
  const res = r.result || {};
  const hit = res.decision === 'copy identified';
  const title = hit ? 'Khớp bản phát hành ' + (res.matched[0] || {}).id : res.decision && res.decision.startsWith('several') ? 'Khớp nhiều bản phát hành' : 'Chưa đủ bằng chứng';
  return h('div', { class: 'verdict ' + (hit ? 'hit' : 'none') }, h('span', { class: 'eyebrow' }, 'Kết quả đối chiếu · ' + r.id), h('h3', {}, title), h('p', {}, res.explain || ''),
    (res.matched || []).length ? h('div', { class: 'table-wrap', style: 'margin-top:.8rem' }, h('table', { class: 'data' }, h('tbody', {}, res.matched.map((m) => h('tr', {},
      h('td', { class: 'id' }, h('a', { href: '#/copies/' + m.id }, m.id)), h('td', {}, 'Người nhận ' + m.recipient_ref), h('td', {}, m.order_ref || '—'), h('td', {}, tag(m.status))))))) : null,
    h('p', { class: 'muted' }, 'Phạm vi bằng chứng: đọc được ' + (res.positions_observed ?? '?') + ' / ' + (res.positions_total ?? '?') + ' vị trí dấu' + (res.pages_tried && res.pages_tried[0] !== null ? ' · trang thử: ' + res.pages_tried.map((p) => p + 1).join(', ') : '') + '.'),
    h('ul', { class: 'caveats' }, h('li', {}, 'Kết quả chỉ xác định bản phát hành liên quan; không tự động kết luận người nhận là người làm rò rỉ.'), h('li', {}, 'Người có ý đồ có thể gỡ hoặc làm hỏng dấu; khi đó Shield trả “chưa đủ bằng chứng”, không chỉ nhầm.')));
}

// ------------------------------------------------------------------------------------------ activity
const ACTIONS = { login: 'Đăng nhập', 'protect.start': 'Bắt đầu bảo vệ tài liệu', 'protect.done': 'Đã tạo tệp bảo vệ', 'protect.refused': 'Bảo vệ bị từ chối',
  'upload.create': 'Tải tài liệu lên', 'font.upload': 'Tải font lên', 'font.delete': 'Xoá font', 'document.create': 'Tạo tài liệu Trace', 'version.create': 'Tạo phiên bản',
  'version.ready': 'Phiên bản sẵn sàng', 'version.insufficient': 'Phiên bản quá ngắn để truy vết', 'version.failed': 'Đăng ký phiên bản không thành công',
  'document.archive': 'Lưu trữ tài liệu', 'document.unarchive': 'Bỏ lưu trữ', 'document.current_version': 'Đổi phiên bản đang dùng', 'release.issue': 'Phát hành',
  'release.batch_done': 'Xong lượt phát hành', 'release.download': 'Tải bản phát hành', 'release.delivered': 'Đánh dấu đã giao', 'release.withdraw': 'Thu hồi bản phát hành',
  'release.export': 'Xuất danh sách bản phát hành', 'verify.start': 'Bắt đầu đối chiếu', 'verify.done': 'Đối chiếu xong', 'settings.update': 'Đổi thiết lập',
  'billing.sandbox_plan': 'Đổi gói (sandbox)', 'billing.sandbox_credits': 'Nạp credit thử', 'api_key.create': 'Tạo khoá API', 'api_key.revoke': 'Thu hồi khoá API',
  'backup.create': 'Sao lưu', 'job.cancel': 'Huỷ tác vụ', 'artifact.download': 'Tải tệp', 'artifact.view': 'Xem tệp' };
async function viewActivity(v) {
  const list = h('ul', { class: 'activity-list' });
  let last = null;
  const more = h('button', { class: 'btn', type: 'button' }, 'Xem thêm');
  const load = async () => {
    const rows = await api('/activity?limit=100' + (last ? '&before=' + last : ''));
    for (const a of rows) {
      const d = a.detail || {};
      const extra = d.decision ? ' · ' + (d.decision === 'copy identified' ? 'khớp một bản' : d.decision.startsWith('several') ? 'khớp nhiều bản' : 'chưa đủ bằng chứng') : d.count ? ' · ' + d.count + ' bản' : d.ready !== undefined ? ' · ' + d.ready + ' sẵn sàng, ' + d.refused + ' từ chối' : d.plan ? ' · ' + d.plan : '';
      list.append(h('li', {}, h('time', {}, fmtDate(a.at)), h('span', {}, h('b', {}, ACTIONS[a.action] || a.action), extra, ' ', a.object_id ? h('span', { class: 'mono muted' }, a.object_id) : null, h('div', { class: 'who' }, a.user_name || '—', d.via === 'api' ? ' · qua API' : ''))));
      last = a.id;
    }
    more.hidden = rows.length < 100;
    if (!list.children.length) list.replaceWith(h('div', { class: 'empty' }, h('span', {}, 'ă'), h('h3', {}, 'Chưa có hoạt động')));
  };
  more.addEventListener('click', load);
  v.replaceChildren(h('div', { class: 'page-head' }, h('div', {}, h('span', { class: 'eyebrow' }, 'Nhật ký'), h('h1', {}, 'Hoạt động'),
    h('p', { class: 'lead' }, 'Ai làm gì, với mã nào, lúc nào. Nhật ký không ghi nội dung tài liệu, tên người nhận hay khoá.'))), h('section', { class: 'panel' }, list, h('div', { class: 'row', style: 'margin-top:1rem' }, more)));
  await load();
}

// ------------------------------------------------------------------------------------------ settings
async function viewSettings(v) {
  const owner = S.me.role === 'owner';
  const ws = S.me.workspace;
  const sec = (title, ...kids) => h('section', { class: 'panel' }, h('h2', {}, title), ...kids);
  const name = h('input', { class: 'input', value: ws.name, maxlength: '80', 'aria-label': 'Tên không gian làm việc', disabled: !owner || null });
  const ret = h('input', { class: 'input', type: 'number', min: '30', max: '3650', value: ws.settings.retention_days || 365, 'aria-label': 'Số ngày lưu', disabled: !owner || null, style: 'max-width:160px' });
  let a11y = ws.settings.a11y || 'none';
  const save = h('button', { class: 'btn primary', type: 'button', disabled: !owner || null }, 'Lưu thiết lập');
  save.addEventListener('click', async () => { try { await api('/settings', { method: 'POST', json: { name: name.value, retention_days: Number(ret.value), a11y } }); toast('Đã lưu'); await boot(); } catch (e) { toast(e.message, 6000); } });
  // plans (sandbox)
  const tiers = S.me.plans.tiers;
  const featureRows = Object.entries(S.me.plans.features);
  const planTable = h('div', { class: 'table-wrap' }, h('table', { class: 'data plan-table' },
    h('thead', {}, h('tr', {}, h('th', {}, 'Tính năng'), tiers.map((t) => h('th', {}, t.label + (t.id === ws.plan_effective ? (ws.trial_active ? ' (đang dùng thử)' : ' (đang dùng)') : ''))))),
    h('tbody', {}, featureRows.map(([k, label]) => h('tr', {}, h('td', {}, label), tiers.map((t) => h('td', {}, t.caps[k] ? '✓' : '—')))),
      h('tr', {}, h('td', {}, 'Lượt bảo vệ mỗi ngày'), tiers.map((t) => h('td', {}, t.caps['protect.per_day']))),
      h('tr', {}, h('td', {}, 'Ký tự mỗi tài liệu'), tiers.map((t) => h('td', {}, t.caps['protect.max_chars'].toLocaleString('vi-VN')))),
      h('tr', {}, h('td', {}, 'Bản mỗi lượt phát hành'), tiers.map((t) => h('td', {}, t.caps['trace.batch_max'] || '—'))))));
  const ledgerBox = h('div');
  const drawLedger = async () => { const l = await api('/billing/ledger'); ledgerBox.replaceChildren(l.length ? h('ul', { class: 'activity-list' }, l.slice(0, 8).map((x) => h('li', {}, h('time', {}, fmtDate(x.at)), h('span', {}, (x.delta > 0 ? '+' : '') + x.delta + ' credit · ' + ({ sandbox_topup: 'nạp thử', 'api.protect': 'API bảo vệ', 'api.register': 'API đăng ký tài liệu', 'api.issue': 'API phát hành' }[x.reason] || x.reason) + ' · còn ' + x.balance)))) : h('p', { class: 'muted' }, 'Chưa có giao dịch credit.')); };
  // api keys
  const keysBox = h('div');
  const drawKeys = async () => {
    const keys = await api('/keys');
    keysBox.replaceChildren(keys.length ? h('div', { class: 'table-wrap' }, h('table', { class: 'data' }, h('thead', {}, h('tr', {}, ['Tên', 'Tiền tố', 'Tạo', 'Dùng lần cuối', ''].map((x) => h('th', {}, x)))),
      h('tbody', {}, keys.map((k) => h('tr', {}, h('td', {}, k.name), h('td', { class: 'id' }, k.prefix + '…'), h('td', { class: 'muted' }, fmtDate(k.created)), h('td', { class: 'muted' }, fmtDate(k.last_used)),
        h('td', {}, k.revoked ? h('span', { class: 'tag' }, 'Đã thu hồi') : owner ? h('button', { class: 'btn small', type: 'button', onclick: async () => { if (await confirmDialog('Thu hồi khoá?', 'Ứng dụng đang dùng khoá này sẽ không gọi được API nữa.', 'Thu hồi', true)) { await api('/keys/' + k.id + '/revoke', { method: 'POST' }); drawKeys(); } } }, 'Thu hồi') : null)))))) : h('p', { class: 'muted' }, 'Chưa có khoá API.'));
  };
  const keyName = h('input', { class: 'input', placeholder: 'Ví dụ: Cổng bán sách', maxlength: '60', 'aria-label': 'Tên khoá API' });
  const keyOut = h('div');
  const mkKey = h('button', { class: 'btn', type: 'button', disabled: !owner || !S.me.caps.api || null }, 'Tạo khoá API');
  mkKey.addEventListener('click', async () => { try { const k = await api('/keys', { method: 'POST', json: { name: keyName.value } }); keyOut.replaceChildren(h('div', { class: 'notice ok' }, h('b', {}, 'Khoá mới (chỉ hiện một lần): '), copyBtn(k.secret))); drawKeys(); } catch (e) { keyOut.replaceChildren(errBox(e)); } });
  const backupOut = h('div');
  const myFonts = (await fonts(true)).filter((f) => !f.bundled);
  v.replaceChildren(h('div', { class: 'page-head' }, h('div', {}, h('span', { class: 'eyebrow' }, ws.name), h('h1', {}, 'Thiết lập'), owner ? null : h('p', { class: 'lead' }, 'Chỉ chủ không gian làm việc đổi được thiết lập.'))),
    sec('Không gian làm việc', h('label', { class: 'field' }, 'Tên', name), h('div', { style: 'height:1rem' }), h('span', { class: 'field-label' }, 'Trình đọc màn hình mặc định (HTML)'),
      segmented([['none', 'Ẩn văn bản'], ['label', 'Cho đọc qua ARIA']], a11y, (x) => (a11y = x)),
      h('label', { class: 'field' }, 'Xoá tên và liên hệ người nhận sau (ngày)', ret), h('p', { class: 'field-help' }, 'Mã bản phát hành, mã đơn và trạng thái được giữ để đối chiếu; tên và liên hệ bị xoá khi quá hạn.'), save),
    S.me.sandbox_billing
      ? sec('Gói (sandbox)', h('div', { class: 'notice info' }, 'Bản xem thử: đổi gói chỉ để thử tính năng, không có thanh toán thật. Giá bán chưa được quyết định ở đây.'), h('div', { style: 'height:.8rem' }),
        trialBox(ws, owner),
        segmented(tiers.map((t) => [t.id, t.label]), ws.plan, async (x) => { if (!owner) return toast('Chỉ chủ không gian làm việc đổi được gói'); await api('/billing/plan', { method: 'POST', json: { plan: x } }); toast('Đã chuyển sang gói ' + x + ' (sandbox)'); await boot(); }),
        h('div', { style: 'height:1rem' }), planTable,
        h('h3', { style: 'margin-top:1.2rem' }, 'Credit API (sandbox): ' + ws.credits), h('p', { class: 'field-help' }, 'Gọi API trừ credit: bảo vệ ' + S.me.plans.api_credits.protect + ', đăng ký tài liệu ' + S.me.plans.api_credits.register + ', mỗi bản phát hành ' + S.me.plans.api_credits.issue + '. Thao tác trên giao diện nằm trong gói.'),
        h('button', { class: 'btn', type: 'button', disabled: !owner || null, onclick: async () => { await api('/billing/credits', { method: 'POST', json: { amount: 100 } }); toast('Đã nạp 100 credit thử'); await boot(); } }, 'Nạp 100 credit thử'), ledgerBox)
      : sec('Gói', h('div', { class: 'plan-box' }, planStatus(ws),
        ws.trial_active ? null : trialBox(ws, owner),
        h('div', { class: 'row' }, ws.guest ? h('button', { class: 'btn primary', type: 'button', onclick: () => askEmail('Nhập email để dùng gói Free và lưu tài liệu.') }, 'Nhập email')
          : S.vfe && S.vfe.enabled ? h('button', { class: 'btn', type: 'button', onclick: () => syncVfe(true) }, 'Đồng bộ gói từ VFE') : null,
          h('a', { class: 'btn subtle', href: (S.vfe && S.vfe.origin || 'https://vietfont.vn') + '/pro.html', target: '_blank', rel: 'noopener' }, 'Mua / gia hạn ở vietfont.vn')),
        planTable)),
    sec('Khoá API', h('p', { class: 'field-help' }, 'API v1: bảo vệ văn bản, đăng ký tài liệu, phát hành (đơn lẻ, hàng loạt), trạng thái tác vụ, tải tệp. Đối chiếu không có qua API. Mọi yêu cầu tạo mới cần header Idempotency-Key.'),
      h('div', { class: 'row' }, h('div', { style: 'flex:1;min-width:220px' }, keyName), mkKey), keyOut, h('div', { style: 'height:.8rem' }), keysBox,
      h('details', {}, h('summary', {}, 'Ví dụ gọi API'), h('pre', { class: 'extract' }, 'curl -X POST http://127.0.0.1:' + location.port + '/api/v1/protect \\\n  -H "Authorization: Bearer shk_…" -H "Idempotency-Key: don-24001" \\\n  -H "Content-Type: application/json" \\\n  -d \'{"text":"Văn bản cần bảo vệ…","font_id":"FNT-…","outputs":["pdf"]}\''))),
    sec('Font của bạn', myFonts.length ? h('div', { class: 'table-wrap' }, h('table', { class: 'data' }, h('tbody', {}, myFonts.map((f) => h('tr', {}, h('td', {}, f.family + ' ' + (f.style || '')), h('td', { class: 'muted' }, f.filename),
      h('td', {}, f.vn_ok ? h('span', { class: 'tag ok' }, 'Đủ chữ Việt') : h('span', { class: 'tag warn' }, 'Thiếu ' + (f.info.vn_missing || '').slice(0, 12))),
      h('td', {}, h('div', { class: 'cell-actions' }, h('button', { class: 'btn small', type: 'button', onclick: async () => { try { await api('/fonts/' + f.id, { method: 'DELETE' }); toast('Đã xoá font'); route(); } catch (e) { toast(e.message, 6000); } } }, 'Xoá')))))))) : h('p', { class: 'muted' }, 'Chưa thêm font nào. Thêm ở trang Bảo vệ hoặc khi tạo tài liệu.')),
    telemetrySection(),
    sec('Sao lưu', h('p', { class: 'field-help' }, 'Sao lưu cơ sở dữ liệu và sổ đăng ký Trace vào thư mục backups. Sao lưu sau mỗi đợt phát hành: bản ghi mất thì bản đó không còn nhận diện được (nhưng không bao giờ bị nhận nhầm). Khoá phát hành không nằm trong bản sao lưu: hãy giữ riêng.'),
      h('button', { class: 'btn', type: 'button', disabled: !owner || null, onclick: async () => { try { const r = await api('/backup', { method: 'POST' }); backupOut.replaceChildren(h('div', { class: 'notice ok' }, 'Đã sao lưu vào ', h('code', {}, r.folder))); } catch (e) { backupOut.replaceChildren(errBox(e)); } } }, 'Sao lưu ngay'), backupOut));
  drawLedger(); drawKeys();
}

// usage counts and automatic error reports: one switch for this browser (telemetry.js); hidden when the server sends nothing
function telemetrySection() {
  const tel = window.shieldTelemetry;
  if (!tel || !tel.available()) return null;
  const blocked = tel.browserOptOut();
  return h('section', { class: 'panel' }, h('h2', {}, 'Thống kê ẩn danh và báo lỗi'),
    toggle('Gửi thống kê ẩn danh và báo lỗi tự động',
      blocked ? 'Trình duyệt đang bật Do Not Track / Global Privacy Control: Shield không gửi gì.'
        : 'Chỉ tên thao tác (ví dụ “bảo vệ xong”), mã lỗi và vị trí lỗi trong mã để sửa. Không có nội dung tài liệu, tên tệp, tên font, email hay danh tính.',
      !blocked && tel.allowed(), (on) => { tel.setOff(!on); toast(on ? 'Đã bật thống kê ẩn danh' : 'Đã tắt: trình duyệt này không gửi gì nữa'); }, blocked));
}

boot().catch(() => showLogin());
})();
