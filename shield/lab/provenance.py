"""Tie every results file to the code that produced it.

Benchmarks record, when the process starts, ``environment.git_commit``, ``shield_tree_dirty`` and
``shield_py_sha256`` (sha256 over every ``shield/**/*.py``: relative path + NUL + bytes, sorted by path);
runs started after this module was added also record ``shield_py_files`` (a short sha256 per file).
This tool recomputes the tree hash for every commit on the branch since the Shield baseline and for the
working tree, and reports for each ``shield/results/*.json`` which code state it matches, or - when it
recorded per-file hashes - which files differed from a given commit at the time the run started.

Files from processes started before start-time provenance existed (added with commit 35721c9) have no
code hash: their environment was captured when the file was written (EXPERIMENT-LOG R1). They are listed
as such.

    python -m shield.lab.provenance                 # all results files
    python -m shield.lab.provenance --against HEAD  # per-file differences vs. a commit
"""
import argparse
import hashlib
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / 'shield' / 'results'
BASELINE = 'b152881'


def _git(*args, binary=False):
    out = subprocess.run(['git', *args], cwd=ROOT, capture_output=True, check=True)
    return out.stdout if binary else out.stdout.decode('utf-8')


def commit_files(commit):
    """{path: bytes} of shield/**/*.py at a commit (bytes as stored; this repo has core.autocrlf=false)."""
    names = [n for n in _git('ls-tree', '-r', '--name-only', commit, 'shield').splitlines() if n.endswith('.py')]
    proc = subprocess.Popen(['git', 'cat-file', '--batch'], cwd=ROOT, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    out, _ = proc.communicate(''.join('%s:%s\n' % (commit, n) for n in names).encode())
    files, pos = {}, 0
    for n in names:
        nl = out.index(b'\n', pos)
        size = int(out[pos:nl].split()[2])
        files[n] = out[nl + 1:nl + 1 + size]
        pos = nl + 1 + size + 1
    return files


def worktree_files():
    return {str(f.relative_to(ROOT)).replace('\\', '/'): f.read_bytes()
            for f in sorted((ROOT / 'shield').rglob('*.py'))}


def tree_hash(files):
    h = hashlib.sha256()
    for rel in sorted(files):
        h.update(rel.encode() + b'\0' + files[rel])
    return h.hexdigest()


def short_hashes(files):
    return {rel: hashlib.sha256(data).hexdigest()[:16] for rel, data in files.items()}


def states():
    commits = _git('rev-list', '--reverse', '%s..HEAD' % BASELINE).split()
    out = {}
    for c in commits:
        out[tree_hash(commit_files(c))] = c[:7]
    out.setdefault(tree_hash(worktree_files()), 'working tree (now)')
    return commits, out


def report(against=None):
    commits, known = states()
    ref = short_hashes(commit_files(against)) if against else None
    lines = []
    for f in sorted(RESULTS.glob('*.json')):
        try:
            env = json.loads(f.read_text(encoding='utf-8')).get('environment') or {}
        except Exception as exc:                                            # pragma: no cover
            lines.append('%-40s unreadable: %s' % (f.name, exc))
            continue
        sha = env.get('shield_py_sha256')
        if not env:
            lines.append('%-40s no environment block (input/derived file)' % f.name)
            continue
        if not sha:
            lines.append('%-40s written %s on %s%s; process started before start-time provenance existed: '
                         'environment captured at WRITE time, no code hash' %
                         (f.name, env.get('time'), str(env.get('git_commit'))[:7],
                          ' + uncommitted changes' if env.get('shield_tree_dirty') else ''))
            continue
        match = known.get(sha)
        line = '%-40s started %s: %s' % (f.name, env.get('started'),
                                         ('code = commit %s' % match) if match and match[0] != 'w' else
                                         ('code = %s' % match) if match else
                                         'code = uncommitted state on top of %s' % str(env.get('git_commit'))[:7])
        if ref is not None and env.get('shield_py_files'):
            rec = env['shield_py_files']
            diff = sorted(p for p in set(rec) | set(ref) if rec.get(p) != ref.get(p))
            line += '; differs from %s in: %s' % (against, ', '.join(diff) or 'nothing')
        lines.append(line)
    return '\n'.join(lines)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('--against', help='commit to compare recorded per-file hashes with (e.g. HEAD)')
    a = ap.parse_args()
    print(report(a.against))
