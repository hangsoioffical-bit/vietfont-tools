"""Paths, limits and switches of the Shield product layer.

Everything a deployment would tune lives here. The data directory is OUTSIDE the repository and outside any web
root: it holds the product database, the per-workspace Trace registries, the issuer keys (keys/), uploaded files
and artifacts. Nothing in it is ever served by path; artifacts are served by id after an ownership check.
"""
from __future__ import annotations

import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
WEB_DIR = REPO / 'web'                       # Studio design tokens (theme.css, style.css, fonts/)
STATIC_DIR = Path(__file__).resolve().parent / 'static'


def data_dir() -> Path:
    d = os.environ.get('SHIELD_DATA')
    if d:
        return Path(d).resolve()
    return (Path.home() / 'Documents' / 'VFE_shield_preview').resolve()


HOST = os.environ.get('SHIELD_BIND', '127.0.0.1')   # loopback unless a container sets 0.0.0.0
PORT = int(os.environ.get('PORT') or os.environ.get('SHIELD_PORT', '8766'))
# Open preview (no accounts): every visitor gets a private sandbox workspace of their own, created on first visit.
OPEN_DEMO = os.environ.get('SHIELD_OPEN_DEMO') == '1'
OPEN_DEMO_PER_HOUR = int(os.environ.get('SHIELD_OPEN_DEMO_PER_HOUR', '120'))   # new visitor workspaces per hour

# ---- sign-in -----------------------------------------------------------------------------------------------
# No passwords. `email`: a 6-digit code is mailed to the address (as VFE Pro); a new address gets its own workspace.
# `off`: nobody signs in; the page opens as the one person using this machine (owner of every workspace).
# Default: `off` on loopback without mail configured, `email` otherwise. `off` is refused on a non-loopback bind.
def _env(*names):
    for n in names:
        v = os.environ.get(n, '').strip()
        if v:
            return v
    return ''


MAIL_FROM = _env('SHIELD_MAIL_FROM', 'MAIL_FROM')                     # "VFE Shield <shield@vietfont.vn>"
RESEND_API_KEY = _env('SHIELD_RESEND_API_KEY', 'RESEND_API_KEY')
BREVO_API_KEY = _env('SHIELD_BREVO_API_KEY', 'BREVO_API_KEY')
MAIL_CONSOLE = os.environ.get('SHIELD_MAIL_CONSOLE') == '1'          # development: print the code instead of mailing it
MAIL_READY = bool(MAIL_FROM and (RESEND_API_KEY or BREVO_API_KEY)) or MAIL_CONSOLE
LOOPBACK = HOST in ('127.0.0.1', 'localhost', '::1')
AUTH = (os.environ.get('SHIELD_AUTH', '').strip().lower()
        or ('off' if LOOPBACK and not MAIL_READY and not OPEN_DEMO else 'email'))
LOCAL_USER_EMAIL = 'may-nay@shield.local'
LOGIN_CODE_TTL = 600            # 10 minutes, as VFE Pro
LOGIN_MAX_TRIES = 5             # wrong codes before the code is void
LOGIN_CODES_PER_HOUR = 10       # codes mailed to one address per hour (a typo or a slow inbox must not lock anyone out)
LOGIN_PER_MINUTE = 40           # sign-in requests from one client address per minute (an office behind one IP)
LOGIN_MAILS_PER_IP_HOUR = 5     # codes one client address can have mailed per hour (any addresses); a failed send counts
LOGIN_MAILS_PER_IP_DAY = 10     # ... and per day
LOGIN_MAILS_PER_HOUR = 60       # codes the whole server mails per hour (a burst cannot spend the day's budget at once)
# Mail budget = the provider's quota (Resend free tier: 100 a day, 3000 a month). When a budget runs out, sign-in
# by code pauses (guests and the VFE account still work) and one line goes to logs/alerts.log and the console.
MAIL_PER_DAY = int(os.environ.get('SHIELD_MAIL_PER_DAY', '100'))
MAIL_PER_MONTH = int(os.environ.get('SHIELD_MAIL_PER_MONTH', '3000'))
LOGIN_FAILS_PER_DAY = 10        # wrong codes for one (address, client address) per day
LOGIN_FAILS_PER_IP_DAY = 30     # wrong codes from one client address per day (any addresses)
# wrong codes for one address from all networks per day: bounds guessing (5 tries x 10 codes/h) without letting one
# network lock a victim out (that takes this many failures from LOGIN_FAILS_PER_DAY-limited networks)
LOGIN_FAILS_PER_ADDRESS_DAY = 200
SIGNUPS_PER_IP_DAY = 5          # new e-mails (each a new workspace) from one client address per day
# throwaway inbox services: a code mailed there proves nothing about a person (SHIELD_DISPOSABLE_FILE adds domains)
DISPOSABLE_FILE = os.environ.get('SHIELD_DISPOSABLE_FILE', '').strip()
# optional Cloudflare Turnstile on "mail me a code" (both set: the page shows the widget, the server checks it)
TURNSTILE_SITEKEY = os.environ.get('SHIELD_TURNSTILE_SITEKEY', '').strip()
TURNSTILE_SECRET = os.environ.get('SHIELD_TURNSTILE_SECRET', '').strip()
# free (unpaid) workspaces of one client address share a daily allowance too: 5 sign-ups x 50 protects is the most
FREE_PROTECT_PER_IP_DAY = 15   # 13/12/2026 owner: Free is 3 a day; a few people per network
FREE_UPLOAD_MB_PER_IP_DAY = 1500
TRIALS_PER_IP_DAY = 3           # Max trials granted to one client address per day
OPEN_DEMO_PER_IP_HOUR = 5       # open-preview workspaces one client address can create per hour

