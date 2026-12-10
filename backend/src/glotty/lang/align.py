"""Word-level alignment of a learner text with its correction, split by learner sentence."""

from dataclasses import dataclass, field
from typing import Literal

from glotty.lang.morph import Token, fold, is_word

OpKind = Literal["equal", "change"]


@dataclass
class Op:
    """A run of aligned words: unchanged, or changed by the corrector."""

    kind: OpKind
    learner: list[Token] = field(default_factory=list)
    corrected: list[Token] = field(default_factory=list)


def _align_path(a: list[str], b: list[str]) -> list[tuple[OpKind, int | None, int | None]]:
    """Alignment path (LCS on folded words) as (kind, learner index, corrected index) steps."""
    n, m = len(a), len(b)
    lcs = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        row, below = lcs[i], lcs[i + 1]
        for j in range(m - 1, -1, -1):
            row[j] = below[j + 1] + 1 if a[i] == b[j] else max(below[j], row[j + 1])
    path: list[tuple[OpKind, int | None, int | None]] = []
    i = j = 0
    while i < n or j < m:
        if i < n and j < m and a[i] == b[j]:
            path.append(("equal", i, j))
            i, j = i + 1, j + 1
        elif j < m and (i == n or lcs[i][j + 1] >= lcs[i + 1][j]):
            path.append(("change", None, j))
            j += 1
        else:
            path.append(("change", i, None))
            i += 1
    return path


def align_by_sentence(learner: list[Token], corrected: list[Token]) -> list[list[Op]]:
    """
    Aligns a learner text with its correction, word by word (punctuation is
    ignored), and splits the alignment by learner sentence, so a correction that
    moves words between sentences still lands on the right one. Inserted words
    go to the sentence of the learner word before them. Returns one list of
    operations per learner sentence number.
    """
    a = [t for t in learner if is_word(t)]
    b = [t for t in corrected if is_word(t)]
    sentences = max([-1, *(t.sent for t in learner)]) + 1
    ops: list[list[Op]] = [[] for _ in range(sentences)]
    current = 0
    for kind, i, j in _align_path([fold(t.text) for t in a], [fold(t.text) for t in b]):
        if i is not None:
            current = a[i].sent
        if current >= len(ops):
            continue
        ops_ = ops[current]
        if not ops_ or ops_[-1].kind != kind:
            ops_.append(Op(kind))
        last = ops_[-1]
        if i is not None:
            last.learner.append(a[i])
        if j is not None:
            last.corrected.append(b[j])
    return ops
