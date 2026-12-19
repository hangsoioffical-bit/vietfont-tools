"""Completion handlers: turn a worker result into product rows (runs in the server process, after the child
exited). A handler never trusts a path or hash from the result blindly: artifacts must sit inside the job's own
directory and hash to what the engine gate recorded."""
from __future__ import annotations

import json
from pathlib import Path

from . import config, jobs
from .db import jdump, jload, now


def _inside(path, root) -> Path:
    p = Path(path).resolve()
    r = Path(root).resolve()
    if r not in p.parents and p != r:
        raise RuntimeError('worker returned a path outside its directory')
    return p


class Base:
    def __init__(self, svc):
        self.svc = svc
        self.db = svc.db

    def meta(self, job):
        return jload(job['spec'], {}) or {}

    def out_root(self, job):
        return Path(self.svc.ws_dir(job['workspace_id']))


class FontDone(Base):
    def done(self, job, res):
        m = self.meta(job)
        if not res.get('ok'):
            try:
                Path(m['path']).unlink()
            except OSError:
                pass
            return {'ok': False, 'error': res.get('error')}
        if res.get('preview_path'):               # the picker sample made by the capped job
            try:
                src = _inside(res['preview_path'], job['dir'])
                dest = self.svc.preview_path(m['font_id'])
                dest.parent.mkdir(parents=True, exist_ok=True)
                import os
                os.replace(src, dest)
            except (OSError, RuntimeError, KeyError):
                pass
        lic = 'ofl' if res.get('ofl') else m['licence']
        self.db.run('INSERT INTO fonts VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                    (m['font_id'], job['workspace_id'], res['family'], res.get('style', ''), m['filename'], m['sha256'],
                     m['size'], lic, m['path'], res.get('glyphs'), 1 if res.get('vn_ok') else 0,
                     jdump({'vn_missing': res.get('vn_missing', ''), 'warnings': res.get('warnings', [])}), now(), None))
        return {'ok': True, 'font_id': m['font_id'], 'family': res['family'], 'vn_ok': res.get('vn_ok'),
                'vn_missing': res.get('vn_missing', '')}


class AuditDone(Base):
    def done(self, job, res):
        m = self.meta(job)
        if not res.get('ok'):
            self.db.run("UPDATE uploads SET status='failed', audit=? WHERE id=?", (jdump({'error': res.get('error')}), m['upload_id']))
            return {'ok': False, 'error': res.get('error')}
        audit = {k: v for k, v in res.items() if k != 'ok'}
        st = 'ok' if res.get('supported') else 'refused'
        self.db.run('UPDATE uploads SET status=?, audit=? WHERE id=?', (st, jdump(audit), m['upload_id']))
        return {'ok': True, 'upload_id': m['upload_id'], 'supported': res.get('supported')}

    def recover(self, job):
        m = self.meta(job)
        self.db.run("UPDATE uploads SET status='failed' WHERE id=? AND status='auditing'", (m.get('upload_id'),))


INPUT_CODES = {'input_rejected', 'missing_glyphs', 'unsupported_style', 'unsupported_font', 'licence_refused'}


class ProtectDone(Base):
    def done(self, job, res):
        m = self.meta(job)
        try:
            Path(m.get('text_path', '')).unlink()
        except OSError:
            pass
        root = job['dir'] if 'dir' in job else None
        out = {'ok': bool(res.get('ok')), 'artifacts': [], 'refused': res.get('refused', []), 'error': res.get('error'),
               'chars': res.get('chars'), 'paragraphs': res.get('paragraphs')}
        work = self.svc.ws_dir(job['workspace_id'], 'work')
        for a in res.get('artifacts', []):
            p = _inside(a['path'], work)
            want = a['gate'].get('pdf_sha256') if a['kind'] == 'pdf' else a['sha256']
            title = (m.get('title') or 'tai-lieu')[:60]
            aid = self.svc.add_artifact(job['workspace_id'], a['kind'], p, '%s-bao-ve.%s' % (title, a['kind']), job['id'],
                                        {'gate': a['gate'], 'mode': a.get('mode')}, expect_sha=want)
            item = {'kind': a['kind'], 'artifact_id': aid, 'gate': a['gate'], 'mode': a.get('mode'),
                    'pages': a.get('pages'), 'strategy': a.get('strategy')}
            if a['kind'] == 'html':
                item['dom_sample'] = a.get('dom_sample', '')
            else:
                item['extract_before'] = a.get('extract_before', '')
                item['extract_after'] = a.get('extract_after', '')
                for k in ('before_png', 'after_png'):
                    if a.get(k):
                        item[k] = self.svc.add_artifact(job['workspace_id'], 'png', _inside(a[k], work), k + '.png', job['id'],
                                                        {'preview': k})
            out['artifacts'].append(item)
        if not out['artifacts']:
            out['ok'] = False
            out['status'] = 'failed'
            # refused for its INPUT (text the engine cannot set): the day's count is given back. Time and memory
            # limits are not refunded (that would make heavy jobs free to repeat).
            codes = [r.get('code') for r in out['refused']] + [(res.get('error') or {}).get('code')]
            codes = [c for c in codes if c]
            if codes and all(c in INPUT_CODES for c in codes):
                self.svc.refund_protect(job['workspace_id'], m)
                out['refunded'] = True
        self.svc.log_raw(job['workspace_id'], job['user_id'], 'protect.done' if out['artifacts'] else 'protect.refused', 'job',
                         job['id'], {'artifacts': [x['artifact_id'] for x in out['artifacts']],
                                     'refused': [r.get('kind') for r in out['refused']]})
        return out