# ---- guests (no e-mail) ------------------------------------------------------------------------------------
# With e-mail sign-in, a visitor protects at once as a guest (plans.CAPS['guest']); an e-mail (6-digit code, or the
# VFE account) is asked only for actions that need an identity. SHIELD_GUEST=0 brings back the e-mail gate.
GUEST_ACCESS = os.environ.get('SHIELD_GUEST', '1').strip() != '0'
GUEST_PER_IP_HOUR = 6           # guest workspaces one client address can open per hour (cleared cookies, new tabs)
GUEST_PER_IP_DAY = 20           # ... and per day
GUEST_PER_HOUR = 200            # guest workspaces the whole server opens per hour
GUEST_PROTECT_PER_IP_DAY = 6    # protects by every guest of one client address per day (cookies cannot reset it)
GUEST_UPLOADS_PER_IP_DAY = 20   # uploads (documents + fonts) by guests of one client address per day
GUEST_UPLOAD_MB_PER_IP_DAY = 150

# ---- plan sync with vietfont.vn (vfe.py) --------------------------------------------------------------------
# The VFE Pro Ed25519 PUBLIC key (the publicKey of https://vietfont.vn/api/pro/config; not a secret). Without it
# the bridge is off and nothing changes. SHIELD_VFE_ORIGIN: where the page asks for a token.
VFE_PUBLIC_KEY = os.environ.get('SHIELD_VFE_PUBLIC_KEY', '').strip()
VFE_ORIGIN = (os.environ.get('SHIELD_VFE_ORIGIN', '').strip() or 'https://vietfont.vn').rstrip('/')
VFE_PLAN_DAYS = int(os.environ.get('SHIELD_VFE_PLAN_DAYS', '7'))   # a synced tier holds this long without a re-sync
VFE_RESYNC_SECONDS = 3600       # the page re-checks the VFE tier at most this often for a signed-in visitor
VFE_NONCE_SECONDS = 300
# Server-side lookup (vfe.lookup_token): this server asks vietfont.vn for the tier of an e-mail it verified itself, so
# a buyer gets the plan without being signed in to vietfont.vn in the same browser. SHIELD_VFE_LOOKUP_KEY is this
# server's own Ed25519 seed (32 bytes, base64url; a SECRET, only in the server's .env); vietfont.vn holds the public
# half. Without it only the browser bridge above works.
VFE_LOOKUP_KEY = os.environ.get('SHIELD_VFE_LOOKUP_KEY', '').strip()
# Sandbox billing (switch plan / add credits from Settings for free): local previews only. On a public server it
# would let anyone give themselves Max, so it is off unless SHIELD_SANDBOX_BILLING=1 is set on purpose.
_sb = os.environ.get('SHIELD_SANDBOX_BILLING', '').strip()
SANDBOX_BILLING = (_sb == '1') if _sb else LOOPBACK

