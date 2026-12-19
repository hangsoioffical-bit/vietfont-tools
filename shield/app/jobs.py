"""Job queue and runner.

Every engine call runs in a child process (`python -m shield.app.worker <job_dir>`):
* wall-clock watchdog in the parent (kills the whole process tree, Chromium included) and in the child;
* memory cap per process and for the whole tree (worker + Chromium): a Windows job object
  (PROCESS_MEMORY + JOB_MEMORY + KILL_ON_JOB_CLOSE, optional CPU hard cap), on Linux a session-wide /proc watchdog
  and a process-group kill, so a decompression bomb or a hostile font ends one job, not the server;
* below-normal priority, no console window;
* concurrency: MAX_RUNNING_JOBS for the server, the plan's `jobs.parallel` per workspace, FIFO otherwise; the light
  lane (audits, font checks) LIGHT_JOBS_PER_WORKSPACE per workspace with a LIGHT_WALL_SECONDS wall clock;
* memory budget: a job starts only while the caps of all running jobs plus its own fit JOBS_MEMORY_BUDGET_MB and the
  machine has that much free (a job that would not fit waits in the queue);
* partial results: a worker may append finished items to partial.jsonl (Trace issuing); a job cut by its wall
  clock or memory cap still hands those to its completion handler;
* progress: the child appends events to progress.jsonl, the runner copies the newest into the jobs table;
* completion handlers (service.py) turn a result into product rows; a handler error fails the job;
* restart recovery: jobs left 'running' by a crash are failed and their handler's `recover` runs (releases are
  reconciled with the registry, never re-used).
Temporary job directories are removed after completion except the artifacts the handler moved out.
"""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import config, ids, telemetry
from .db import DB, jdump, jload, now

LIGHT_KINDS = {'audit', 'font'}
HANDLERS = {}        # kind -> object with done(job, result) and optional recover(job)


def register_handler(kind, handler):
    HANDLERS[kind] = handler


# ------------------------------------------------------------------------------------- process-tree limits
def _tree_rss_linux(sid: int) -> int:
    """Resident bytes of every process in session `sid` (the worker and the Chromium it started), from /proc."""
    total, page = 0, os.sysconf('SC_PAGE_SIZE')
    for name in os.listdir('/proc'):
        if not name.isdigit():
            continue
        try:
            with open('/proc/%s/stat' % name, 'rb') as f:
                st = f.read().rsplit(b')', 1)[1].split()
            if int(st[3]) == sid:                     # field 6 (session) after "pid (comm)"
                total += int(st[21]) * page           # field 24 (rss pages)
        except (OSError, ValueError, IndexError):
            continue
    return total


