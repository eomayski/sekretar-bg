"""Сравнение на транскрипт от bgmasr с готов (стенографски) протокол.

Протоколът е почти дословен запис, затова служи като еталон за WER на
откъс от записа. Участъкът от протокола, който съответства на откъса, се
намира автоматично. Числата в протокола са с цифри, а bgmasr ги изписва с
думи, затова грешките около числа се броят отделно.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

# Реплика в протокола: „ПРЕДСЕДАТЕЛЯТ СТЕФАН МАРЧЕВ: - …“ или „КИСЬОВА: - …“.
_SPEAKER_RE = re.compile(r"^[A-ZА-ЯЁЪЬЮЯ0-9 .\-–]+:\s*[-–]?\s*", re.MULTILINE)
_TOKEN_RE = re.compile(r"[0-9a-zа-яѝ]+", re.IGNORECASE)


def normalize(text: str, drop_speakers: bool = False) -> list[str]:
    """Думи с малки букви, без пунктуация; по желание без имената на говорителите."""
    if drop_speakers:
        text = _SPEAKER_RE.sub("", text)
    return [t.lower().replace("ѝ", "и") for t in _TOKEN_RE.findall(text)]


def find_window(hyp: list[str], ref: list[str], margin: int = 50) -> tuple[int, int]:
    """Намира участъка от ``ref``, който най-добре покрива ``hyp``.

    Търси се плъзгащ прозорец с дължината на ``hyp`` и най-много общи думи,
    после се уточнява границата с ``SequenceMatcher``.
    """
    n = len(hyp)
    if n == 0 or not ref:
        return 0, 0
    if n >= len(ref):
        return 0, len(ref)
    want = Counter(hyp)
    have = Counter(ref[:n])
    common = sum((want & have).values())
    best, best_at = common, 0
    for i in range(1, len(ref) - n + 1):
        out, inc = ref[i - 1], ref[i + n - 1]
        if have[out] <= want[out]:
            common -= 1
        have[out] -= 1
        have[inc] += 1
        if have[inc] <= want[inc]:
            common += 1
        if common > best:
            best, best_at = common, i
    lo = max(0, best_at - margin)
    hi = min(len(ref), best_at + n + margin)
    blocks = [b for b in SequenceMatcher(None, ref[lo:hi], hyp, autojunk=False).get_matching_blocks() if b.size >= 3]
    if not blocks:
        return best_at, best_at + n
    return lo + blocks[0].a, lo + blocks[-1].a + blocks[-1].size


@dataclass
class Score:
    """Резултат от сравнението по думи."""

    ref_words: int
    hyp_words: int
    matched: int
    substitutions: int
    deletions: int
    insertions: int
    number_errors: int
    examples: list[tuple[str, str]] = field(default_factory=list)

    @property
    def wer(self) -> float:
        errors = self.substitutions + self.deletions + self.insertions
        return errors / self.ref_words if self.ref_words else 0.0

    @property
    def recall(self) -> float:
        """Дял от думите на протокола, които се срещат и в транскрипта."""
        return self.matched / self.ref_words if self.ref_words else 0.0

    @property
    def precision(self) -> float:
        """Дял от думите на транскрипта, които се срещат и в протокола."""
        return self.matched / self.hyp_words if self.hyp_words else 0.0

    @property
    def wer_without_numbers(self) -> float:
        errors = self.substitutions + self.deletions + self.insertions - self.number_errors
        return max(errors, 0) / self.ref_words if self.ref_words else 0.0


def score(hyp: list[str], ref: list[str], max_examples: int = 40) -> Score:
    """WER чрез подравняване с ``SequenceMatcher``.

    Замяна на парче с различна дължина се брои като min замени плюс
    разликата като изтривания/вмъквания. Парчета, в които еталонът съдържа
    цифри, се броят и в ``number_errors``.
    """
    subs = dels = ins = nums = matched = 0
    examples: list[tuple[str, str]] = []
    for op, a1, a2, b1, b2 in SequenceMatcher(None, ref, hyp, autojunk=False).get_opcodes():
        if op == "equal":
            matched += a2 - a1
            continue
        la, lb = a2 - a1, b2 - b1
        s = min(la, lb)
        errors = max(la, lb)
        subs += s
        dels += max(0, la - lb)
        ins += max(0, lb - la)
        if any(ch.isdigit() for word in ref[a1:a2] for ch in word):
            nums += errors
        elif len(examples) < max_examples:
            examples.append((" ".join(ref[a1:a2]), " ".join(hyp[b1:b2])))
    return Score(len(ref), len(hyp), matched, subs, dels, ins, nums, examples)


def main(argv: list[str] | None = None) -> int:
    """Команден ред: транскрипт (JSON от bgmasr) + протокол (текст) -> WER."""
    parser = argparse.ArgumentParser(
        prog="python -m sekretar.asr_eval",
        description="Сравнява транскрипт от bgmasr със стенографски протокол.",
    )
    parser.add_argument("transcript", metavar="TRANSCRIPT.json")
    parser.add_argument("protocol", metavar="PROTOCOL.txt", help="текстът на протокола")
    parser.add_argument("--examples", type=int, default=40, help="колко разлики да се покажат")
    args = parser.parse_args(argv)

    data = json.loads(Path(args.transcript).read_text(encoding="utf-8"))
    hyp = normalize(data.get("text", ""))
    ref_all = normalize(Path(args.protocol).read_text(encoding="utf-8"), drop_speakers=True)
    lo, hi = find_window(hyp, ref_all)
    ref = ref_all[lo:hi]
    result = score(hyp, ref, args.examples)

    print(f"Думи: транскрипт {len(hyp)}, протокол (участък {lo}–{hi}) {len(ref)}")
    print(f"WER: {result.wer:.1%}  (замени {result.substitutions}, "
          f"изтривания {result.deletions}, вмъквания {result.insertions})")
    print(f"WER без разликите около числа: {result.wer_without_numbers:.1%} "
          f"({result.number_errors} грешки около числа)")
    print(f"Покритие на протокола: {result.recall:.1%}, "
          f"точност на транскрипта: {result.precision:.1%}")
    print(f"Начало на участъка: {' '.join(ref[:15])} …")
    print(f"Край на участъка: … {' '.join(ref[-15:])}")
    if result.examples:
        print("\nРазлики (протокол → транскрипт):")
        for want, got in result.examples:
            print(f"  [{want}] → [{got}]")
    return 0


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