# ---- server --------------------------------------------------------------------------------------------------
REQUEST_TIMEOUT = 20            # seconds a response write may stall (reads have the deadlines below)
MAX_CONNECTIONS = 128           # connections served at once; more are closed at once instead of piling up threads
MAX_CONNECTIONS_PER_PEER = 32   # open connections from one socket address (a tunnel / proxy peer is exempt)
MAX_ACTIVE_PER_IP = int(os.environ.get('SHIELD_MAX_ACTIVE_PER_IP', '16'))   # requests of one client address (CF-Connecting-IP) in progress at once; an office NAT shares one
HEADER_SECONDS = 10             # request line + headers must arrive within this (idle keep-alive included): slowloris
BODY_GRACE_SECONDS = 10         # a body has this long plus its size at BODY_MIN_RATE
BODY_MIN_RATE = 64 * 1024       # bytes / second: a slower upload is cut
MAX_LARGE_BODIES = 3            # request bodies over LARGE_BODY bytes handled at once (uploads); others wait or 503
LARGE_BODY = 1024 * 1024
LARGE_BODY_WAIT = 15            # seconds a large body waits for a slot
UI_PER_MINUTE_IP = 600          # UI API requests per client address per minute (an office behind one address)
UI_PER_MINUTE_SESSION = 240     # ... per session
SESSION_SECONDS = 12 * 3600

# ---- request bodies (checked on Content-Length before a byte is read) ---------------------------------------
JSON_LOGIN_MAX = 16 * 1024      # sign-in / guest / plan-sync bodies
JSON_MAX = 64 * 1024            # any other JSON body without its own cap below
JSON_RECIPIENTS_MAX = 1024 * 1024   # releases: up to 1000 recipients
MULTIPART_OVERHEAD = 64 * 1024  # boundaries, part headers and small fields around a file
MULTIPART_FIELD_MAX = 16 * 1024

# ---- uploads -----------------------------------------------------------------------------------------------
MAX_UPLOAD = 40 * 1024 * 1024                 # one request body (any route; each route has a smaller cap)
MAX_DOC_BYTES = 30 * 1024 * 1024              # one PDF / DOCX / PPTX
MAX_FONT_BYTES = 20 * 1024 * 1024             # one font (Vietnamese text fonts are well under 2 MB)
MAX_FONT_GLYPHS = 15000                       # more glyphs: refused by the font check (CJK-size fonts, crafted files)
MAX_IMAGE_BYTES = 15 * 1024 * 1024            # screenshot for verification
MAX_IMAGE_PIXELS = 40_000_000                 # decompression bomb guard for images
MAX_PDF_PAGES = 300
MAX_ZIP_ENTRIES = 2000                        # DOCX / PPTX containers
MAX_ZIP_UNCOMPRESSED = 200 * 1024 * 1024
MAX_ZIP_RATIO = 120                           # per entry: uncompressed / compressed
MAX_CSV_BYTES = 2 * 1024 * 1024
MAX_TEXT_CHARS = 200_000                      # product cap per document (engine cap is 1,000,000)