class RegisterDone(Base):
    def done(self, job, res):
        m = self.meta(job)
        vid = m['version_id']
        if not res.get('ok'):
            err = res.get('error') or {}
            self.db.run("UPDATE versions SET status='failed', error=? WHERE id=?", (jdump(err), vid))
            self.svc.log_raw(job['workspace_id'], job['user_id'], 'version.failed', 'version', vid, {'code': err.get('code')})
            return {'ok': False, 'error': err}
        status = 'ready' if res['positions'] >= config.TRACE_MIN_POSITIONS else 'insufficient'
        with self.db.tx() as c:
            c.execute('UPDATE versions SET registry_doc_id=?, positions=?, status=? WHERE id=?',
                      (res['doc_id'], res['positions'], status, vid))
            if status == 'ready':
                c.execute('UPDATE documents SET current_version=?, updated=? WHERE id=?', (vid, now(), m['document_id']))
        if res.get('preview_png'):
            work = self.svc.ws_dir(job['workspace_id'], 'versions')
            self.svc.add_artifact(job['workspace_id'], 'png', _inside(res['preview_png'], work), 'xem-truoc.png', job['id'],
                                  {'version_id': vid, 'preview': 'reference'})
        self.svc.log_raw(job['workspace_id'], job['user_id'], 'version.ready' if status == 'ready' else 'version.insufficient',
                         'version', vid, {'positions': res['positions']})
        return {'ok': True, 'version_id': vid, 'positions': res['positions'], 'status': 'done',
                'capacity': self.svc.capacity(res['positions'])}


    def recover(self, job):
        m = self.meta(job)
        self.db.run("UPDATE versions SET status='failed', error=? WHERE id=? AND status='registering'",
                    (jdump({'code': 'interrupted', 'message': 'máy chủ khởi động lại khi đang đăng ký'}), m.get('version_id')))


class IssueDone(Base):
    def done(self, job, res):
        m = self.meta(job)
        bid = m['batch_id']
        ws = job['workspace_id']
        work = self.svc.ws_dir(ws, 'work')
        ok = failed = 0
        seen = set()
        for c in res.get('copies', []):
            cid = c['copy_id']
            seen.add(cid)
            row = self.db.one('SELECT * FROM releases WHERE id=? AND workspace_id=? AND batch_id=?', (cid, ws, bid))
            if not row:
                continue
            if c['status'] == 'ready':
                try:
                    aid = self.svc.add_artifact(ws, 'pdf', _inside(c['path'], work), '%s.pdf' % cid, job['id'],
                                                {'release': cid, 'gate': c.get('gate')}, expect_sha=c['sha256'])
                    self.db.run("UPDATE releases SET status='ready', copy_index=?, artifact_id=?, issued=? WHERE id=?",
                                (c['copy_index'], aid, now(), cid))
                    ok += 1
                except Exception:
                    self.svc.refuse_label(ws, row['registry_doc_id'], cid, 'product layer refused the artifact, not delivered')
                    self.db.run("UPDATE releases SET status='refused', copy_index=?, error=? WHERE id=?",
                                (c.get('copy_index'), 'integrity', cid))
                    failed += 1
            else:
                self.svc.refuse_label(ws, row['registry_doc_id'], cid, 'worker refused the copy, not delivered')
                self.db.run("UPDATE releases SET status='refused', copy_index=?, error=? WHERE id=?",
                            (c.get('copy_index'), c.get('error') or 'refused', cid))
                failed += 1
        # copies the worker never reported (crash, timeout, cancel): the registry row may exist (it is written before
        # the render), so refuse it by label BEFORE leaving 'issuing'; such a copy was never delivered
        for row in self.db.all("SELECT * FROM releases WHERE batch_id=? AND workspace_id=? AND status='issuing'", (bid, ws)):
            if row['id'] not in seen:
                self.svc.refuse_label(ws, row['registry_doc_id'], row['id'], 'interrupted issuance, not delivered')
                self.db.run("UPDATE releases SET status='interrupted', error=? WHERE id=?",
                            ((res.get('error') or {}).get('code', 'interrupted'), row['id']))
                failed += 1
        if not res.get('copies'):
            self.recover(job)
        st = 'done' if ok and not failed else ('partial' if ok else 'failed')
        self.db.run('UPDATE batches SET done=?, failed=?, status=? WHERE id=?', (ok, failed, st, bid))
        self.svc.log_raw(ws, job['user_id'], 'release.batch_done', 'batch', bid, {'ready': ok, 'refused': failed})
        return {'ok': ok > 0, 'batch_id': bid, 'ready': ok, 'refused': failed, 'error': res.get('error'),
                'status': 'done' if ok else 'failed'}

    def recover(self, job):
        """After a crash: every copy of the batch still 'issuing' was never delivered. Any registry row the worker
        wrote under those labels is marked refused, so it can never be an accusation candidate; the Copy IDs are
        not reused (a new issuance gets new ids)."""
        m = self.meta(job)
        ws = job['workspace_id']
        rows = self.db.all("SELECT * FROM releases WHERE batch_id=? AND workspace_id=? AND status='issuing'", (m.get('batch_id'), ws))
        if not rows:
            return
        rp = self.svc.registry_path(ws)
        if rp.exists():
            from shield.trace.registry import Registry
            reg = Registry(rp, create=False)
            try:
                labels = {r['id'] for r in rows}
                for idx, label, refused in reg.copy_status(rows[0]['registry_doc_id']):
                    if label in labels and refused is None:
                        reg.refuse_copy(rows[0]['registry_doc_id'], idx, reason='interrupted issuance, not delivered')
            finally:
                reg.close()
        for r in rows:
            self.db.run("UPDATE releases SET status='interrupted', error='interrupted' WHERE id=?", (r['id'],))
        self.db.run("UPDATE batches SET status='failed' WHERE id=? AND status IN ('queued','running')", (m.get('batch_id'),))