class _PosixTree:
    """Linux / macOS servers: the worker leads its own session, so the whole tree (Chromium included) is killed with
    one signal, and its resident memory is summed from /proc and checked about once a second (there is no job
    object; RLIMIT_AS would break Chromium, which reserves terabytes of address space)."""

    def __init__(self, tree_mb):
        self.limit = tree_mb << 20 if tree_mb else 0
        self.pid = None
        self.peak = 0
        self.exceeded = False
        self._next = 0.0

    def assign(self, popen):
        self.pid = popen.pid
        try:
            os.setpriority(os.PRIO_PROCESS, popen.pid, 5)    # the web server stays responsive under load
        except (AttributeError, OSError):
            pass

    def check(self):
        if not self.limit or not self.pid or not os.path.isdir('/proc') or time.time() < self._next:
            return
        self._next = time.time() + 1.0
        rss = _tree_rss_linux(self.pid)
        self.peak = max(self.peak, rss)
        if rss > self.limit:
            self.exceeded = True
            self.kill()

    def kill(self):
        if self.pid:
            import signal
            try:
                os.killpg(self.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass

    def close(self):
        self.kill()                                    # leftovers (an orphaned Chromium) end with the job
        self.pid = None


class _JobObject:
    """Windows: one job object per job. Per-process cap (JOB_MEMORY_MB), cap on the whole tree (JOB_TREE_MEMORY_MB:
    the worker plus every Chromium process; before, only each process was capped, so the tree could take several
    times the cap), optional CPU hard cap (JOB_CPU_PERCENT of the machine), KILL_ON_JOB_CLOSE."""
    exceeded = False

    def __init__(self, memory_mb, tree_mb=0, cpu_percent=0):
        self.h = None
        if os.name != 'nt':
            return
        k32 = ctypes.windll.kernel32

        class IO(ctypes.Structure):
            _fields_ = [(n, ctypes.c_ulonglong) for n in ('r', 'w', 'o', 'rb', 'wb', 'ob')]

        class BASIC(ctypes.Structure):
            _fields_ = [('PerProcessUserTimeLimit', ctypes.c_longlong), ('PerJobUserTimeLimit', ctypes.c_longlong),
                        ('LimitFlags', ctypes.c_uint32), ('MinimumWorkingSetSize', ctypes.c_size_t),
                        ('MaximumWorkingSetSize', ctypes.c_size_t), ('ActiveProcessLimit', ctypes.c_uint32),
                        ('Affinity', ctypes.c_size_t), ('PriorityClass', ctypes.c_uint32),
                        ('SchedulingClass', ctypes.c_uint32)]

        class EXT(ctypes.Structure):
            _fields_ = [('Basic', BASIC), ('Io', IO), ('ProcessMemoryLimit', ctypes.c_size_t),
                        ('JobMemoryLimit', ctypes.c_size_t), ('PeakProcessMemoryUsed', ctypes.c_size_t),
                        ('PeakJobMemoryUsed', ctypes.c_size_t)]
        k32.CreateJobObjectW.restype = ctypes.c_void_p
        h = k32.CreateJobObjectW(None, None)
        if not h:
            return
        info = EXT()
        info.Basic.LimitFlags = 0x100 | 0x2000          # PROCESS_MEMORY | KILL_ON_JOB_CLOSE
        info.ProcessMemoryLimit = memory_mb * 1024 * 1024
        if tree_mb:
            info.Basic.LimitFlags |= 0x200              # JOB_MEMORY: committed memory of the whole tree
            info.JobMemoryLimit = tree_mb * 1024 * 1024
        ok = k32.SetInformationJobObject(ctypes.c_void_p(h), 9, ctypes.byref(info), ctypes.sizeof(info))
        if not ok:
            k32.CloseHandle(ctypes.c_void_p(h))
            return
        if cpu_percent and 0 < cpu_percent < 100:
            class CPU(ctypes.Structure):
                _fields_ = [('ControlFlags', ctypes.c_uint32), ('CpuRate', ctypes.c_uint32)]
            c = CPU(0x1 | 0x4, int(cpu_percent * 100))     # ENABLE | HARD_CAP; CpuRate in 1/100 % of the machine
            k32.SetInformationJobObject(ctypes.c_void_p(h), 15, ctypes.byref(c), ctypes.sizeof(c))
        self.h = h

    def check(self):
        pass                                           # the job object enforces its limits itself

    def assign(self, popen):
        if self.h and os.name == 'nt':
            ctypes.windll.kernel32.AssignProcessToJobObject(ctypes.c_void_p(self.h), ctypes.c_void_p(int(popen._handle)))

    def kill(self):
        if self.h and os.name == 'nt':
            ctypes.windll.kernel32.TerminateJobObject(ctypes.c_void_p(self.h), 9)

    def close(self):
        if self.h and os.name == 'nt':
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(self.h))   # KILL_ON_JOB_CLOSE ends leftovers
            self.h = None


def _tree_cap(lane):
    return config.JOB_LIGHT_TREE_MEMORY_MB if lane == 'light' else config.JOB_TREE_MEMORY_MB


def _free_memory_mb():
    """Memory the machine can still give (MB), or None when it cannot be read."""
    try:
        if os.name == 'nt':
            class MS(ctypes.Structure):
                _fields_ = [('dwLength', ctypes.c_uint32), ('dwMemoryLoad', ctypes.c_uint32)] + \
                           [(n, ctypes.c_ulonglong) for n in ('total', 'avail', 'tpf', 'apf', 'tv', 'av', 'aev')]
            m = MS()
            m.dwLength = ctypes.sizeof(MS)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
                return m.total >> 20, m.avail >> 20
            return None
        info = {}
        with open('/proc/meminfo') as f:
            for line in f:
                k, v = line.split(':', 1)
                info[k] = int(v.split()[0])
        total, avail = info['MemTotal'] >> 10, info.get('MemAvailable', info.get('MemFree', 0)) >> 10
        try:                                    # in a container: its cgroup limit, not the host's memory
            lim = open('/sys/fs/cgroup/memory.max').read().strip()
            if lim != 'max':
                lim = int(lim) >> 20
                cur = int(open('/sys/fs/cgroup/memory.current').read().strip()) >> 20
                total, avail = min(total, lim), min(avail, max(0, lim - cur))
        except (OSError, ValueError):
            pass
        return total, avail
    except Exception:
        return None


