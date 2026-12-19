"""Capability mapping (sandbox) for Shield 1.0.

This mirrors the tier model of the monetization branch (deploy/cloudflare/functions/_lib/billing/config.js:
tiers free / pro / max, quotas where null = no limit, research modules that no config can sell). The Shield
features there are still `research: true` and `shield.trace` / `shield.verify` are HARD_LOCKED; this module does
not change that config. It is the proposal the owner can adopt (docs/shield/MONETIZATION-MAPPING.md), enforced
here for the local preview only. Prices are NOT defined here: the local preview never charges anything; credits
are a sandbox ledger.

    Free   Protect for real work: typed text AND uploads (PDF / DOCX / PPTX), own fonts, a generous daily cap.
           What stays paid is what scales a business: batch, Trace, verify, API.
    Pro    + batch protect, API, higher limits
    Max    + Trace: document library, versions, releases, batch issuance, CSV, copy management, verify (operator)
    Trial  every new workspace gets Max for TRIAL_DAYS, once; afterwards it falls back to its own plan (Free) with
           all its data kept (Trace documents stay listed, issuing new copies needs Max again).
    PAYG   API calls and issued copies through the API draw sandbox credits (any paid tier can hold credits)
    Guest  no e-mail yet: a visitor protects at once with tighter limits (also counted per network, service.py).
           Anything that needs an identity (Trace, the trial, API keys, backups, more than the guest quota) asks
           for an e-mail first. Never sold, never a workspace's own plan.

Plan sync with vietfont.vn (vfe.py): a VFE Pro / Max / Studio licence lifts the workspaces its e-mail owns to the
Shield tier in VFE_TIER_MAP for as long as the signed token says (capped, re-synced on each visit). The tier in
force is the highest of: the workspace's own plan, the synced VFE tier, the running trial.

Limits that protect the server, per plan: storage.mb (bytes kept: artifacts, fonts, uploads, evidence),
trace.copies_per_day (issued copies), jobs.wall_seconds (one job's wall time; a Trace batch whose estimate does not
fit is refused before it is queued).

Verify is never an API capability (R-003: an oracle); it exists only for an owner/operator signed in to the UI.
"""
from __future__ import annotations

import time

TIERS = ['free', 'pro', 'max']
TRIAL_PLAN = 'max'
TRIAL_DAYS = 14

CAPS = {
    'free': {
        'protect.text': True, 'protect.upload': True, 'protect.batch': False, 'fonts.custom': True,
        'protect.per_day': 3, 'protect.max_chars': 100_000, 'protect.batch_files': 0,
        'trace': False, 'trace.batch_max': 0, 'trace.csv': False, 'verify': False, 'api': False,
        'jobs.parallel': 1, 'api.rate_per_min': 0, 'upload.per_day': 60, 'upload.mb_per_day': 500, 'fonts.max': 10,
        'storage.mb': 1000, 'trace.copies_per_day': 0, 'jobs.wall_seconds': 300,
    },
    'pro': {
        'protect.text': True, 'protect.upload': True, 'protect.batch': True, 'fonts.custom': True,
        'protect.per_day': 500, 'protect.max_chars': 200_000, 'protect.batch_files': 50,
        'trace': False, 'trace.batch_max': 0, 'trace.csv': False, 'verify': False, 'api': True,
        'jobs.parallel': 2, 'api.rate_per_min': 60, 'upload.per_day': 600, 'upload.mb_per_day': 5000, 'fonts.max': 100,
        'storage.mb': 10000, 'trace.copies_per_day': 0, 'jobs.wall_seconds': 600,
    },
    'max': {
        'protect.text': True, 'protect.upload': True, 'protect.batch': True, 'fonts.custom': True,
        'protect.per_day': 3000, 'protect.max_chars': 200_000, 'protect.batch_files': 100,
        'trace': True, 'trace.batch_max': 1000, 'trace.csv': True, 'verify': True, 'api': True,
        'jobs.parallel': 2, 'api.rate_per_min': 120, 'upload.per_day': 3000, 'upload.mb_per_day': 20000, 'fonts.max': 300,
        'storage.mb': 50000, 'trace.copies_per_day': 3000, 'jobs.wall_seconds': 1800,
    },
    # no e-mail: stricter than Free on every count (and service.py also counts protects / uploads per network)
    'guest': {
        'protect.text': True, 'protect.upload': True, 'protect.batch': False, 'fonts.custom': True,
        'protect.per_day': 3, 'protect.max_chars': 20_000, 'protect.batch_files': 0,
        'trace': False, 'trace.batch_max': 0, 'trace.csv': False, 'verify': False, 'api': False,
        'jobs.parallel': 1, 'api.rate_per_min': 0, 'upload.per_day': 10, 'upload.mb_per_day': 100, 'fonts.max': 3,
        'storage.mb': 200, 'trace.copies_per_day': 0, 'jobs.wall_seconds': 180,
    },
}

