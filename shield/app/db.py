"""Product database (SQLite, WAL, one file per installation).

The engine's Trace registry stays a separate SQLite file per workspace (tenant isolation by file, issuer key per
workspace). This database maps product identifiers (DOC-, VER-, CPY-) to registry rows and holds accounts,
releases, jobs, verifications, the audit trail, idempotency records and sandbox billing.

Personal data (recipient name / contact) lives only in `releases.recipient_name` / `recipient_contact`, never in a
registry, an artifact name, a log line or a fingerprint; `purge_expired_contacts` clears it after the workspace's
retention period.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA_VERSION = 1

SCHEMA = r'''
CREATE TABLE IF NOT EXISTS meta (k TEXT PRIMARY KEY, v TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS workspaces (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, plan TEXT NOT NULL DEFAULT 'free', credits INTEGER NOT NULL DEFAULT 0,
  settings TEXT NOT NULL DEFAULT '{}', created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY, email TEXT NOT NULL UNIQUE, name TEXT NOT NULL, pw_hash TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS members (
  workspace_id TEXT NOT NULL, user_id TEXT NOT NULL, role TEXT NOT NULL, PRIMARY KEY (workspace_id, user_id));
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY, user_id TEXT NOT NULL, workspace_id TEXT NOT NULL, csrf TEXT NOT NULL,
  created REAL NOT NULL, expires REAL NOT NULL);
CREATE TABLE IF NOT EXISTS login_attempts (email TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS login_codes (
  email TEXT PRIMARY KEY, code_hash TEXT NOT NULL, created REAL NOT NULL, expires REAL NOT NULL,
  tries INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS login_attempts_e ON login_attempts(email, at);
CREATE TABLE IF NOT EXISTS trial_claims (canon TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, at REAL NOT NULL);
CREATE TABLE IF NOT EXISTS api_keys (
  id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, name TEXT NOT NULL, key_hash TEXT NOT NULL UNIQUE,
  prefix TEXT NOT NULL, scopes TEXT NOT NULL, created REAL NOT NULL, revoked REAL, last_used REAL);
CREATE TABLE IF NOT EXISTS fonts (
  id TEXT PRIMARY KEY, workspace_id TEXT, family TEXT NOT NULL, style TEXT NOT NULL DEFAULT '',
  filename TEXT NOT NULL, sha256 TEXT NOT NULL, size INTEGER NOT NULL, licence TEXT NOT NULL, path TEXT NOT NULL,
  glyphs INTEGER, vn_ok INTEGER, info TEXT NOT NULL DEFAULT '{}', created REAL NOT NULL, deleted REAL);
CREATE TABLE IF NOT EXISTS uploads (
  id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, kind TEXT NOT NULL, filename TEXT NOT NULL, sha256 TEXT NOT NULL,
  size INTEGER NOT NULL, path TEXT NOT NULL, status TEXT NOT NULL, audit TEXT, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS documents (
  id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, title TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL,
  archived REAL, current_version TEXT);
CREATE TABLE IF NOT EXISTS versions (
  id TEXT PRIMARY KEY, document_id TEXT NOT NULL, workspace_id TEXT NOT NULL, number INTEGER NOT NULL,
  source TEXT NOT NULL, upload_id TEXT, font_id TEXT NOT NULL, chars INTEGER NOT NULL, words INTEGER NOT NULL,
  paragraphs INTEGER NOT NULL, text_path TEXT NOT NULL, text_sha256 TEXT NOT NULL, registry_doc_id TEXT,
  positions INTEGER, status TEXT NOT NULL, error TEXT, note TEXT NOT NULL DEFAULT '', created REAL NOT NULL,
  UNIQUE (document_id, number));
CREATE UNIQUE INDEX IF NOT EXISTS versions_registry ON versions(workspace_id, registry_doc_id)
  WHERE registry_doc_id IS NOT NULL;
CREATE TABLE IF NOT EXISTS batches (
  id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, version_id TEXT NOT NULL, count INTEGER NOT NULL,
  done INTEGER NOT NULL DEFAULT 0, failed INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL, job_id TEXT,
  source TEXT NOT NULL DEFAULT 'ui', created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS releases (
  id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, document_id TEXT NOT NULL, version_id TEXT NOT NULL,
  registry_doc_id TEXT NOT NULL, copy_index INTEGER, batch_id TEXT, recipient_ref TEXT NOT NULL,
  recipient_name TEXT NOT NULL DEFAULT '', recipient_contact TEXT NOT NULL DEFAULT '', order_ref TEXT NOT NULL DEFAULT '',
  amount INTEGER, currency TEXT NOT NULL DEFAULT 'VND', paid_at TEXT NOT NULL DEFAULT '', status TEXT NOT NULL,
  artifact_id TEXT, error TEXT, created REAL NOT NULL, issued REAL, delivered REAL, created_by TEXT,
  contact_purged REAL, downloaded REAL);
CREATE INDEX IF NOT EXISTS releases_copy2 ON releases(registry_doc_id, copy_index);
CREATE INDEX IF NOT EXISTS releases_ws ON releases(workspace_id, created);
CREATE TABLE IF NOT EXISTS artifacts (
  id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, kind TEXT NOT NULL, filename TEXT NOT NULL, path TEXT NOT NULL,
  sha256 TEXT NOT NULL, size INTEGER NOT NULL, job_id TEXT, meta TEXT NOT NULL DEFAULT '{}', created REAL NOT NULL,
  deleted REAL);
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, user_id TEXT, kind TEXT NOT NULL, status TEXT NOT NULL,
  progress REAL NOT NULL DEFAULT 0, stage TEXT NOT NULL DEFAULT '', spec TEXT NOT NULL, result TEXT, error TEXT,
  created REAL NOT NULL, started REAL, finished REAL, via TEXT NOT NULL DEFAULT 'ui');
CREATE INDEX IF NOT EXISTS jobs_ws ON jobs(workspace_id, created);
CREATE TABLE IF NOT EXISTS verifications (
  id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, document_id TEXT NOT NULL, version_id TEXT NOT NULL,
  evidence_sha256 TEXT NOT NULL, evidence_kind TEXT NOT NULL, page INTEGER, status TEXT NOT NULL, decision TEXT,
  matched_copy_id TEXT, result TEXT, job_id TEXT, user_id TEXT, created REAL NOT NULL,
  UNIQUE (version_id, evidence_sha256));
CREATE TABLE IF NOT EXISTS activity (
  id INTEGER PRIMARY KEY AUTOINCREMENT, workspace_id TEXT NOT NULL, user_id TEXT, at REAL NOT NULL,
  action TEXT NOT NULL, object_type TEXT, object_id TEXT, detail TEXT NOT NULL DEFAULT '{}');
CREATE INDEX IF NOT EXISTS activity_ws ON activity(workspace_id, at);
CREATE TABLE IF NOT EXISTS idempotency (
  workspace_id TEXT NOT NULL, key TEXT NOT NULL, route TEXT NOT NULL, request_hash TEXT NOT NULL,
  status TEXT NOT NULL, response TEXT, created REAL NOT NULL, PRIMARY KEY (workspace_id, key));
CREATE TABLE IF NOT EXISTS usage (
  workspace_id TEXT NOT NULL, day TEXT NOT NULL, metric TEXT NOT NULL, amount INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (workspace_id, day, metric));
CREATE TABLE IF NOT EXISTS ledger (
  id INTEGER PRIMARY KEY AUTOINCREMENT, workspace_id TEXT NOT NULL, at REAL NOT NULL, delta INTEGER NOT NULL,
  reason TEXT NOT NULL, ref TEXT, balance INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS rate (bucket TEXT NOT NULL, at REAL NOT NULL);
CREATE INDEX IF NOT EXISTS rate_b ON rate(bucket, at);
'''


class BadParam(ValueError):
    """A request value of the wrong type reached a query (a list where an id was expected...): the HTTP layer
    answers 400, never 500."""


def _checked(args):
    for a in args:
        if a is not None and not isinstance(a, (str, int, float, bytes)):
            raise BadParam(type(a).__name__)
        if isinstance(a, float) and a != a:
            raise BadParam('nan')
    return args


class DB:
    """One connection per thread (sqlite3 objects are not shared across threads); WAL so readers do not block
    the writer; BEGIN IMMEDIATE for every write transaction that reads before it writes."""

    def __init__(self, path: Path):
        self.path = str(path)
        self._local = threading.local()
        self._open = set()
        self._open_lock = threading.Lock()
        c = self.conn()
        # releases are matched by their random label (CPY id), never by registry index: after the registry is
        # restored from an older backup an index can come back with a fresh nonce, so it must not be unique here
        c.execute('DROP INDEX IF EXISTS releases_copy')
        c.executescript(SCHEMA)
        if 'downloaded' not in [r[1] for r in c.execute('PRAGMA table_info(releases)')]:   # preview DBs made before it
            c.execute('ALTER TABLE releases ADD COLUMN downloaded REAL')
        ws_cols = [r[1] for r in c.execute('PRAGMA table_info(workspaces)')]
        if 'trial_until' not in ws_cols:                                       # additive: Max trial end
            c.execute('ALTER TABLE workspaces ADD COLUMN trial_until REAL')
        # additive: plan synced from vietfont.vn (vfe.py) and the guest flag (no e-mail yet). Old code ignores them.
        for col, decl in (('vfe_plan', 'TEXT'), ('vfe_until', 'REAL'), ('vfe_synced', 'REAL'),
                          ('guest', 'INTEGER NOT NULL DEFAULT 0')):
            if col not in ws_cols:
                c.execute('ALTER TABLE workspaces ADD COLUMN %s %s' % (col, decl))
        # single use of plan tokens from vietfont.vn: a token id is kept until the token has expired anyway
        c.execute('CREATE TABLE IF NOT EXISTS vfe_tokens (jti TEXT PRIMARY KEY, exp REAL NOT NULL)')
        # the scheduler asks for queued jobs every 0.4 s and the fair-share order for each workspace's last start
        c.execute('CREATE INDEX IF NOT EXISTS jobs_status ON jobs(status, created)')
        c.execute('CREATE INDEX IF NOT EXISTS jobs_ws_started ON jobs(workspace_id, started)')
        c.execute('CREATE INDEX IF NOT EXISTS activity_obj ON activity(workspace_id, action, object_id, at)')
        row = c.execute("SELECT v FROM meta WHERE k='schema'").fetchone()
        if row is None:
            c.execute("INSERT INTO meta VALUES ('schema', ?)", (str(SCHEMA_VERSION),))
            c.commit()

    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, 'c', None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30.0, isolation_level=None, check_same_thread=False)  # used by one thread; close_all may close from another
            c.row_factory = sqlite3.Row
            c.execute('PRAGMA journal_mode=WAL')
            c.execute('PRAGMA foreign_keys=ON')
            c.execute('PRAGMA busy_timeout=30000')
            self._local.c = c
            with self._open_lock:
                self._open.add(c)
        return c

    def release(self):
        """Close this thread's connection (request threads are short-lived; without this they leak handles)."""
        c = getattr(self._local, 'c', None)
        if c is not None:
            self._local.c = None
            with self._open_lock:
                self._open.discard(c)
            try:
                c.close()
            except Exception:
                pass

    def close_all(self):
        with self._open_lock:
            conns, self._open = list(self._open), set()
        for c in conns:
            try:
                c.close()
            except Exception:
                pass

    def one(self, sql, args=()):
        r = self.conn().execute(sql, _checked(args)).fetchone()
        return dict(r) if r else None

    def all(self, sql, args=()):
        return [dict(r) for r in self.conn().execute(sql, _checked(args)).fetchall()]

    def run(self, sql, args=()):
        return self.conn().execute(sql, _checked(args))

    def tx(self):
        return _Tx(self.conn())

    def backup_to(self, dest: Path):
        dst = sqlite3.connect(str(dest))
        try:
            self.conn().backup(dst)
        finally:
            dst.close()


class _Tx:
    def __init__(self, c):
        self.c = c

    def __enter__(self):
        self.c.execute('BEGIN IMMEDIATE')
        return self.c

    def __exit__(self, et, ev, tb):
        if et is None:
            self.c.execute('COMMIT')
        else:
            self.c.execute('ROLLBACK')
        return False


def jdump(v) -> str:
    return json.dumps(v, ensure_ascii=False, separators=(',', ':'), default=str)


def jload(s, default=None):
    if s is None:
        return default
    try:
        return json.loads(s)
    except (TypeError, ValueError):
        return default


def now() -> float:
    return time.time()