def _memory_budget():
    """(budget for the caps of all running jobs, memory free now) in MB."""
    m = _free_memory_mb()
    budget = config.JOBS_MEMORY_BUDGET_MB or ((m[0] - 512) if m else 1 << 20)
    return budget, (m[1] - 256 if m else None)


def _partials(d: Path):
    """Items a worker reported one by one (partial.jsonl), each line written after its file was complete."""
    f = d / 'partial.jsonl'
    if not f.exists():
        return []
    out = []
    try:
        for line in f.read_text(encoding='utf-8').splitlines():
            v = jload(line)
            if isinstance(v, dict):
                out.append(v)
    except OSError:
        pass
    return out


# ------------------------------------------------------------------------------------- runner
class Runner:
    def __init__(self, db: DB, plan_of):
        self.db = db
        self.plan_of = plan_of          # workspace_id -> plan id (for the per-workspace parallel limit)
        self.root = config.data_dir() / 'jobs'
        self.running = {}               # job_id -> (popen, jobobject, started)
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.cancelled = set()
        self.thread = threading.Thread(target=self._loop, name='shield-jobs', daemon=True)

    def start(self):
        self._recover()
        self.thread.start()

    def job_dir(self, job_id):
        return self.root / job_id

    def submit(self, workspace_id, user_id, kind, spec, via='ui', meta=None, wall_seconds=None):
        """`spec` goes to the worker (paths, options); `meta` (product ids only, no content) stays in the jobs
        table for the completion handler and the UI. `wall_seconds`: this job's wall clock (the plan's, for Trace
        issuing); light jobs always get LIGHT_WALL_SECONDS."""
        jid = ids.new('JOB')
        d = self.job_dir(jid)
        d.mkdir(parents=True)
        wall = config.LIGHT_WALL_SECONDS if kind in LIGHT_KINDS else int(wall_seconds or config.JOB_WALL_SECONDS)
        spec = dict(spec, op=spec.get('op', kind), wall_seconds=wall)
        (d / 'spec.json').write_text(json.dumps(spec, ensure_ascii=False), encoding='utf-8')
        self.db.run('INSERT INTO jobs (id, workspace_id, user_id, kind, status, spec, created, via) VALUES (?,?,?,?,?,?,?,?)',
                    (jid, workspace_id, user_id, kind, 'queued', jdump(dict(meta or {}, op=spec['op'])), now(), via))
        return jid

    def cancel(self, job_id):
        with self.lock:
            self.cancelled.add(job_id)
            r = self.running.get(job_id)
        if r:
            r[1].kill()
        else:
            self.db.run("UPDATE jobs SET status='cancelled', finished=? WHERE id=? AND status='queued'", (now(), job_id))

    # -- loop
    def _loop(self):
        while not self.stop.is_set():
            try:
                self._tick()
            except Exception:                      # the loop must survive anything a job does
                pass
            self.stop.wait(0.4)

    def _tick(self):
        for jid in list(self.running):
            self._poll(jid)
        # two lanes: light jobs (structure audit, font check) never wait behind a long render
        busy = {'light': 0, 'heavy': 0}
        per_ws = {'light': {}, 'heavy': {}}
        committed = 0
        for jid in list(self.running):
            row = self.db.one('SELECT workspace_id, kind FROM jobs WHERE id=?', (jid,))
            if not row:
                continue
            lane = 'light' if row['kind'] in LIGHT_KINDS else 'heavy'
            busy[lane] += 1
            per_ws[lane][row['workspace_id']] = per_ws[lane].get(row['workspace_id'], 0) + 1
            committed += _tree_cap(lane)
        cap = {'light': config.MAX_LIGHT_JOBS, 'heavy': config.MAX_RUNNING_JOBS}
        if busy['light'] >= cap['light'] and busy['heavy'] >= cap['heavy']:
            return
        if not self.db.one("SELECT 1 FROM jobs WHERE status='queued' LIMIT 1"):     # index (status, created)
            return
        from . import plans
        # fair share: the workspace that started a job least recently goes first (FIFO inside a workspace), so one
        # workspace with a full queue cannot hold the server's only render slot for hours
        queued = self.db.all("SELECT j.id, j.workspace_id, j.kind, j.created, "
                             "(SELECT MAX(started) FROM jobs s WHERE s.workspace_id=j.workspace_id) last "
                             "FROM jobs j WHERE j.status='queued' ORDER BY j.created LIMIT 500")
        last = {r['workspace_id']: r['last'] or 0 for r in queued}
        budget, free = _memory_budget()
        while queued:
            row = min(queued, key=lambda r: (last[r['workspace_id']], r['created']))
            queued.remove(row)
            lane = 'light' if row['kind'] in LIGHT_KINDS else 'heavy'
            if busy[lane] >= cap[lane]:
                continue
            ws = row['workspace_id']
            lim = (config.LIGHT_JOBS_PER_WORKSPACE if lane == 'light'
                   else plans.quota(self.plan_of(ws), 'jobs.parallel') or 1)
            if per_ws[lane].get(ws, 0) >= lim:
                continue
            need_mb = _tree_cap(lane)
            if busy['light'] + busy['heavy'] and (committed + need_mb > budget or (free is not None and need_mb > free)):
                continue                                # waits until a running job ends (one job always may run)
            per_ws[lane][ws] = per_ws[lane].get(ws, 0) + 1
            busy[lane] += 1
            committed += need_mb
            if free is not None:
                free -= need_mb
            last[ws] = time.time()
            self._launch(row['id'])

    def _launch(self, jid):
        d = self.job_dir(jid)
        env = dict(os.environ)
        env['PYTHONPATH'] = str(config.REPO) + os.pathsep + env.get('PYTHONPATH', '')
        env['PYTHONIOENCODING'] = 'utf-8'
        # OpenBLAS commits a buffer per core at import (~350 MB on 12 threads, counted by the job memory cap);
        # Shield's linear algebra is on small vectors, one thread is as fast
        for k in ('OPENBLAS_NUM_THREADS', 'MKL_NUM_THREADS', 'OMP_NUM_THREADS'):
            env.setdefault(k, '1')
        flags = 0
        if os.name == 'nt':
            flags = 0x08000000                        # CREATE_NO_WINDOW (normal priority: the user is waiting on this job)
        log = open(d / 'stderr.log', 'wb')
        extra = {} if os.name == 'nt' else {'start_new_session': True}   # POSIX: the tree is one session
        p = subprocess.Popen([sys.executable, '-X', 'utf8', '-m', 'shield.app.worker', str(d)], cwd=str(config.REPO),
                             env=env, stdout=subprocess.DEVNULL, stderr=log, stdin=subprocess.DEVNULL,
                             creationflags=flags, **extra)
        light = self.db.one('SELECT kind FROM jobs WHERE id=?', (jid,))['kind'] in LIGHT_KINDS
        tree = _tree_cap('light' if light else 'heavy')
        if os.name == 'nt':
            jo = _JobObject(min(config.JOB_MEMORY_MB, tree), tree, config.JOB_CPU_PERCENT)
        else:
            jo = _PosixTree(tree)
        jo.assign(p)
        try:
            wall = float(json.loads((d / 'spec.json').read_text(encoding='utf-8')).get('wall_seconds') or config.JOB_WALL_SECONDS)
        except (OSError, ValueError):
            wall = config.JOB_WALL_SECONDS
        with self.lock:
            self.running[jid] = (p, jo, time.time(), log, wall)
        self.db.run("UPDATE jobs SET status='running', started=?, stage=? WHERE id=?", (now(), 'Đang khởi động', jid))

    def _progress(self, jid):
        f = self.job_dir(jid) / 'progress.jsonl'
        if not f.exists():
            return
        try:
            lines = f.read_text(encoding='utf-8').strip().splitlines()
        except OSError:
            return
        if lines:
            ev = jload(lines[-1], {}) or {}
            self.db.run('UPDATE jobs SET progress=?, stage=? WHERE id=?', (float(ev.get('p', 0)), str(ev.get('stage', ''))[:120], jid))

    def _poll(self, jid):
        p, jo, started, log, wall = self.running[jid]
        self._progress(jid)
        jo.check()
        rc = p.poll()
        if rc is None and time.time() - started > wall + 30:
            jo.kill()
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                pass
            rc = p.poll()
            timed_out = True
        else:
            timed_out = False
        if rc is None:
            return
        with self.lock:
            self.running.pop(jid, None)
        log.close()
        jo.close()
        self._complete(jid, rc, timed_out, memory=getattr(jo, 'exceeded', False))

    def _complete(self, jid, rc, timed_out, memory=False):
        d = self.job_dir(jid)
        job = dict(self.db.one('SELECT * FROM jobs WHERE id=?', (jid,)), dir=str(d))
        res = jload((d / 'result.json').read_text(encoding='utf-8') if (d / 'result.json').exists() else None)
        partial = _partials(d)
        if jid in self.cancelled:
            res = {'ok': False, 'error': {'code': 'cancelled', 'message': 'đã huỷ'}}
        elif res is None:
            code = 'limit_exceeded' if (timed_out or memory) else 'worker_crashed'
            msg = ('tác vụ vượt thời gian cho phép' if timed_out else
                   'tài liệu cần quá %d MB bộ nhớ; hãy chia nhỏ tài liệu' % config.JOB_TREE_MEMORY_MB if memory else
                   'tác vụ dừng bất thường (có thể vượt giới hạn bộ nhớ %d MB)' % config.JOB_TREE_MEMORY_MB)
            res = {'ok': False, 'error': {'code': code, 'message': msg}}
        if partial and isinstance(res, dict) and not res.get('copies'):
            res = dict(res, copies=partial)           # items finished before the cut are still handed over
        h = HANDLERS.get(job['kind'])
        status = 'done' if res.get('ok') else ('cancelled' if jid in self.cancelled else 'failed')
        where = ''
        try:
            out = h.done(job, res) if h else res
        except Exception as exc:
            status, out = 'failed', {'ok': False, 'error': {'code': 'handler_error', 'message': type(exc).__name__}}
            where = telemetry.where(exc)
            try:
                if h and hasattr(h, 'recover'):
                    h.recover(job)
            except Exception:
                pass
        if isinstance(out, dict) and out.get('status'):
            status = out['status']
        if status == 'failed':
            self._report_failure(job, (out if where else res).get('error') or {}, d, where)
        self.db.run('UPDATE jobs SET status=?, finished=?, progress=?, result=?, error=? WHERE id=?',
                    (status, now(), 1.0 if status == 'done' else job['progress'], jdump(out if isinstance(out, dict) else {}),
                     jdump(res.get('error')) if res.get('error') else None, jid))
        shutil.rmtree(d, ignore_errors=True)        # artifacts were moved out by the handler

    def _recover(self):
        for job in self.db.all("SELECT * FROM jobs WHERE status IN ('running','queued')"):
            if job['status'] == 'queued' and self.job_dir(job['id']).exists():
                continue                            # queued work survives a restart
            d = self.job_dir(job['id'])
            if job['kind'] in LIGHT_KINDS and (d / 'spec.json').exists():
                # read-only checks are safe to run again from the start
                for f in ('progress.jsonl', 'result.json', 'stderr.log'):
                    (d / f).unlink(missing_ok=True)
                self.db.run("UPDATE jobs SET status='queued', progress=0, stage='' WHERE id=?", (job['id'],))
                continue
            h = HANDLERS.get(job['kind'])
            try:
                if h and hasattr(h, 'recover'):
                    h.recover(job)
            except Exception:
                pass
            self.db.run("UPDATE jobs SET status='failed', finished=?, error=? WHERE id=?",
                        (now(), jdump({'code': 'interrupted', 'message': 'máy chủ khởi động lại khi tác vụ đang chạy'}), job['id']))
            telemetry.report('interrupted', 'job_' + job['kind'])
            shutil.rmtree(self.job_dir(job['id']), ignore_errors=True)

    @staticmethod
    def _report_failure(job, err, d, where=''):
        """A failed job, to the VFE error inbox: its error code and, when the worker crashed or the handler failed,
        where (code locations from the traceback). Never the message, the document or the file names."""
        try:
            code = err.get('code') if isinstance(err, dict) else None
            if not where:
                log = d / 'stderr.log'
                if log.is_file():
                    with open(log, 'rb') as fh:
                        fh.seek(max(0, log.stat().st_size - 16384))
                        where = telemetry.where_from_traceback(fh.read().decode('utf-8', 'replace'))
            telemetry.report(code or 'job_failed', 'job_' + job['kind'], where)
        except Exception:
            pass
