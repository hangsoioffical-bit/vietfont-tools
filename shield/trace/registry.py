"""Local Trace registry (SQLite) and issuer keys.

The registry stores, per document, what the issuer needs to re-derive and decode every copy: the protected
font, the unit plan (symbols, chains, codes), layout parameters, the code parameters and the signed document
manifest. Codewords are never stored: they are re-derived from the issuer master key (HMAC_DRBG), so a stolen
registry without the key cannot produce or attribute copies. Every copy record carries a random 128-bit issuance
nonce that enters the codeword seed: copy indices are only unique within one registry state, so a registry
restored from a backup, or a second registry started from the same file, hands out an index again; with the
nonce the new recipient still gets a fresh codeword and the earlier recipient's leak matches no record instead
of matching the new recipient (REMEDIATION-LOG F-003). Rows written before the nonce existed (NULL) keep the
legacy derivation. Copy labels are pseudonymous strings chosen by
the issuer (Shield never needs a person's name).
"""
from __future__ import annotations

import json
import os
import secrets
import sqlite3
import time
from pathlib import Path

import license_core
from shield.core.keys import derive
from shield.errors import KeyNotFound, MalformedEvidence, RegistryConflict, TraceError

SCHEMA = '''
CREATE TABLE IF NOT EXISTS issuers (issuer_id TEXT PRIMARY KEY, public_key BLOB NOT NULL, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS documents (
    doc_id TEXT PRIMARY KEY, issuer_id TEXT NOT NULL, created TEXT NOT NULL, code_mode TEXT NOT NULL,
    n_positions INTEGER NOT NULL, params TEXT NOT NULL, manifest TEXT NOT NULL, font BLOB NOT NULL,
    model TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS copies (
    doc_id TEXT NOT NULL, copy_index INTEGER NOT NULL, label TEXT NOT NULL, created TEXT NOT NULL,
    nonce TEXT, refused TEXT, PRIMARY KEY (doc_id, copy_index));
'''


class IssuerKey:
    """Issuer master key (32 random bytes, kept outside the repository) and derived signing key."""

    def __init__(self, master: bytes, issuer_id: str):
        if len(master) != 32:
            raise TraceError('issuer master key must be 32 bytes')
        self.master = master
        self.issuer_id = issuer_id
        self._seed = derive(master, 'ed25519-signing-seed')
        self.public_key = license_core.public_key(self._seed)

    def sign(self, message: bytes) -> bytes:
        return license_core.sign(message, self._seed)

    @property
    def fingerprint(self) -> str:
        import hashlib
        return hashlib.sha256(bytes(self.public_key)).hexdigest()[:16]

    @classmethod
    def load(cls, path):
        """Load an existing key; never creates one (REMEDIATION-LOG F-008: a mistyped path used to create a
        new key and verification then quietly found nothing)."""
        p = Path(path)
        if not p.is_file():
            raise KeyNotFound('no issuer key file at %s (create keys only with register / load_or_create)' % p)
        try:
            d = json.loads(p.read_text(encoding='utf-8'))
            return cls(bytes.fromhex(d['master']), str(d['issuer_id']))
        except Exception as exc:
            raise KeyNotFound('%s is not a readable issuer key file (%s)' % (p, type(exc).__name__)) from exc

    @classmethod
    def load_or_create(cls, path):
        p = Path(path)
        if p.exists():
            return cls.load(p)
        p.parent.mkdir(parents=True, exist_ok=True)
        k = cls(secrets.token_bytes(32), secrets.token_hex(8))
        p.write_text(json.dumps({'issuer_id': k.issuer_id, 'master': k.master.hex(),
                                 'note': 'VFE Shield Trace issuer key - test key, keep out of repositories'}),
                     encoding='utf-8')
        try:
            os.chmod(p, 0o600)
        except OSError:
            pass
        return k


_OLD_REFUSAL_PREFIX = '[REFUSED: failed release check, not delivered] '   # label marker before R-008a


