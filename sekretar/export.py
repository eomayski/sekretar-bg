"""Изтегляне на документите от заседанието.

Транскриптът — като текст, SRT или Word. Протоколът по официалния образец
ще бъде тук (стъпка 9).
"""

from __future__ import annotations

import io

from sekretar.transcript import Transcript, format_timestamp, format_transcript, to_srt

FORMATS = {
    "txt": "text/plain; charset=utf-8",
    "srt": "application/x-subrip; charset=utf-8",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}


def transcript_docx(transcript: Transcript, title: str) -> bytes:
    """Транскриптът като Word документ: час, говорител и текст на всяко изказване."""
    from docx import Document
    from docx.shared import Pt, RGBColor

    document = Document()
    document.styles["Normal"].font.name = "Times New Roman"
    document.styles["Normal"].font.size = Pt(12)
    document.add_heading(title, level=1)
    for turn in transcript.turns:
        text = turn.text.strip()
        if not text:
            continue
        paragraph = document.add_paragraph()
        time = paragraph.add_run(f"[{format_timestamp(turn.start)}] ")
        time.font.color.rgb = RGBColor(0x6A, 0x6F, 0x76)
        paragraph.add_run(f"{turn.speaker}: ").bold = True
        paragraph.add_run(text)
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()


def transcript_file(transcript: Transcript, fmt: str, title: str) -> bytes:
    if fmt == "txt":
        return (title + "\n\n" + format_transcript(transcript) + "\n").encode("utf-8")
    if fmt == "srt":
        return to_srt(transcript).encode("utf-8")
    if fmt == "docx":
        return transcript_docx(transcript, title)
    raise ValueError(f"Непознат формат: {fmt}")