# VFE tier (deploy/cloudflare/functions/_lib/billing/config.js TIER_IDS) -> Shield tier. Anything unknown is Free.
#   free -> free   no licence in force (or expired / revoked): the e-mail is still a verified identity
#   pro  -> pro    VFE Pro (week / month / year)
#   max  -> max    VFE Max
#   team -> max    VFE Studio: Shield has nothing above Max
VFE_TIER_MAP = {'free': 'free', 'pro': 'pro', 'max': 'max', 'team': 'max'}


def from_vfe(tier) -> str:
    return VFE_TIER_MAP.get(tier, 'free') if isinstance(tier, str) else 'free'


def _higher(a, b):
    return b if TIERS.index(b) > TIERS.index(a) else a


def base(plan, vfe_plan=None, vfe_until=None, t=None) -> str:
    """The tier without the trial: own plan, lifted by a synced VFE tier while it is valid."""
    t = time.time() if t is None else t
    out = plan if plan in TIERS else 'free'
    if vfe_plan in TIERS and vfe_until and vfe_until > t:
        out = _higher(out, vfe_plan)
    return out


def effective(plan: str, trial_until=None, vfe_plan=None, vfe_until=None, guest=False, t=None) -> str:
    """The tier a workspace uses now: 'guest' without an e-mail; otherwise the highest of its own plan, the synced
    VFE tier and TRIAL_PLAN while its trial runs."""
    if guest:
        return 'guest'
    t = time.time() if t is None else t
    out = base(plan, vfe_plan, vfe_until, t)
    if trial_until and trial_until > t:
        out = _higher(out, TRIAL_PLAN)
    return out


def effective_row(w) -> str:
    """effective() for a workspaces row (dict); a missing row is Free."""
    if not w:
        return 'free'
    return effective(w.get('plan'), w.get('trial_until'), w.get('vfe_plan'), w.get('vfe_until'), bool(w.get('guest')))


LABELS = {'free': 'Free', 'pro': 'Pro', 'max': 'Max', 'guest': 'Khách'}

# Sandbox credit prices (units, not money): what one API operation draws from the workspace credit balance.
# UI operations of a paid tier are included in the tier and do not draw credits.
API_CREDITS = {'protect': 1, 'register': 2, 'issue': 1}

FEATURE_TEXT = {
    'protect.text': 'Bảo vệ văn bản nhập trực tiếp (HTML + PDF)',
    'protect.upload': 'Tải lên PDF, DOCX, PPTX (kiểm cấu trúc trước khi xử lý)',
    'protect.batch': 'Bảo vệ nhiều tài liệu một lượt',
    'fonts.custom': 'Dùng font của bạn',
    'trace': 'Trace PDF: thư viện tài liệu, phiên bản, bản phát hành',
    'trace.csv': 'Phát hành hàng loạt từ CSV',
    'verify': 'Đối chiếu bản nghi vấn (chỉ chủ / người vận hành)',
    'api': 'API (dùng credit sandbox)',
}


def caps(plan: str) -> dict:
    return dict(CAPS.get(plan, CAPS['free']))


def has(plan: str, feature: str) -> bool:
    return CAPS.get(plan, CAPS['free']).get(feature) is True


def quota(plan: str, name: str):
    return CAPS.get(plan, CAPS['free']).get(name, 0)


def required_tier(feature: str) -> str:
    for t in TIERS:
        if CAPS[t].get(feature) is True:
            return t
    return 'max'


def public_table():
    return {'tiers': [{'id': t, 'label': LABELS[t], 'caps': CAPS[t]} for t in TIERS],
            'features': FEATURE_TEXT, 'api_credits': API_CREDITS,
            'trial': {'plan': TRIAL_PLAN, 'days': TRIAL_DAYS}, 'guest': CAPS['guest'],
            'note': 'Môi trường thử (sandbox): không thu tiền, credit là số đếm thử nghiệm.'}