EXPLAIN = {
    'copy identified': 'Dấu trong tệp khớp với một bản phát hành, với xác suất nhận nhầm không quá 1 phần triệu. '
                       'Kết quả chỉ ra BẢN PHÁT HÀNH, không chứng minh người nhận bản đó là người làm rò rỉ.',
    'several copies identified (collusion or mixed evidence)':
        'Dấu khớp với nhiều bản phát hành: có thể nhiều bản đã bị trộn lại. Không kết luận về người nào.',
    'insufficient evidence': 'Chưa đủ bằng chứng: tệp không mang đủ dấu để nhận diện, hoặc không khớp bản nào đã phát hành. '
                             'Đây không phải kết luận "vô can" hay "có lỗi".',
}


class VerifyDone(Base):
    def done(self, job, res):
        m = self.meta(job)
        vfid = m['verification_id']
        ws = job['workspace_id']
        if not res.get('ok'):
            self.db.run("UPDATE verifications SET status='failed', result=? WHERE id=?", (jdump({'error': res.get('error')}), vfid))
            return {'ok': False, 'error': res.get('error')}
        s = res['summary']
        matched = []
        for a in (s.get('accused') or []):
            # only copies that actually went out can be named; refused/withdrawn/interrupted ones never were delivered
            r = self.db.one("SELECT id, recipient_ref, order_ref, status FROM releases WHERE id=? AND workspace_id=? "
                            "AND status IN ('ready','delivered')", (a['label'], ws))
            if r:
                matched.append(r)
        decision = s['decision']
        if decision == 'copy identified' and not matched:
            decision = 'insufficient evidence'          # never name something we cannot map back
        result = {'decision': decision, 'explain': EXPLAIN.get(decision, ''), 'matched': matched,
                  'positions_observed': s.get('positions_observed'), 'positions_total': s.get('positions_total'),
                  'alpha': s.get('alpha_familywise'), 'pages_tried': s.get('pages_tried'), 'page_tested': s.get('page_tested'),
                  # deliberately not shown: whether tampering was noticed, the manifest's copy index, per-channel detail
                  # (they would tell someone trying removal attacks how close they are: an oracle)
                  'caveats': s.get('caveats', [])}
        self.db.run("UPDATE verifications SET status='done', decision=?, matched_copy_id=?, result=? WHERE id=?",
                    (decision, matched[0]['id'] if len(matched) == 1 else None, jdump(result), vfid))
        self.svc.log_raw(ws, job['user_id'], 'verify.done', 'verification', vfid,
                         {'decision': decision, 'matched': [x['id'] for x in matched]})
        return {'ok': True, 'verification_id': vfid, 'decision': decision}

    def recover(self, job):
        m = self.meta(job)
        self.db.run("UPDATE verifications SET status='failed' WHERE id=? AND status='running'", (m.get('verification_id'),))


def install(svc):
    jobs.register_handler('font', FontDone(svc))
    jobs.register_handler('audit', AuditDone(svc))
    jobs.register_handler('protect', ProtectDone(svc))
    jobs.register_handler('register', RegisterDone(svc))
    jobs.register_handler('issue', IssueDone(svc))
    jobs.register_handler('verify', VerifyDone(svc))
