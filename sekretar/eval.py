"""Eval харнес: N пускания × модел върху случаи с еталон (стъпка 7 от pipeline-а).

Случаят е JSON файл с входа за черновата и очакванията към нея. Очакванията
се проверяват автоматично:

* пълнота — дял на покритите факти. Фактът е списък от групи синоними:
  покрит е, ако от всяка група поне един синоним се среща в текста на точката
  (без значение от главни/малки букви). С ``говорител`` фактът се търси само
  в изказванията на този човек — така се проверява и приписването;
* решения — броят решения по точката е точно очакваният (0, ако решение
  не е взето или точката я няма в записа), а очакваните гласувания (напр.
  едно с „против“: 1) се срещат сред решенията;
* вярност — няма забранени изрази (освен след отрицание: „не се
  гласуваха“ е вярно) и изказвания с грешен час/говорител;
* език — думи на латиница и смесени азбуки (``sekretar.checks``);
* JSON — колко заявки са били нужни до валиден отговор.

В Unsloth е зареден един модел, затова ``run`` пуска един модел и добавя
резултатите към общ JSONL файл; ``report`` ги събира в таблица.

    python -m sekretar.eval run data/eval/случай.json --model unsloth/gemma-4-26B-A4B-it-GGUF --label gemma --runs 3
    python -m sekretar.eval score data/eval/случай.json чернова.json --label ръчно
    python -m sekretar.eval proofread data/eval/случай.json --model unsloth/gemma-4-26B-A4B-it-GGUF --from-label qwen --label qwen+gemma
    python -m sekretar.eval rescore data/eval/случай.json   # след промяна на фактите
    python -m sekretar.eval report
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from sekretar.checks import check_latin, check_statements
from sekretar.draft import draft_protocol
from sekretar.glossary import load_glossary
from sekretar.llm import LlmClient, LlmError, OpenAICompatClient
from sekretar.proofread import changed_fields, proofread
from sekretar.schema import Протокол, Точка
from sekretar.transcript import Transcript, load_transcript

DEFAULT_RESULTS = Path("data/eval/results.jsonl")


class Факт(BaseModel):
    """Очакван факт в черновата: групи синоними, по желание за даден говорител."""

    име: str
    търси: list[list[str]]
    говорител: str | None = None


class Очакване(BaseModel):
    """Очакванията към една точка от дневния ред.

    ``гласувания`` са частични: ``{"против": 1}`` е изпълнено, ако някое
    решение по точката има точно 1 глас против, независимо от останалото.
    """

    номер: int
    решения: int | None = None
    гласувания: list[dict[str, Any]] = Field(default_factory=list)
    факти: list[Факт] = Field(default_factory=list)
    забранени: list[str] = Field(default_factory=list)


class Случай(BaseModel):
    """Един eval случай: вход за черновата + очаквания.

    Пътищата са относителни спрямо файла на случая.
    """

    име: str
    транскрипт: str
    говорители: str | None = None
    дневен_ред: list[str]
    орган: str
    дата: str
    речник: str | None = None
    присъстващи: list[str] | None = None
    отсъстващи: list[str] | None = None
    очаквания: list[Очакване]


class _Loaded(BaseModel):
    """Случай със заредени файлове."""

    model_config = {"arbitrary_types_allowed": True}

    случай: Случай
    transcript: Transcript
    speaker_names: dict[str, str] | None
    glossary: list[str] | None


def load_case(path: str | Path) -> _Loaded:
    """Зарежда случая и файловете, към които сочи."""
    path = Path(path)
    случай = Случай.model_validate_json(path.read_text(encoding="utf-8"))
    base = path.parent
    names = None
    if случай.говорители:
        names = json.loads((base / случай.говорители).read_text(encoding="utf-8"))
    glossary = load_glossary(base / случай.речник).terms() if случай.речник else None
    return _Loaded(
        случай=случай,
        transcript=load_transcript(base / случай.транскрипт),
        speaker_names=names,
        glossary=glossary,
    )


def _point_text(точка: Точка) -> str:
    parts: list[str | None] = [точка.обсъждане]
    for решение in точка.решения:
        parts += [решение.текст, решение.предложение, решение.отговорник, решение.срок]
    parts += [f"{i.говорител}: {i.резюме}" for i in точка.изказвания]
    return "\n".join(p for p in parts if p).lower()


def fact_covered(факт: Факт, точка: Точка) -> bool:
    """Дали фактът се среща в точката (или в изказванията на говорителя)."""
    if факт.говорител:
        text = "\n".join(
            i.резюме for i in точка.изказвания if i.говорител == факт.говорител
        ).lower()
    else:
        text = _point_text(точка)
    return all(any(s.lower() in text for s in group) for group in факт.търси)


def find_forbidden(phrases: list[str], text: str) -> list[str]:
    """Забранените изрази в ``text``, освен срещанията след „не“ („не се гласуваха“)."""
    found: list[str] = []
    for phrase in phrases:
        for match in re.finditer(re.escape(phrase.lower()), text):
            before = text[max(0, match.start() - 12) : match.start()]
            if not re.search(r"\bне\b", before):
                found.append(phrase)
                break
    return found


def vote_matches(expected: dict[str, Any], точка: Точка) -> bool:
    """Дали някое решение по точката има гласуване с тези стойности."""
    return any(
        р.гласуване is not None
        and all(getattr(р.гласуване, key) == value for key, value in expected.items())
        for р in точка.решения
    )


def score_protocol(протокол: Протокол, loaded: _Loaded) -> dict[str, Any]:
    """Оценява една чернова спрямо очакванията на случая."""
    точки = {т.номер: т for т in протокол.точки}
    facts = facts_ok = attributed = attributed_ok = 0
    counts = counts_ok = count_diff = votes = votes_ok = 0
    forbidden: list[str] = []
    missed: list[str] = []
    for очакване in loaded.случай.очаквания:
        точка = точки.get(очакване.номер)
        if точка is None:
            missed += [f.име for f in очакване.факти]
            facts += len(очакване.факти)
            if очакване.решения is not None:
                counts += 1
                counts_ok += очакване.решения == 0
                count_diff += очакване.решения
            votes += len(очакване.гласувания)
            continue
        for факт in очакване.факти:
            ok = fact_covered(факт, точка)
            if факт.говорител:
                attributed += 1
                attributed_ok += ok
            else:
                facts += 1
                facts_ok += ok
            if not ok:
                missed.append(факт.име)
        if очакване.решения is not None:
            counts += 1
            counts_ok += len(точка.решения) == очакване.решения
            count_diff += abs(len(точка.решения) - очакване.решения)
        for expected in очакване.гласувания:
            votes += 1
            votes_ok += vote_matches(expected, точка)
        text = _point_text(точка)
        forbidden += find_forbidden(очакване.забранени, text)

    statement_warnings = check_statements(протокол, loaded.transcript, loaded.speaker_names)
    latin_warnings = check_latin(протокол, loaded.glossary)
    return {
        "пълнота": round(facts_ok / facts, 3) if facts else None,
        "приписване": round(attributed_ok / attributed, 3) if attributed else None,
        "брой_решения": f"{counts_ok}/{counts}",
        "разлика_решения": count_diff,
        "гласувания": round(votes_ok / votes, 3) if votes else None,
        "забранени": forbidden,
        "грешни_изказвания": len(statement_warnings),
        "латиница": len(latin_warnings),
        "изказвания": sum(len(т.изказвания) for т in протокол.точки),
        "пропуснати": missed,
    }


class _CountingClient(LlmClient):
    """Обвивка, която брои заявките (за опитите до валиден JSON)."""

    def __init__(self, inner: LlmClient) -> None:
        self.inner = inner
        self.calls = 0

    def chat(self, system: str, user: str) -> str:
        self.calls += 1
        return self.inner.chat(system, user)


def run_once(client: LlmClient, loaded: _Loaded) -> tuple[Протокол | None, dict[str, Any]]:
    """Едно пускане: чернова, време, брой заявки и оценка (или грешката)."""
    counting = _CountingClient(client)
    случай = loaded.случай
    stats = getattr(client, "stats", None)
    if isinstance(stats, dict):
        stats.clear()
    began = time.time()
    try:
        протокол = draft_protocol(
            counting,
            loaded.transcript,
            случай.дневен_ред,
            случай.орган,
            случай.дата,
            speaker_names=loaded.speaker_names,
            glossary=loaded.glossary,
            присъстващи=случай.присъстващи,
            отсъстващи=случай.отсъстващи,
        )
    except LlmError as exc:
        return None, {"секунди": round(time.time() - began), "заявки": counting.calls,
                      **(stats or {}), "валиден": False, "грешка": str(exc)[:300]}
    result = {"секунди": round(time.time() - began), "заявки": counting.calls, **(stats or {}), "валиден": True}
    result.update(score_protocol(протокол, loaded))
    return протокол, result


def _append(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as file:
        file.write(json.dumps(row, ensure_ascii=False) + "\n")


def report(rows: list[dict[str, Any]]) -> str:
    """Markdown таблица: средни стойности по (случай, етикет)."""
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        groups[(row["случай"], row["етикет"])].append(row)

    def mean(values: list[float]) -> str:
        if not values:
            return "—"
        m = statistics.mean(values)
        return f"{m:.2f}" if len(values) == 1 else f"{m:.2f} ±{statistics.pstdev(values):.2f}"

    lines = [
        "| случай | етикет | пускания | валидни | пълнота | приписване | точен брой решения "
        "| разлика в броя | гласувания | грешни изказвания | латиница | изказвания | секунди |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for (case, label), items in sorted(groups.items()):
        valid = [r for r in items if r.get("валиден")]

        def col(key: str) -> str:
            return mean([float(r[key]) for r in valid if r.get(key) is not None])

        decisions = sorted({r["брой_решения"] for r in valid if "брой_решения" in r}) or ["—"]
        lines.append(
            f"| {case} | {label} | {len(items)} | {len(valid)} | {col('пълнота')} "
            f"| {col('приписване')} | {', '.join(decisions)} | {col('разлика_решения')} "
            f"| {col('гласувания')} | {col('грешни_изказвания')} "
            f"| {col('латиница')} | {col('изказвания')} | {mean([float(r['секунди']) for r in items])} |"
        )
    return "\n".join(lines)


def _add_model_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("case", metavar="CASE.json")
    parser.add_argument("--model", required=True)
    parser.add_argument("--base-url", default=os.environ.get("SEKRETAR_LLM_BASE_URL", "http://127.0.0.1:8888/v1"))
    parser.add_argument("--temperature", type=float, help="по подразбиране — препоръката на модела")
    parser.add_argument("--no-thinking", action="store_true", help="изключва мисленето на модела")
    parser.add_argument("--timeout", type=float, default=3600.0)
    parser.add_argument("--out-dir", type=Path, default=Path("data/eval/runs"))


def _client(args: argparse.Namespace) -> OpenAICompatClient:
    extra = {"chat_template_kwargs": {"enable_thinking": False}} if args.no_thinking else None
    return OpenAICompatClient(
        base_url=args.base_url,
        model=args.model,
        api_key=os.environ.get("SEKRETAR_LLM_API_KEY"),
        timeout=args.timeout,
        temperature=args.temperature,
        extra_body=extra,
    )


def _read_rows(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def main(argv: list[str] | None = None) -> int:
    """Команден ред: run / proofread / score / rescore / report."""
    parser = argparse.ArgumentParser(prog="python -m sekretar.eval", description=__doc__.split("\n")[0])
    parser.add_argument("--results", type=Path, default=DEFAULT_RESULTS, help="JSONL файл с резултатите")
    sub = parser.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="пуска модел N пъти върху случай")
    _add_model_args(run)
    run.add_argument("--label", help="етикет в таблицата (по подразбиране — моделът)")
    run.add_argument("--runs", type=int, default=1)

    fix = sub.add_parser("proofread", help="езикова корекция на черновите с даден етикет")
    _add_model_args(fix)
    fix.add_argument("--from-label", required=True, help="етикетът на черновите за корекция")
    fix.add_argument("--label", required=True, help="етикет на коригираните чернови")

    score = sub.add_parser("score", help="оценява готова чернова без LLM")
    score.add_argument("case", metavar="CASE.json")
    score.add_argument("draft", metavar="DRAFT.json")
    score.add_argument("--label", required=True)

    rescore = sub.add_parser("rescore", help="преоценява записаните чернови на случая (без LLM)")
    rescore.add_argument("case", metavar="CASE.json")

    sub.add_parser("report", help="таблица от натрупаните резултати")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    if args.command == "report":
        if not args.results.exists():
            print(f"Няма резултати: {args.results}", file=sys.stderr)
            return 1
        print(report(_read_rows(args.results)))
        return 0

    loaded = load_case(args.case)
    if args.command == "rescore":
        rows = _read_rows(args.results)
        count = 0
        for row in rows:
            if row["случай"] == loaded.случай.име and row.get("валиден") and row.get("чернова"):
                try:
                    протокол = Протокол.model_validate_json(Path(row["чернова"]).read_text(encoding="utf-8"))
                except ValueError:
                    # Чернова по стара схема — не може да се сравнява с новите.
                    row["валиден"] = False
                    row["грешка"] = "остаряла схема"
                    continue
                row.update(score_protocol(протокол, loaded))
                count += 1
        args.results.write_text(
            "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8"
        )
        print(f"Преоценени чернови: {count}", file=sys.stderr)
        return 0
    if args.command == "score":
        протокол = Протокол.model_validate_json(Path(args.draft).read_text(encoding="utf-8"))
        row = {"случай": loaded.случай.име, "етикет": args.label, "чернова": str(args.draft),
               "секунди": 0, "заявки": 0, "валиден": True}
        row.update(score_protocol(протокол, loaded))
        _append(args.results, row)
        print(json.dumps(row, ensure_ascii=False, indent=1))
        return 0

    client = _client(args)
    out_dir = args.out_dir / loaded.случай.име
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.command == "proofread":
        sources = [r for r in _read_rows(args.results) if r["случай"] == loaded.случай.име
                   and r["етикет"] == args.from_label and r.get("валиден") and r.get("чернова")]
        for i, source in enumerate(sources, start=1):
            before = Протокол.model_validate_json(Path(source["чернова"]).read_text(encoding="utf-8"))
            began = time.time()
            row = {"случай": loaded.случай.име, "етикет": args.label, "модел": args.model,
                   "от": source["чернова"], "мислене": not args.no_thinking}
            try:
                after, review = proofread(client, before, loaded.glossary)
            except LlmError as exc:
                row.update({"секунди": round(time.time() - began), "валиден": False, "грешка": str(exc)[:300]})
            else:
                draft_path = out_dir / f"{args.label}-{time.strftime('%Y%m%d-%H%M%S')}.json"
                draft_path.write_text(after.model_dump_json(indent=2) + "\n", encoding="utf-8")
                kinds = [r.вид for r in review]
                row.update({"секунди": round(time.time() - began), "валиден": True, "чернова": str(draft_path),
                            "поправени_полета": changed_fields(before, after),
                            "отхвърлени": kinds.count("отхвърлена"), "съмнения": kinds.count("съмнение"),
                            "за_преглед": [r.model_dump(exclude_none=True) for r in review if r.вид != "поправка"]})
                row.update(score_protocol(after, loaded))
            _append(args.results, row)
            print(f"[{i}/{len(sources)}] {args.label}: {json.dumps(row, ensure_ascii=False)}", flush=True)
        return 0

    label = args.label or args.model
    for i in range(1, args.runs + 1):
        протокол, row = run_once(client, loaded)
        stamp = time.strftime("%Y%m%d-%H%M%S")
        row = {"случай": loaded.случай.име, "етикет": label, "модел": args.model,
               "мислене": not args.no_thinking, "температура": args.temperature, **row}
        if протокол is not None:
            draft_path = out_dir / f"{label}-{stamp}.json"
            draft_path.write_text(протокол.model_dump_json(indent=2) + "\n", encoding="utf-8")
            row["чернова"] = str(draft_path)
        _append(args.results, row)
        print(f"[{i}/{args.runs}] {label}: {json.dumps(row, ensure_ascii=False)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
