/* Shield telemetry, the same rules as vietfont.vn (docs/ANALYTICS.md, docs/ERROR_REPORTS.md):
   - anonymous usage counts to <origin>/beacon (schema 2): page_view and tool_opened / tool_action with fixed
     shield_* labels (which screen, which action, how a job ended, which error code);
   - this page's own script errors to <origin>/report (schema 1, kind auto, stage shield): error type, code locations.
   On by default; off with Do Not Track / Global Privacy Control, or the switch in Thiết lập. The origin comes from the
   server (meta shield-telemetry); empty on a local preview: nothing is sent.
   Never sent: document text, file names, font names, e-mails, ids, typed text, cookies. */
'use strict';
(() => {
  const meta = (n) => (document.querySelector('meta[name="' + n + '"]') || {}).content || '';
  const ORIGIN = meta('shield-telemetry').replace(/\/+$/, '');
  const VERSION = (meta('shield-version').match(/^\d+\.\d+\.\d+/) || [''])[0];
  const OFF_KEY = 'shield-telemetry-off';
  const browserOptOut = () => navigator.doNotTrack === '1' || window.doNotTrack === '1' || navigator.globalPrivacyControl === true || navigator.webdriver === true;
  const userOff = () => { try { return localStorage.getItem(OFF_KEY) === '1'; } catch { return false; } };
  const allowed = () => !!ORIGIN && !browserOptOut() && !userOff();

  const FAMILY = (() => {
    const ua = navigator.userAgent;
    return /Edg\//.test(ua) ? 'edge' : /OPR\//.test(ua) ? 'opera' : /Firefox\//.test(ua) ? 'firefox' : /Chrome\//.test(ua) ? 'chrome' : /Safari\//.test(ua) ? 'safari' : 'other';
  })();
  const MAJOR = (() => {
    const m = { edge: /Edg\/(\d+)/, opera: /OPR\/(\d+)/, firefox: /Firefox\/(\d+)/, chrome: /Chrome\/(\d+)/, safari: /Version\/(\d+)/ }[FAMILY];
    return (m && (navigator.userAgent.match(m) || [])[1]) || '';
  })();
  const MOBILE = (() => { try { return matchMedia('(pointer: coarse) and (max-width: 820px)').matches ? 1 : 0; } catch { return 0; } })();
  const rand = (len, abc) => { const b = new Uint8Array(len); crypto.getRandomValues(b); return Array.from(b, (x) => abc[x % abc.length]).join(''); };
  // anonymous session code (this tab only): counts actions per visit, linked to nothing
  const SID = (() => {
    if (!allowed()) return '';
    try {
      let s = sessionStorage.getItem('shield-sid') || '';
      if (!/^[a-z0-9]{12}$/.test(s)) { s = rand(12, 'abcdefghijklmnopqrstuvwxyz0123456789'); sessionStorage.setItem('shield-sid', s); }
      return s;
    } catch { return ''; }
  })();
  // where the visit came from: the VFE site, outside, or nothing (never a URL); plus utm_source
  const SOURCE = (() => {
    try {
      const host = document.referrer ? new URL(document.referrer).hostname.toLowerCase() : '';
      return !host ? 'direct' : /(^|\.)vietfont\.vn$|vietnamese-font-editor\.pages\.dev$/.test(host) ? 'internal' : 'other';
    } catch { return 'direct'; }
  })();
  const UTM = (() => { try { return (new URLSearchParams(location.search).get('utm_source') || '').toLowerCase().replace(/[^a-z0-9_-]/g, '').slice(0, 32); } catch { return ''; } })();

  function send(path, body, type) {
    try {
      const json = JSON.stringify(body);
      // text/plain: a simple cross-origin request, no preflight (the beacon reads JSON either way)
      if (type === 'text/plain' && navigator.sendBeacon && navigator.sendBeacon(ORIGIN + path, new Blob([json], { type }))) return;
      fetch(ORIGIN + path, { method: 'POST', body: json, headers: { 'Content-Type': type }, keepalive: true, credentials: 'omit',
        mode: type === 'text/plain' ? 'no-cors' : 'cors' }).catch(() => {});
    } catch {}
  }

  // ---- usage counts ------------------------------------------------------------------------------------------
  const LABEL = /^shield_[a-z0-9_]{1,25}$/;
  const once = new Set();
  let events = 0;
  function event(name, label, onceKey) {
    if (!allowed() || ++events > 300) return false;
    if (onceKey) { if (once.has(onceKey)) return false; once.add(onceKey); }
    const body = { v: 2, e: name, p: '/shield', av: VERSION || undefined, bf: FAMILY, m: MOBILE };
    if (label) { if (!LABEL.test(label)) return false; body.l = label; }
    if (name === 'page_view') { body.r = SOURCE; if (UTM) body.u = UTM; }
    if (SID) body.s = SID;
    send('/beacon', body, 'text/plain');
    return true;
  }
  const slug = (v) => String(v || '').toLowerCase().replace(/[^a-z0-9_]+/g, '_').replace(/^_+|_+$/g, '').slice(0, 24);
  const track = (action, onceKey) => event('tool_action', 'shield_' + slug(action), onceKey && 'a:' + onceKey);
  const view = (route) => { const r = slug(route || 'overview').slice(0, 19); return event('tool_opened', 'shield_view_' + r, 'v:' + r); };

  // API calls -> action labels. Ids are dropped from the path first; only these fixed names are ever sent.
  const ID = /\/(UPL|JOB|DOC|VER|CPY|BAT|VFY|ART|FNT|KEY)-[\w-]+/g;
  const ACTIONS = {
    'POST /login/start': 'email_code', 'POST /login/verify': 'email_signin', 'POST /session/guest': 'guest',
    'POST /login/vfe': 'vfe_signin', 'POST /vfe/sync': 'vfe_sync', 'POST /logout': 'logout',
    'POST /fonts': 'font_upload', 'DELETE /fonts/:id': 'font_delete', 'POST /uploads': 'doc_upload',
    'POST /protect': 'protect', 'POST /protect/batch': 'protect_batch', 'POST /documents': 'doc_create',
    'POST /documents/:id/versions': 'version_new', 'POST /versions/:id/releases': 'trace_issue',
    'POST /releases/csv': 'csv_import', 'POST /verify': 'verify', 'POST /releases/:id/withdraw': 'withdraw',
    'POST /releases/:id/delivered': 'delivered', 'POST /billing/trial': 'trial', 'POST /billing/plan': 'plan_sandbox',
    'POST /keys': 'api_key', 'POST /backup': 'backup', 'POST /settings': 'settings', 'POST /jobs/:id/cancel': 'job_cancel',
  };
  const template = (path) => String(path || '').split('?')[0].replace(ID, '/:id');
  const jobsSeen = new Set();
  // shield.js calls this after every API answer: status 0 = no connection
  function api(method, path, status, body) {
    const t = template(path);
    const name = ACTIONS[method + ' ' + t];
    const code = body && body.error && typeof body.error.code === 'string' ? body.error.code : '';
    if (name) track(status >= 200 && status < 400 ? name : name + '_fail');
    if (code && status >= 400 && status !== 401 && /^[a-z_]{2,20}$/.test(code)) track('err_' + code);
    // a job seen ending, once per job: shield_job_<kind>_<done|failed|cancelled>
    if (method === 'GET' && t === '/jobs/:id' && body && ['done', 'failed', 'cancelled'].includes(body.status) && body.id && !jobsSeen.has(body.id)) {
      jobsSeen.add(body.id);
      track('job_' + slug(body.kind).slice(0, 10) + '_' + body.status);
      const jc = body.error && typeof body.error.code === 'string' ? body.error.code : '';
      if (body.status === 'failed' && /^[a-z_]{2,20}$/.test(jc)) track('err_' + jc);
    }
    // the server failed or could not be reached: report it (route and status only)
    if (status === 0 || status >= 500) report(status ? 'http_' + status : 'offline', method + ' /api' + t, '');
  }
  // downloads and outbound links are plain <a href>: count them by kind
  document.addEventListener('click', (e) => {
    const a = e.target.closest && e.target.closest('a[href]');
    if (!a) return;
    const href = a.getAttribute('href') || '';
    if (/^\/api\/artifacts\//.test(href) && !/inline=1/.test(href)) track('download_file');
    else if (/^\/api\/releases\/[^/]+\/file/.test(href)) track('download_copy');
    else if (/^\/api\/batches\/[^/]+\/zip/.test(href)) track('download_zip');
    else if (/^\/api\/releases\/export\.csv/.test(href)) track('download_csv');
    else if (/vietfont\.vn\/pro/.test(href)) track('upgrade_click');
  }, true);

  // ---- this page's script errors -----------------------------------------------------------------------------
  const started = Date.now();
  const sentKeys = new Set();
  let reports = 0;
  const hex = (n) => rand(n, '0123456789abcdef');
  const scrub = (s) => String(s || '')
    .replace(/[\w.+-]+@[\w-]+\.[\w.-]+/g, ':email')
    .replace(/(?:https?:\/\/|blob:|file:\/\/)[^\s'")]+/g, (u) => '…/' + (u.split(/[/?#]/).filter(Boolean).pop() || '').slice(0, 40))
    .replace(/\b(UPL|JOB|DOC|VER|CPY|BAT|VFY|ART|FNT|KEY)-[\w-]+/g, ':id')
    .replace(/\b[0-9a-f]{16,}\b/gi, ':id')
    .slice(0, 300);
  const where = (stack) => {
    const out = [];
    for (const m of String(stack || '').matchAll(/([\w.-]+\.js):(\d+)(?::\d+)?/g)) { out.push(m[1] + ':' + m[2]); if (out.length >= 5) break; }
    return out.join(' < ');
  };
  function report(code, detail, message) {
    if (!allowed() || reports >= 6 || !/^[a-z0-9_]{1,32}$/.test(code)) return false;
    const key = code + '|' + detail;
    if (sentKeys.has(key)) return false;
    sentKeys.add(key); reports += 1;
    const body = { v: 1, id: hex(24), kind: 'auto', stage: 'shield', code, step: 'page', app: { version: VERSION || 'unknown' },
      env: { browser: FAMILY, major: MAJOR, mobile: MOBILE === 1 }, timing: { page: Math.round((Date.now() - started) / 1000) } };
    try { const l = (navigator.language || '').slice(0, 20); if (/^[A-Za-z]{2,3}(?:[-_][A-Za-z0-9]{1,8}){0,3}$/.test(l)) body.env.lang = l; } catch {}
    try { if (navigator.hardwareConcurrency) body.env.cores = Math.min(512, navigator.hardwareConcurrency); } catch {}
    if (detail) body.detail = String(detail).slice(0, 600);
    if (message) body.message = scrub(message);
    send('/report', body, 'application/json');
    return true;
  }
  const ownScript = (file) => !file || file.startsWith(location.origin + '/shield/');
  window.addEventListener('error', (e) => {
    if (!e || !e.message || /ResizeObserver loop/.test(e.message) || !ownScript(e.filename || '')) return;
    const err = e.error;
    const at = where(err && err.stack) || ((e.filename || '').split('/').pop() + ':' + (e.lineno || 0));
    report('js_error', at, ((err && err.name) || 'Error') + ': ' + e.message);
  });
  window.addEventListener('unhandledrejection', (e) => {
    const r = e && e.reason;
    if (!r || (typeof r.status === 'number')) return;           // an API answer the page already showed
    if (r.stack && /extension:\/\//.test(r.stack)) return;
    report('promise', where(r.stack), (r.name || 'Error') + ': ' + (r.message || String(r)));
  });

  // ---- switch (Thiết lập) ------------------------------------------------------------------------------------
  function setOff(off) {
    try { if (off) localStorage.setItem(OFF_KEY, '1'); else localStorage.removeItem(OFF_KEY); } catch {}
    try { if (off) sessionStorage.removeItem('shield-sid'); } catch {}
  }
  window.shieldTelemetry = { available: () => !!ORIGIN, browserOptOut, allowed, setOff, track, view, api, report };

  event('page_view', null, 'page');
})();
