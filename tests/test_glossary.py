"""Тестове за речника и поправката на транскрипт — без мрежа."""

from pathlib import Path

from sekretar.glossary import (
    Corrector,
    apply_glossary,
    load_glossary,
    parse_glossary,
    suggest_corrections,
)

TEXT = """# Членове на съвета
Жана Кисьова | Кисел, Кисева
Ива Згурова
САК | САЩ

Закон за адвокатурата
"""


def test_parse_glossary() -> None:
    речник = parse_glossary(TEXT)
    assert речник.terms() == ["Жана Кисьова", "Ива Згурова", "САК", "Закон за адвокатурата"]
    assert речник.термини[0].грешни == ["Кисел", "Кисева"]
    assert речник.термини[1].грешни == []


def test_load_glossary(tmp_path: Path) -> None:
    path = tmp_path / "glossary.txt"
    path.write_text(TEXT, encoding="utf-8")
    assert len(load_glossary(path).термини) == 4


def test_corrector_грешни_изписвания_с_пунктуация() -> None:
    corrector = Corrector(parse_glossary(TEXT))
    assert corrector.correct_token("Кисел,") == "Кисьова,"
    assert corrector.correct_token("„САЩ“.") == "„САК“."
    # Точно съвпадение на буквите: обикновената дума „кисел“ не се пипа.
    assert corrector.correct_token("кисел") is None


def test_една_различна_буква_само_се_предлага() -> None:
    corrector = Corrector(parse_glossary(TEXT))
    assert corrector.correct_token("Сгурова") is None
    assert corrector.suggest_core("Сгурова") == "Згурова"
    # Вече правилна дума, малка буква или различна дължина — без предложение.
    assert corrector.suggest_core("Згурова") is None
    assert corrector.suggest_core("сгурова") is None
    assert corrector.suggest_core("Згуровата") is None


def test_две_възможни_думи_без_предложение() -> None:
    # „Иваново“ е на една буква и от „Иванова“, и от „Иванови“ — не се гадае.
    corrector = Corrector(parse_glossary("Иванова\nИванови\n"))
    assert corrector.suggest_core("Иваново") is None


def test_suggest_corrections() -> None:
    result = {
        "words": [
            {"w": "Сгурова,", "start": 0.0, "end": 0.5},
            {"w": "Кисел", "start": 1.0, "end": 1.3},
        ]
    }
    assert suggest_corrections(result, parse_glossary(TEXT)) == {("Сгурова", "Згурова"): 1}


def test_apply_glossary_поправя_думи_изказвания_и_текст() -> None:
    result = {
        "text": "Колега Кисел, заповядайте. Членове на САЩ.",
        "words": [
            {"w": "Колега", "start": 0.0, "end": 0.4},
            {"w": "Кисел,", "start": 0.5, "end": 0.9},
            {"w": "САЩ.", "start": 2.0, "end": 2.3, "orig": "САШ."},
        ],
        "turns": [{"speaker": 0, "start": 0.0, "end": 2.3, "text": "Колега Кисел, заповядайте. Членове на САЩ."}],
    }
    changes = apply_glossary(result, parse_glossary(TEXT))
    assert result["text"] == "Колега Кисьова, заповядайте. Членове на САК."
    assert result["turns"][0]["text"] == result["text"]
    assert result["words"][1] == {"w": "Кисьова,", "start": 0.5, "end": 0.9, "orig": "Кисел,"}
    # Ако KenLM вече е сменил думата, се пази първоначалното изписване на модела.
    assert result["words"][2]["orig"] == "САШ."
    assert changes[("Кисел,", "Кисьова,")] == 1