class Registry:
    def __init__(self, path, create=True):
        """Open the registry at `path`. create=False (every read path: issue, detect, verify) refuses a path
        that does not exist instead of creating an empty registry there (R-005c)."""
        import os
        self.path = str(path)
        if not create and not os.path.isfile(self.path):
            from shield.errors import InputRejected
            raise InputRejected('no registry at %s (read commands never create one; `register` does)' % self.path,
                                registry=self.path)
        self.db = sqlite3.connect(self.path, timeout=60.0)   # writers queue on the file lock (O-04)
        self.db.executescript(SCHEMA)
        cols = [r[1] for r in self.db.execute('PRAGMA table_info(copies)')]
        if 'nonce' not in cols:                                # registry created before F-003
            self.db.execute('ALTER TABLE copies ADD COLUMN nonce TEXT')
            self.db.commit()
        if 'refused' not in cols:                              # registry created before R-008a
            self.db.execute('ALTER TABLE copies ADD COLUMN refused TEXT')
            # refusals were recorded as this label prefix: carry them over (a delivered copy whose label began
            # the same way is then excluded from accusation, the safe side of the old ambiguity)
            self.db.execute('UPDATE copies SET refused=? WHERE substr(label, 1, ?)=?',
                            (_OLD_REFUSAL_PREFIX.strip('[] '), len(_OLD_REFUSAL_PREFIX), _OLD_REFUSAL_PREFIX))
            self.db.commit()

    def close(self):
        self.db.close()

    def add_issuer(self, key: IssuerKey):
        self.db.execute('INSERT OR IGNORE INTO issuers VALUES (?,?,?)',
                        (key.issuer_id, key.public_key, time.strftime('%Y-%m-%dT%H:%M:%S')))
        self.db.commit()

    def issuer_public_key(self, issuer_id):
        r = self.db.execute('SELECT public_key FROM issuers WHERE issuer_id=?', (issuer_id,)).fetchone()
        return r[0] if r else None

    def has_document(self, doc_id) -> bool:
        return self.db.execute('SELECT 1 FROM documents WHERE doc_id=?', (doc_id,)).fetchone() is not None

    def add_document(self, doc_id, issuer_id, code_mode, n_positions, params, manifest, font, model):
        try:
            self.db.execute('INSERT INTO documents VALUES (?,?,?,?,?,?,?,?,?)',
                            (doc_id, issuer_id, time.strftime('%Y-%m-%dT%H:%M:%S'), code_mode, n_positions,
                             json.dumps(params), json.dumps(manifest), font, json.dumps(model)))
            self.db.commit()
        except sqlite3.IntegrityError as exc:
            self.db.rollback()
            raise RegistryConflict('document id %s is already registered' % doc_id, doc_id=doc_id) from exc

    def document(self, doc_id):
        r = self.db.execute('SELECT doc_id, issuer_id, created, code_mode, n_positions, params, manifest, font, model '
                            'FROM documents WHERE doc_id=?', (doc_id,)).fetchone()
        if not r:
            raise MalformedEvidence('unknown document %s' % doc_id)
        return {'doc_id': r[0], 'issuer_id': r[1], 'created': r[2], 'code_mode': r[3], 'n_positions': r[4],
                'params': json.loads(r[5]), 'manifest': json.loads(r[6]), 'font': r[7], 'model': json.loads(r[8])}

    def documents(self):
        return [r[0] for r in self.db.execute('SELECT doc_id FROM documents ORDER BY created')]

    def add_copy(self, doc_id, label):
        return self.new_copy(doc_id, label)[0]

    def new_copy(self, doc_id, label):
        """Record a new copy; returns (copy_index, nonce bytes). The nonce is fresh randomness per issuance."""
        if str(label).lstrip().upper().startswith('[REFUSED'):
            from shield.errors import InputRejected
            # refusal is the `refused` column (R-008a); a label must not look like the old refusal marker
            raise InputRejected('a copy label may not start with "[REFUSED"', label=str(label)[:80])
        nonce = secrets.token_bytes(16)
        # BEGIN IMMEDIATE takes the write lock before reading MAX(copy_index), so concurrent issuers on the
        # same registry file are serialised instead of racing for the same index (REMEDIATION-LOG O-04).
        own = not self.db.in_transaction
        if own:
            self.db.execute('BEGIN IMMEDIATE')
        try:
            r = self.db.execute('SELECT COALESCE(MAX(copy_index), -1) + 1 FROM copies WHERE doc_id=?',
                                (doc_id,)).fetchone()
            idx = int(r[0])
            self.db.execute('INSERT INTO copies (doc_id, copy_index, label, created, nonce) VALUES (?,?,?,?,?)',
                            (doc_id, idx, label, time.strftime('%Y-%m-%dT%H:%M:%S'), nonce.hex()))
            self.db.commit()
        except BaseException:
            if own:
                self.db.rollback()
            raise
        return idx, nonce

    def refuse_copy(self, doc_id, copy_index, reason='failed release check, not delivered'):
        """Mark an issued copy that failed its release check and was never delivered (column `refused`, set only
        here; the label is not touched, R-008a). The row (index and nonce) stays, so the index is never reused;
        a refused copy is not an accusation candidate."""
        self.db.execute('UPDATE copies SET refused=? WHERE doc_id=? AND copy_index=? AND refused IS NULL',
                        (reason, doc_id, copy_index))
        self.db.commit()

    def copy_status(self, doc_id):
        """[(copy_index, label, refusal reason or None)] in index order."""
        return list(self.db.execute('SELECT copy_index, label, refused FROM copies WHERE doc_id=? '
                                    'ORDER BY copy_index', (doc_id,)))

    def copy_records(self, doc_id, include_refused=True):
        """[(copy_index, label, nonce bytes)] in index order; nonce is b'' for rows written before F-003.
        include_refused=False leaves out copies refused at issue (never delivered)."""
        return [(r[0], r[1], bytes.fromhex(r[2]) if r[2] else b'')
                for r in self.db.execute('SELECT copy_index, label, nonce, refused FROM copies WHERE doc_id=? '
                                         'ORDER BY copy_index', (doc_id,))
                if include_refused or r[3] is None]

    def copy_nonce(self, doc_id, copy_index):
        r = self.db.execute('SELECT nonce FROM copies WHERE doc_id=? AND copy_index=?', (doc_id, copy_index)).fetchone()
        if r is None:
            raise TraceError('unknown copy %s/%d' % (doc_id, copy_index))
        return bytes.fromhex(r[0]) if r[0] else b''

    def copies(self, doc_id):
        return [(r[0], r[1]) for r in self.db.execute('SELECT copy_index, label FROM copies WHERE doc_id=? '
                                                      'ORDER BY copy_index', (doc_id,))]