# ---- jobs --------------------------------------------------------------------------------------------------
JOB_WALL_SECONDS = int(os.environ.get('SHIELD_JOB_SECONDS', '600'))
JOB_MEMORY_MB = int(os.environ.get('SHIELD_JOB_MEMORY_MB', '1000'))   # per process (worker, Chromium children)
# whole job tree (worker + every Chromium process). Measured peak for the largest document allowed (200k
# characters, HTML): 944 MB resident, 793 MB committed (docs/shield/HIEU-NANG-SHIELD.md)
JOB_TREE_MEMORY_MB = int(os.environ.get('SHIELD_JOB_TREE_MEMORY_MB', '1280'))
JOB_CPU_PERCENT = int(os.environ.get('SHIELD_JOB_CPU_PERCENT', '0'))   # Windows hard cap, % of the machine; 0 = none
MAX_RUNNING_JOBS = int(os.environ.get('SHIELD_MAX_JOBS', '1'))         # whole server (this machine is small)
MAX_LIGHT_JOBS = 2            # structure audits, font checks: never queued behind a render
LIGHT_JOBS_PER_WORKSPACE = 1  # one workspace never holds both light slots
LIGHT_WALL_SECONDS = 60       # an audit or font check that takes longer is cut (a crafted file)
JOB_LIGHT_TREE_MEMORY_MB = 768
# all running jobs together: the sum of their tree caps stays under this, and a job starts only while the machine
# has its cap free (0 = total memory minus 512 MB)
JOBS_MEMORY_BUDGET_MB = int(os.environ.get('SHIELD_JOBS_MEMORY_MB', '0'))
MIN_FREE_DISK_MB = int(os.environ.get('SHIELD_MIN_FREE_DISK_MB', '1024'))   # below: new jobs and uploads are refused
MAX_WORD_CHARS = 70           # a run without spaces longer than this overflows an A4 line: refused
MAX_QUEUED_PER_WORKSPACE = 20
JOB_KEEP_DAYS = 90            # finished job rows (and their result samples) are removed after this
ACTIVITY_KEEP_DAYS = 400      # activity rows
ACTIVITY_THROTTLE_SECONDS = 3600   # a download / export of the same object is logged at most once per hour
# one extra host the server answers to (an https tunnel to this machine, for a temporary shared preview); off by default
PUBLIC_HOST = os.environ.get('SHIELD_PUBLIC_HOST', '').strip().lower() or None
# 'cloudflare': the server sits behind a Cloudflare Tunnel (cloudflared on a private network); the client address
# is CF-Connecting-IP, trusted only when the request comes from a private / loopback address (the tunnel)
TRUST_PROXY = os.environ.get('SHIELD_TRUST_PROXY', '').strip().lower() or None
# Telemetry (telemetry.py, static/telemetry.js; docs/ANALYTICS.md, docs/ERROR_REPORTS.md): anonymous usage events from
# the page to <origin>/beacon, and error reports to <origin>/report (the page's own script errors; this server's
# failures: exception type and code locations, job failure codes, operator alerts). Never document text, file names,
# e-mails, ids or addresses. Open-source release: OFF unless SHIELD_TELEMETRY_ORIGIN names an origin that runs a
# compatible /beacon and /report (nothing is ever sent to vietfont.vn by default). SHIELD_TELEMETRY_ORIGIN=off: off.
_TEL = os.environ.get('SHIELD_TELEMETRY_ORIGIN', '').strip()
TELEMETRY_ORIGIN = '' if _TEL.lower() in ('', 'off') else _TEL.rstrip('/')
# the Origin this server's own reports carry: the Shield origin VFE lists in SHIELD_ORIGINS
REPORT_ORIGIN = (os.environ.get('SHIELD_REPORT_ORIGIN', '').strip()
                 or ('https://' + PUBLIC_HOST if PUBLIC_HOST and PUBLIC_HOST != 'auto' else 'http://127.0.0.1:%d' % PORT)).rstrip('/')
REPORTS_PER_HOUR = 20         # server reports: at most this many an hour, the same failure once per 30 minutes
MAX_VERIFY_QUEUED = 3        # verifications waiting per workspace: a flood cannot hold the whole queue
IDEMPOTENCY_STALE_SECONDS = 600   # a key whose first request died is released after this

# ---- Trace -------------------------------------------------------------------------------------------------
# Measured (SHIELD-DANH-GIA-CUOI §6): a 33-word paragraph (150 mark positions) gave 101.9 against the 132.1
# threshold -> insufficient evidence. ~200 positions is the floor at which a complete leaked file is identified;
# below it, issuing is refused. Partial leaks need more.
TRACE_MIN_POSITIONS = 200
TRACE_GOOD_POSITIONS = 600
TRACE_ALPHA = 1e-6                            # fixed: the UI never offers another bound (R-003)
VERIFY_PER_DAY = 30                           # per workspace: verification is an oracle, keep it scarce
# issuing: ~2.2 s per copy measured (redteam1 T5). A batch whose estimate does not fit the plan's job time is refused
# up front (split it); finished copies are written as they come, so a cut job still delivers what it made.
ISSUE_SECONDS_PER_COPY = float(os.environ.get('SHIELD_ISSUE_SECONDS_PER_COPY', '2.5'))
ISSUE_OVERHEAD_SECONDS = 30

# ---- retention ---------------------------------------------------------------------------------------------
DEFAULT_RETENTION_DAYS = 365                  # recipient contact fields are purged after this (workspace setting)
UPLOAD_KEEP_HOURS = 24                        # raw uploads that never became a document
ARTIFACT_KEEP_DAYS = 30                       # protect outputs (not Trace releases) are deleted after this
GUEST_ARTIFACT_KEEP_DAYS = 2                  # ... for guests
EVIDENCE_KEEP_DAYS = 7                        # suspect files sent for verification
BACKUPS_PER_DAY = 3                           # per workspace
BACKUPS_KEEP = 5                              # newest backups kept per workspace

# ---- experimental ------------------------------------------------------------------------------------------
# Trace Font/Design/Office stay in shield/lab (PoC only): nothing in the product can switch them on in 1.0.


def ensure_dirs():
    d = data_dir()
    for sub in ('db', 'keys', 'tenants', 'jobs', 'uploads', 'backups', 'fonts', 'logs'):
        (d / sub).mkdir(parents=True, exist_ok=True)
    return d
