"""Silent error reports from this server to the VFE error inbox (docs/ERROR_REPORTS.md).

POST <config.TELEMETRY_ORIGIN>/report, schema 1, kind "auto", stage "shield", with the Origin header the VFE side
lists in SHIELD_ORIGINS. A report carries an error code, a step (request, job_<kind>, alert), where it happened
(exception type and code locations) and the Shield version. Never the exception message (it can carry user input),
document text, file names, e-mails, ids or addresses. Operator alerts carry their own text, which names only counts.

Sent by one background thread, so a request or a job never waits on the network. At most config.REPORTS_PER_HOUR
reports an hour and the same failure once per 30 minutes; a report that cannot be sent is dropped (the local
logs/errors.log line stays)."""
import json
import queue
import re
import secrets
import threading
import time
import traceback
import urllib.request
from pathlib import Path

from . import VERSION, config

SAME_FAILURE_SECONDS = 1800
_Q = queue.Queue(maxsize=50)
_LOCK = threading.Lock()
_seen = {}
_sent = []
_thread = None


def enabled() -> bool:
    return bool(config.TELEMETRY_ORIGIN and config.REPORT_ORIGIN)


def where(exc: BaseException) -> str:
    """'ValueError @ protect.py:812 < service.py:1050': the type and the last six code locations, newest first."""
    frames = traceback.extract_tb(exc.__traceback__)[-6:]
    return '%s @ %s' % (type(exc).__name__, ' < '.join('%s:%d' % (Path(f.filename).name, f.lineno) for f in reversed(frames)))


_FRAME = re.compile(r'File "([^"]+)", line (\d+)')
_EXC = re.compile(r'^([A-Za-z_][\w.]*)(?::|\s*$)', re.M)      # 'ValueError' or 'ValueError: …' at the start of a line


def where_from_traceback(text: str) -> str:
    """The same from a worker's stderr: code locations and the exception type, never the message after it."""
    frames = _FRAME.findall(text or '')[-6:]
    types = _EXC.findall(text or '')
    if not frames and not types:
        return ''
    kind = types[-1].rsplit('.', 1)[-1] if types else 'Error'
    return '%s @ %s' % (kind, ' < '.join('%s:%s' % (Path(f).name, n) for f, n in reversed(frames)))


def _slug(v, n, rx):
    v = re.sub(rx, '_', str(v or '').lower()).strip('_')[:n]
    return v or None


def report(code, step, detail='', message='') -> bool:
    """Queue one report. False when telemetry is off, the hourly cap is reached or the same failure was sent lately."""
    if not enabled():
        return False
    code = _slug(code, 32, r'[^a-z0-9_]+') or 'unknown'
    step = _slug(step, 20, r'[^a-z_]+') or 'server'
    detail, message = str(detail or '')[:600], str(message or '')[:1500]
    now = time.monotonic()
    key = (code, step, detail)
    with _LOCK:
        if now - _seen.get(key, -1e12) < SAME_FAILURE_SECONDS:
            return False
        _sent[:] = [t for t in _sent if now - t < 3600]
        if len(_sent) >= config.REPORTS_PER_HOUR:
            return False
        if len(_seen) > 500:
            for k in [k for k, t in _seen.items() if now - t >= SAME_FAILURE_SECONDS]:
                del _seen[k]
        _seen[key] = now
        _sent.append(now)
    body = {'v': 1, 'id': secrets.token_hex(12), 'kind': 'auto', 'stage': 'shield', 'code': code, 'step': step,
            'app': {'version': VERSION}}
    if detail:
        body['detail'] = detail
    if message:
        body['message'] = message
    try:
        _Q.put_nowait(body)
    except queue.Full:
        return False
    _start()
    return True


def report_exception(code, step, exc) -> bool:
    return report(code, step, where(exc))


def _start():
    global _thread
    with _LOCK:
        if _thread is None or not _thread.is_alive():
            _thread = threading.Thread(target=_run, name='shield-telemetry', daemon=True)
            _thread.start()


def _run():
    while True:
        body = _Q.get()
        try:
            post(body)
        except Exception:
            pass                                  # dropped: errors.log keeps the line


def post(body, timeout=10):
    req = urllib.request.Request(config.TELEMETRY_ORIGIN + '/report', data=json.dumps(body).encode('utf-8'), method='POST',
                                 headers={'Content-Type': 'application/json', 'Origin': config.REPORT_ORIGIN,
                                          'User-Agent': 'vfe-shield/' + VERSION})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        r.read(64)
        return r.status


def flush(timeout=5.0) -> bool:
    """Wait until the queue is empty (tests)."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if _Q.empty():
            time.sleep(0.05)
            return True
        time.sleep(0.02)
    return False
