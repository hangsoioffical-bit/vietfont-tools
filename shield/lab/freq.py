"""L2-freq: cryptanalytic attack without rendering.

The attacker parses the served font only to merge glyph codes that draw the same outline (homophones) and to
group zero-advance pieces into units; no template, no base font, no OCR. The unit-class sequence is then a
substitution cipher of the Vietnamese text. It is solved by simulated annealing over injective class -> char
assignments, scored with a character trigram model (add-k smoothed) trained on other Vietnamese text.

Training text must not contain the attacked text (enforced by the benchmark: Tắt đèn chapters after the
attacked page, Truyện Kiều, self-written texts).
"""
from __future__ import annotations

import math
from collections import Counter

import numpy as np


class TrigramModel:
    def __init__(self, texts, k=0.1):
        chars = Counter(ch for t in texts for ch in t)
        self.alpha = [c for c, _ in chars.most_common()]
        if ' ' not in self.alpha:
            self.alpha.append(' ')
        self.idx = {c: i for i, c in enumerate(self.alpha)}
        n = len(self.alpha)
        tri = np.full((n, n, n), k, np.float64)
        for t in texts:
            ids = [self.idx[c] for c in ' ' + t + ' ']
            for a, b, c in zip(ids, ids[1:], ids[2:]):
                tri[a, b, c] += 1
        self.L3 = np.log(tri / tri.sum(axis=2, keepdims=True)).astype(np.float32)
        uni = np.array([chars.get(c, 0) for c in self.alpha], np.float64) + 1
        self.unigram_order = np.argsort(-uni)
        self.space = self.idx[' ']


def solve(seqs, n_classes, model: TrigramModel, *, rng, iters=60000, restarts=3, t0=2.0):
    """seqs: lists of class ids, -1 = space, -2 = unknown char. Returns class -> char mapping."""
    if n_classes == 0:
        return {}
    SP = n_classes                                   # space gets its own fixed class id
    flat = [SP]
    for s in seqs:
        flat += [SP if c < 0 else c for c in s] + [SP]
    flat = np.array(flat, np.int64)
    tri = Counter(zip(flat[:-2].tolist(), flat[1:-1].tolist(), flat[2:].tolist()))
    T = np.array(list(tri.keys()), np.int64)
    W = np.array(list(tri.values()), np.float32)
    n = len(model.alpha)
    freq = np.bincount(flat[flat != SP], minlength=n_classes)
    order = np.argsort(-freq)
    non_space = np.array([i for i in model.unigram_order if i != model.space], np.int64)

    def score(mm):
        return float((W * model.L3[mm[T[:, 0]], mm[T[:, 1]], mm[T[:, 2]]]).sum())
    best_map, best_score = None, -math.inf
    for r in range(restarts):
        # frequency-rank start (wrapping when there are more classes than characters: homophonic case)
        m = np.empty(n_classes + 1, np.int64)
        m[SP] = model.space
        pool = list(non_space)
        if r > 0:
            for i in range(len(pool) - 1):
                if rng.random() < 0.3:
                    pool[i], pool[i + 1] = pool[i + 1], pool[i]
        for rank, cls in enumerate(order):
            m[cls] = pool[rank % len(pool)]
        injective = n_classes <= len(pool)
        free = list(pool[n_classes:]) if injective else []
        cur = score(m)
        for it in range(iters):
            temp = t0 * (1 - it / iters) + 1e-3
            a = int(rng.below(n_classes))
            if injective and free and rng.random() < 0.3:      # give a class an unused character
                j = int(rng.below(len(free)))
                old = m[a]
                m[a] = free[j]
                new = score(m)
                if new >= cur or rng.random() < math.exp((new - cur) / temp):
                    free[j] = old
                    cur = new
                else:
                    m[a] = old
            elif not injective and rng.random() < 0.5:   # reassign (more classes than chars: homophonic)
                old = m[a]
                m[a] = non_space[int(rng.below(len(non_space)))]
                new = score(m)
                if new >= cur or rng.random() < math.exp((new - cur) / temp):
                    cur = new
                else:
                    m[a] = old
            else:                            # swap two classes
                b = int(rng.below(n_classes))
                if a == b or m[a] == m[b]:
                    continue
                m[a], m[b] = m[b], m[a]
                new = score(m)
                if new >= cur or rng.random() < math.exp((new - cur) / temp):
                    cur = new
                else:
                    m[a], m[b] = m[b], m[a]
        if cur > best_score:
            best_score, best_map = cur, m.copy()
    return {c: model.alpha[best_map[c]] for c in range(n_classes)}


def decode(seqs, mapping):
    out = []
    for s in seqs:
        out.append(''.join(' ' if c == -1 else ('?' if c == -2 else mapping.get(c, '?')) for c in s))
    return out
