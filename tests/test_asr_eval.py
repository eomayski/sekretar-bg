"""Тестове за сравнението на транскрипт с протокол — без мрежа."""

from sekretar.asr_eval import find_window, normalize, score


def test_normalize_маха_пунктуация_и_говорители() -> None:
    text = "ПРЕДСЕДАТЕЛЯТ СТЕФАН МАРЧЕВ: - Колеги, здравейте!\nКИСЬОВА: - Благодаря."
    assert normalize(text, drop_speakers=True) == ["колеги", "здравейте", "благодаря"]
    assert normalize("Ѝ каза: „Да“.") == ["и", "каза", "да"]


def test_find_window_намира_участъка() -> None:
    ref = "едно две три четири пет шест седем осем девет десет".split()
    hyp = "четири пет шест седем".split()
    assert find_window(hyp, ref, margin=2) == (3, 7)


def test_score_брои_грешките() -> None:
    ref = "колеги на 19 юли гласуваме".split()
    hyp = "колеги на деветнайсети юли гласуване".split()
    result = score(hyp, ref)
    assert result.substitutions == 2
    assert result.deletions == 0 and result.insertions == 0
    assert result.number_errors == 1
    assert result.wer == 2 / 5
    assert result.wer_without_numbers == 1 / 5
    assert result.examples == [("гласуваме", "гласуване")]


def test_score_покритие_и_точност() -> None:
    ref = "колеги започваме заседанието".split()
    hyp = "ъъ колеги започваме заседанието".split()
    result = score(hyp, ref)
    assert result.matched == 3
    assert result.recall == 1.0
    assert result.precision == 3 / 4
