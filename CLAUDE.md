# Context for Claude Code: Meeting-Minutes Application (Bulgarian)

## What we are building

Task: from an audio/video recording of a meeting of a collective body (council, board,
commission — ~15 members), produce a **draft protocol (minutes)** in Bulgarian that a
secretary then edits and approves. Human approval is mandatory — the protocol is a
legally binding document, so the system drafts, the human decides.

**Note:** this file is in English for developer convenience, but ALL user-facing
artifacts (LLM prompts, JSON schema field names in output, DOCX templates, UI labels)
must be in Bulgarian.

## Pipeline (architecture is fixed)

1. **Ingestion** — upload audio/video; ffmpeg → 16 kHz mono WAV.
2. **ASR** — model **bgmasr** (`monydochev/bgmasr` on Hugging Face, MIT license):
   - `pip install huggingface_hub && hf download monydochev/bgmasr --local-dir bgmasr`
   - `pip install "./bgmasr[speakers,lm]"` + `pip install --no-deps pyctcdecode==0.5.0`
   - Usage: `BgASR.from_pretrained("./bgmasr", lm=True)` and
     `asr.transcribe(path, speakers=True)` → dict with `text`, `words` (word + start/end/conf),
     `turns` ({speaker, start, end, text}); words corrected by KenLM carry an `orig` key.
   - On first run it auto-downloads `google/embeddinggemma-2` (~1.5 GB).
   - Known limitations to design around: max 4 speakers per 16-second window (overlap only —
     diarization clusters over the whole recording, so 15 rotating members are fine);
     speakers with <5 s total speech get merged into the nearest voice; numbers come out
     **spelled as words** ("две хиляди и двайсета"); noisy/phone recordings degrade badly
     (WER up to ~18%); rare names/terms may be misspelled without context.
3. **Speaker identification** — voiceprint library:
   - For each of the ~15 members: one-time enrollment recording of 10–20 s of speech.
   - ECAPA voiceprint (`speechbrain/spkrec-ecapa-voxceleb` — already part of the bgmasr
     pipeline) → match cluster prints against the library (distance matrix + confidence threshold).
   - Uncertain cluster → flag for manual review, never auto-assign.
   - Implemented in `sekretar/voiceprints.py`. Identification is **per statement, not per
     cluster**: in the test meeting diarization merged two people who were both on Zoom
     into one cluster (same channel → similar voices). A name is accepted only with
     cosine ≥ 0.45 and margin ≥ 0.10 over the second candidate (on the test meeting:
     65/69 statements accepted, 3 of them wrong); statements under 1.5 s are not
     identified. Uncertain statements keep the cluster label (`SPEAKER_08`) and show as
     an unknown voice in the draft. The library is `data/voiceprints/<org>.json`
     (personal data, not in git). First prints were cut from the test meeting itself —
     replace them with separate enrollment recordings, and enroll members over Zoom too.
   - Samples are added on the organizations page (2026-12-27, `sekretar/voice_samples.py`): browser
     microphone, uploaded file, or pieces of a processed meeting. Only the print is stored. The model
     runs in a child process (~750 MB that the LLM needs) and loads from the local HF snapshot — the
     online check took 80 s. Pieces are runs of continuous words, never whole turns: a turn can span
     a break with music (one was 5888 s with 1730 words). Before saving, the windows are compared with each other
     (< 0.48 → more than one person), with the person's earlier samples (< 0.45) and with everyone
     else (≥ 0.57); doubtful samples need explicit confirmation. Thresholds measured on 21 voices of
     two meetings: same person in one recording ≥ 0.53; mixed samples < 0.48 in 99 % of cases.
   - Speakers of a finished meeting again (`sekretar/redo_speakers.py`, 2027-01-01; button „Говорители“): each turn is compared with the
     voice library in a child process, only its spoken parts, at most ~64 s per turn. The job changes nothing: it offers names
     (same thresholds), the secretary ticks them, and code renames the transcript turns and, in a new редакция, the statements made of them;
     text stays. A statement that is only partly renamed gets a warning. Measured on ВАдвС 26.11.2026 (122 turns, 153 s) with a print for Кисьова taken from САС:
     5 offers — 2 right by her print, 2 fit the conversation, 1 is a turn of three people (marked as such). **Without her print
     her two turns were offered to somebody else with 0.51 and 0.52**, so matches under 0.60 are labelled weak and members without a print are listed.
     ВАдвС 03.08.2026 (437 turns, 530 s): 12 offers, 8 of them for people without a print (one at 0.65, above the weak limit) — such offers say so.
   - `sekretar/speaker_hints.py` guesses who an unknown voice is from the talk itself („Заповядайте,
     колега Петров“ → next speaker; „Благодаря на колегата Петров“ → previous one). On three
     meetings: 6 of 6 right with two or more places, 7 of 9 with one. Only a hint with quotes — a person confirms.
4. **Normalization** — rules + domain glossary:
   - Spelled-out numbers → digits ("две хиляди и двайсета" → 2020/2022).
   - Member names, agenda items, corporate terminology → glossary injected both into the
     ASR context and the LLM prompt (glossary maintained per-organization).
5. **LLM structuring into the protocol**:
   - Input: agenda (user-provided) + transcript (turns per speaker with real names)
     + glossary + (optionally) previous protocols for context.
   - Output: **strict JSON schema**, not free text, e.g.:
     ```json
     {
       "орган": "...", "дата": "...", "присъстващи": ["..."], "отсъстващи": ["..."],
       "точки": [
         {"номер": 1, "заглавие": "...", "обсъждане": "...",
          "изказвания": [{"час": "12:05", "говорител": "...", "резюме": "..."}],
          "решения": [{"текст": "...", "предложение": "...",
                       "гласуване": {"за": 11, "против": 1, "въздържали": 0, "единодушно": false},
                       "отговорник": "...", "срок": "..."}]}
       ]
     }
     ```
   - `изказвания` make every statement traceable to a transcript line (time + speaker);
     `sekretar/checks.py` flags mismatches and Latin-script words for the secretary.
   - The agenda is a hint, not a frame (2026-12-27): it may be incomplete or empty. The model adds a point
     only when the chair clearly moves to another matter; code numbers the added ones after the given ones and
     marks them (`Точка.добавена`, hidden from the model) until the secretary confirms. Given points that were
     not discussed stay. In the editor a statement can start a new point and a point can be merged with the
     previous one. Measured with Qwen on 19.07.2023 without its agenda (2026-12-29, two runs with slightly
     different prompts): 6 of 6 points; then 5 of 6 plus one invented (a single case split off its point).
     Decisions 9 of 9 both times. In the first run two decisions were filed under a point that, by the model's
     own „начала“, was not open yet: code now moves such a decision and warns. An incomplete agenda is not measured.
     The „extra“ point is not invented: the chair does say „продължаваме със следващата точка“ there (1:53:04);
     in the official agenda it is a sub-item. For an added point the model quotes the words that announce it
     (`Точка.основание`); code keeps the quote only if it is in the transcript and warns when there is none.
   - Points of a finished verbatim protocol can be found again (`sekretar/points.py`, 2026-12-31; button „Точки“, where the
     agenda can also be entered after the meeting was created). The model only says where each point starts; code moves the
     statements, decisions and the secretary's corrections under the new points, unchanged, in a new редакция.
     Reason: without an agenda two drafts of ВАдвС 26.11.2026 had the same text (98 %) but different points: „Правни въпроси“
     has many sub-items, each announced as „следващият въпрос“, and one draft left 4 of 5 decisions under wrong points. The prompt
     now tells a point from a sub-item and knows „продължаваме с останалата част от точка втора“. An added point between two parts
     of another point becomes its sub-item, with a warning (`verbatim._fold_subpoints`); points of the given agenda never do.
     Measured with Qwen, one run each (temperature 0): both drafts 5 of 5 decisions under the right point, and with the agenda
     the same points as in the official protocol; САС 19.07.2023 without its agenda 6 of 6 points, 9 of 9 decisions, nothing
     extra. Takes 8–10 min for ~100 000 characters.
   - Second opinion (`sekretar/second_opinion.py`, 2026-12-29): for a verbatim protocol the „проверка с втори
     модел“ setting does not proofread the language; Gemma finds the points and decisions again from the raw
     transcript, without seeing the draft, and code lists only the differences (points, decisions, vote
     counts) in `review` of the same version — no new version, the text is not touched. The secretary marks
     each as checked. The „Второ мнение“ button asks for it on a finished protocol of either kind. Asking a model whether it is sure was not used: it is confident when wrong.
     On САС 19.07.2023: with the agenda Gemma found 6 of 6 points and 9 of 9 decisions, and the stored
     summary agreed once its times were read as whole turns (a summary cites the start of the turn, the point may
     begin minutes later in it), except one point announced at 2:33 and discussed from 2:37. Without the agenda, three Qwen drafts: 4 of 5 differences
     were real or debatable, 1 was Gemma's own miss; one point missed by both models stayed unflagged.
     ВАдвС, 37 min: no differences, rightly. Costs ~10–15 min per 53 min of speech. Gemma often copies the
     JSON schema before the answer; `_strip_json_fence` skips it.
   - Attendance (`присъстващи`/`отсъстващи`) is an input from the quorum check, not
     extracted by the LLM: recordings often start after the roll call.
     When it is empty, `sekretar/attendance.py` (code, 2026-12-29) suggests it from who speaks and whom the chair lists
     („присъстват колегите …“, „отсъства …“), with quotes; the secretary confirms. Silence is never taken as absence.
     On ВАдвС: 12 of 12 present and 1 of 3 absent as in the official protocol, none wrong. Named votes of the unanimous
     decisions can then be filled from the present members with one button; the rest one by one („Останалите … са за“).
   - Long meetings: map-reduce by **time**, not by agenda item (a 2 h 10 min meeting
     had a one-point agenda). Above `SEKRETAR_DRAFT_MAX_CHARS` (48 000) transcript
     characters the draft is made in parts of ~36 000 characters, cut at the longest
     pause; each part is told which point was open at the end of the previous one.
     Parts are merged in code (statements and decisions in order, summaries joined) —
     no extra LLM pass that could invent things. Reason: with thinking a draft needs
     ~0.55 output tokens per transcript character, so 94 000 characters (~36k in +
     ~52k out) do not fit the 65 536 context.
   - Models — **decided by the eval harness (2026-12-19), not by opinion**:
     **Qwen4-35B-A3B drafts, Gemma 4 26B-A4B proofreads** (`sekretar/proofread.py`).
     On the one case with a reference protocol (САС 19.07.2023, point 2, 3 runs each):
     Qwen completeness 0.91 / attribution 0.90 but mixed Cyrillic/Latin words and
     present-tense verbs; Gemma alone 0.46 / 0.31 and once filled `решение` when there
     was none; Qwen + Gemma proofreading kept 0.91 / 0.90 and removed the Latin words.
     Second case (points 5–7, nine decisions with votes): Qwen 0.85 / 0.78 and the
     right number of decisions per point in all runs; Gemma 0.59 / 0.67 and filed two
     decisions under the wrong point (misled by "точка три… точка пета"). Neither model
     caught a garbled vote against — `checks.check_votes` flags votes that do not add
     up to the attendance. Re-check the choice when more meetings are available.
   - **Thinking stays on for drafts** (2026-12-20). Draft time is driven by thinking,
     not by input length: points 5–7 (18k input tokens) took 1233 s with ~31k output
     tokens (~24k of them thinking) vs 222–408 s and ~7k tokens without. Without
     thinking quality was unstable: point 2 attribution 0.69 vs 0.90, one run with 0
     of 1 decisions, one run with whole statements written in English (40 Latin words).
     The app asks for it in every draft request (`WITH_THINKING`, 2026-12-30): with the Strata engine
     the choice in Unsloth does not reach API requests and drafts silently ran without thinking.
     After loading, `server.thinking_for` fits the request to the model's `capabilities` from `/v1/models`:
     nothing if it cannot think, effort „high“ only if the model lists it, the general form if the server does not say.
     Verbatim editing still turns it off; Gemma's requests are unchanged.
     LLM timeout is therefore 3600 s (`SEKRETAR_LLM_TIMEOUT`). NemoChonk-Nano-95B-A7B
     (IQ2_XXS) wrote the best Bulgarian but was 5× slower (3447 s) with completeness
     0.79 / attribution 0.69 on point 2 — rejected.
   - Proofreading is language-only and guarded: only text fields are sent (no times,
     speakers, votes); a fix is rejected when it changes numbers, drops glossary names or
     replaces a word with a different word (not just another form of it). Rejected fixes,
     the proofreader's own doubts and every accepted change go to a review list.
   - "Re-listen" list (`checks.check_audio`): statements whose source audio had
     low-confidence words or names swapped by KenLM, with the exact time of each word.
   - Numbers (`checks.check_numbers`, `sekretar/spoken.py`): every number in the draft must
     match some reading of what was said nearby (case numbers are dictated in pieces:
     „двайсет и пет сто осемдесет и четири“ = 25184). A case number that is only ever heard
     ambiguously (714 / 7114) is flagged to be checked against the case file. On the two real
     drafts: 4 warnings for ~300 numbers; a changed digit is caught in 95–98 % of numbers
     with 3+ digits, 72 % with two, 18 % with one (small numbers are spoken all the time).
     The warning gives the words around the number and its approximate time, found by aligning the statement
     with the recognized words (2026-12-29; within 10 s for 106 of 109 numbers on ВАдвС).
   - Second listener (`sekretar/second_listener.py`, 2026-12-30; off by default, settings page): **bgmasr-tiny**
     (TinyASR fine-tuned for Bulgarian by the author of bgmasr; `bgmasr-tiny/`, 45 MB, not in git) hears the recording again
     before the first draft, on the CPU in a child process, ~2.5–3 min per hour. The library has no Windows release: it is
     built once in Docker (`tools/tinyasr/Dockerfile`, pinned commit) and called through ctypes.
     Its words are in `Transcript.second` (own column; never in the player or an export) and only feed two checks:
     unsure words it heard the same are not listed, and a number of 3+ digits it heard slightly differently (same length,
     one digit or a swap) is shown with both readings. It writes numbers as digits, often in pieces („10 87“, „2 1 2 5“):
     `checks._written_numbers` joins them. A failure is a warning, the draft continues.
     Compared as a replacement on 4 × 15 min of ВАдвС against the official protocol (words covered / numbers of 25):
     bgmasr with KenLM 77 % / 18, bgmasr-tiny 77 % / 16, Stenograf 75 % / 15, the original TinyASR 73 % / 16. bgmasr stays: it
     separates the speakers and gives a confidence per word. bgmasr-tiny hears 1087 right in both places where KenLM made
     10087 possible. Stenograf was tried first as the listener: its confirmations are more reliable (35 % of confirmed unsure
     words are missing from the protocol vs 46 %), but it drops parts of long numbers and needs 1.7 GB.
     No new number warnings on the two stored drafts; 84 of 216 unsure words in the excerpts are confirmed.
   - Versions of the speech models (`sekretar/asr_models.py`, 2027-01-02, settings page): Hugging Face is asked only on a button. bgmasr-tiny is a data file:
     downloaded, checked by SHA-256 and a trial load with our pinned TinyASR library, then chosen (`second_model`); old files stay for going back
     until „Изтрий другите изтеглени“. every published version not on disk can be picked from a list,
     newest 8-bit first (same speed here as 4-bit). The main bgmasr contains code that would run on this computer, so the app only says that it changed; updating is by hand (README).
     v3 on the same 4 × 15 min of ВАдвС: words covered 77.8 % (4-bit) / 78.1 % (8-bit) against 77.1 % for v1, numbers 16 of 25 for all three.
   - KenLM invents number words from fragments („десет хи осемдесет и седем“ became
     10087 instead of 1087). `spoken.mark_unsure` prepares the draft input: if the same
     words are said elsewhere without the invented one, it is dropped; otherwise the number
     gets „[неясно]“ (the fragment is sometimes a real, swallowed „хиляди“ — 32060). The
     stored transcript is not changed. Asking the model to do the comparison did not work.
   - Names and years as heard (`sekretar/heard.py`, 2026-12-31): KenLM also cuts names („Тетилови“ → „Тети“, „АПИС“ → „АПИ“).
     In the draft input a cut name found in the glossary is restored, another one gets „[или: …]“, and letters read out loud
     get „[по букви: CCBE]“; the notes are stripped from the result and the stored transcript is not changed. Qwen sometimes
     writes another year than the one it was given („ноември 2026“ → 2025): `keep_years` puts the heard year back in verbatim
     text when the piece has one year for that month, `checks.check_dates` flags the rest. On the stored meetings: no false
     date warnings, three of three wrong years in statements corrected. `keep_days` (2027-01-01) does the same for the day, only when the piece has one
     day for that month and the written one is not heard in it at all: BgGPT-G4 wrote „седемнайсти ноември“ as 15 twice. On the 9 stored
     verbatim versions: both corrected, no other date changed.
   - Anti-hallucination rules in the prompt: only record what was said/adopted; if
     something is unclear, mark it "не е ясно от записа" instead of inventing; every
     decision must be traceable to an actual utterance in the transcript.
   - **Two kinds of protocol, chosen per organization** (2026-12-23,
     `Organization.protocol_kind`): `резюме` (everything above) and `стенографски`
     (`sekretar/verbatim.py`) — direct speech, lightly edited. The official protocols of both
     САС and ВАдвС are verbatim, so both use `стенографски`; new organizations start as `резюме`.
     Same schema: `Протокол.вид` tells them apart and `резюме` of a statement then holds the full
     text. Two steps: (1) edit in ~1200-character pieces, **without thinking**, ids only — time and
     speaker never go through the model; a piece that comes back too short/long is retried, then left
     raw with a warning; (2) agenda-point starts and decisions, with thinking, strict JSON; if it
     fails, the text is kept. Language proofreading is skipped (its rules demand third person, past
     tense). `checks.check_wording` lists words that were not recognized in the audio and omitted
     passages; statements the secretary changed are not checked.
     Measured on ВАдвС 03.08.2026 (7 h 41 min, ~2 h of it music in the breaks): one speaker — 89 %
     of the protocol's words covered, 93 % of ours are in it; a debate — 82 % / 69 % (the
     stenographer cut more). Editing takes ~2.5 min per 10 min of speech.
     Compared with the official protocol (2026-12-27, whole draft, the recorded part only): 85 % of the
     protocol's words are in the draft, the speaker is right for 95 % of the matched words, 5 of 5
     recorded decisions found (the recording ends before the last nine). Weakest: numbers misheard by
     the ASR (articles of laws), people whose voice was merged into another cluster, 280 warnings.
   - `sekretar/style.py` (code, not the model) writes references as the official protocols do: „чл. 36,
     ал. 4“, „§ 3“, „тази“ for „тая“, small counts with the word that was heard („две или три дни“).
     Applied to new verbatim drafts; for older ones the editor has „Оформи съкращенията“ (not saved
     until the secretary saves).
   - Decisions have `номер`, `час` and `гласуване.поименно`. The model never sees number and named votes
     (`SkipJsonSchema`). `час` is roughly when the decision was put to the vote (link „гласуване, около …“):
     the model names the excerpt (verbatim, ≤1200 characters) or the transcript line (summary), code
     turns it into a time and drops times that are not in the transcript. Finding the vote by phrases
     in code („който е за“, „против няма“) was tried and rejected by the user (2026-12-27); older
     drafts have no such time. In a verbatim protocol the editor shows a decision right after the statement
     where it was voted on; without a time it stays at the end of the point. Measured with Qwen
     (2026-12-29): the right moment for 9 of 9 decisions of САС 19.07.2023 and 5 of 5 of ВАдвС, the link
     starts up to a minute before the vote. The secretary numbers all decisions from the first
     number and marks votes; nothing is pre-marked. Attendance may change during the meeting, so a
     vote can be copied from the previous decision and corrected.
     Warnings are ordered by importance or by time in the recording (`frontend/src/warnings.ts`, 2026-12-29).
     The group is recognized from the warning's text, so it works for stored versions too — a new wording in
     `checks.py`/`verbatim.py` that matches nothing counts as important. On ВАдвС 30 of 280 stay in view, the
     rest (words not recognized in the audio, Latin script, unsure words) are folded.
     Each warning links to its place in the protocol, and the place is highlighted in the editor
     (background color, not lines — the user confused those with the browser's spell check)
     (`frontend/src/marks.ts`): a layer behind the textarea, on screen only — never part of the protocol data
     or an export. Places are found from the warning's text and times, so keep „…“ and [h:mm:ss] in new ones.
     What was heard (names swapped by KenLM, unsure words, omitted text) is located by the words around it in the
     transcript (`frontend/src/align.ts`), not by a similar name: the model often rewrites the word itself
     („Станимир Братоев“ → „Ценимир Братоев“). It looks only near the expected moment and needs matching words on
     both sides; otherwise the link says „приблизително“. Omitted text colors the words next to the gap.
     A small arrow above a colored word (`MarkedTextarea`, on screen only) leads back to its warning in the list.
     A warning can be ticked „проверено“ (`ProtocolVersion.checked`, texts of warnings): it loses its color and is
     not counted. Saved at once, without a new version; an edit carries the ticks over for warnings whose text is the
     same (`jobs.keep_checked`), a changed warning must be checked again, a new model draft starts without ticks.
     On ВАдвС 39 of 42 names and 2 of 2 omitted passages are placed; in the САС summaries 27 of 102 names.
6. **Human editing UI**:
   - Audio player + synchronized transcript (timestamps from bgmasr `words[]`); click a
     word → replay from that point.
   - Splitting and merging (2027-01-02, `transcriptEdit.ts`, `protocol.ts`): in the transcript ✎ → „Раздели тук“ at the cursor, a click on a name changes the
     speaker of that turn only; in the protocol „раздели“ / „слей нагоре“. The two are separate edits. In a verbatim protocol the time of the second part
     is found from the words around the cut (`align.splitTime`) and its speaker is taken from the transcript if somebody else already speaks there;
     not found → empty time. Checked by merging and splitting neighbouring statements of real drafts: within 2 s for 401 of 429 and 108 of 110.
     In a summary it was often wrong (7 of 41), so the time is left empty there. Split or merged text still counts as the model's (`checks._untouched`).
   - Protocol editor (form per agenda item, backed by the JSON schema).
   - Workflow: transcript → LLM draft → edit → approve → export.
7. **Eval harness** — script that runs N real meetings × M LLM models and produces a
   score table on: completeness, faithfulness (hallucinations), Bulgarian language
   quality, JSON-schema compliance. The Gemma-4-vs-Qwen4 choice is decided by this, not
   by opinion.
8. **Export** (`sekretar/protocol_docx.py`, 2026-12-29) — Word, the whole protocol or only the decisions, laid out
   like the published САС protocols (agenda, attendance, „Гласували: …“, „На основание горното, Съветът постанови“,
   „Р Е Ш Е Н И Е №“). Used for ВАдвС too, whose own layout differs. What the recording does not have (number,
   hours, who signs) is `Meeting.details`, entered in the download dialog; missing data comes out as dots, never
   guessed. An unapproved version says „ПРОЕКТ“ on each page. Full names — not the public version. PDF: not done.
   Original plan: DOCX/PDF from a fixed template (the official protocol format); archive
   per meeting: recording / transcript / approved protocol.
9. **Two versions of the protocol** (decided 2026-12-19):
   - The draft and the approved protocol keep **full names** of everyone, including
     people outside the body (appointed lawyers, people writing in the chat). This full
     protocol is the internal record.
   - A separate, later **anonymization step (AI)** produces the public version, where
     people outside the body are reduced to initials ("Н.Т.", "И.Я."), as in the
     organization's published protocols. Do not anonymize in the drafting prompt.
   - Built 2027-01-02 in code, not with a model (`sekretar/public_version.py`; „за публикуване“ in the download dialog):
     the program abbreviates everybody who is not a member, present, absent or a signer, and the secretary only switches it
     off per name (user's idea: a doubt then costs extra initials, not a published name). Choices are in `public_names`
     of the meeting or, for all meetings, of the organization. It is applied at download; the stored protocol never changes. ЕГН, mobile
     phones and e-mails are removed. Names are found by first names, surname endings, titles („адв.“) and speaker labels; capitalized words
     that do not look like names stay and are listed apart, where one can be abbreviated, and a missed name can be typed in.
     A lone surname shared with a member stays. On the two official texts of ВАдвС (№ 17, № 24) one person was missed
     („Гийомар“, a lone foreign surname; it is in the second list). An organization without a members list gets a warning: its members would be abbreviated.
   - Developers only have access to the **anonymized** protocols. Eval facts must not
     depend on full names of people outside the body (the reference has only initials).

## Stack

- **Backend:** Python 3.11+, FastAPI (`sekretar/api.py`), async workers (ASR and LLM are heavy).
  Queue is the `jobs` table + one worker (`python -m sekretar.worker`), not Celery/RQ
  (decided 2026-12-20): on 8 GB VRAM ASR and LLM can only run one at a time anyway, RQ
  does not run on Windows, and Celery would add Redis just to order jobs. Steps chain
  транскрипция → чернова → корекция → „за преглед“. Protocol versions are rows
  (чернова / корекция / редакция). The secretary's „Запази“ overwrites the latest редакция (user's wish,
  2026-12-29), „Нова редакция“ keeps it and starts another; what a model wrote and older versions
  are never overwritten (`jobs.save_edit`). Any version can be deleted while another one remains (2027-01-02, `jobs.delete_version`): the edit after a deleted
  draft inherits its text (`ProtocolVersion.machine`, only for the checks) and its review list. Only the latest can be approved, and nothing changes after approval. Unsloth serves one model at a time, so the worker switches them
  (`sekretar/llm/server.py`, `/v1/load` and `/v1/unload`): GPU freed before ASR, Qwen
  loaded before a draft, Gemma before proofreading. Slow Unsloth calls answer 200 even on
  failure, so the state is re-read from `/v1/models` after each switch. A busy model
  (409) is never forced out — the job fails with a message. ASR runs in a child process
  because PyTorch keeps VRAM until its process exits.
  `start.cmd` / `start.sh` (`python -m sekretar.run`) starts API, worker and frontend together, with
  settings from `.env`. Never point the app the user works in at a temporary folder: on
  2026-12-22 a database kept in a scratch directory was wiped with two meetings in it.
  Settings (`sekretar/settings.py`, 2026-12-23): choice for the meeting (`Meeting.options`:
  proofread, asr_device) → `data/settings.json` (settings page) → `SEKRETAR_*` → defaults; the
  worker re-reads them before every job. The Unsloth key is write-only in the API and bound to
  the address it was entered for (a changed address must never receive the old key). The API
  has no login — it is for this computer only.
  External model (2026-12-31, settings page): a service is chosen from a list (`settings.SERVICES`: Gemini, OpenAI, Claude,
  Mistral, OpenRouter, or another one in the OpenAI format by address); each keeps its own write-only key and model. Never used by default: it is ticked per meeting and step (`Meeting.options`: `external_draft` — also „Точки“,
  `external_check`), with a warning that the text and the names leave the computer; the API refuses it when not configured.
  The consent holds for one address (`options.external_to`): after a change of service the job fails until it is given again.
  ASR and voiceprints stay local. The key is bound to its address and is not in backups; https only. Such a client
  (`OpenAICompatClient(external=True)`) sends no `chat_template_kwargs` and no temperature, only `reasoning_effort` („high“,
  „low“ for verbatim editing; dropped on 400/422; OpenRouter takes it as `reasoning.effort`), and waits on 429/5xx. Claude goes
  through the official `anthropic` package (`AnthropicClient`: streaming, adaptive thinking, server-side fallback on refusal).
  First real run (gemini-4-hydrogen, ВАдвС 26.11.2026 without its agenda, one run, 2026-12-31): 5.5 min against 35 with Qwen, points as
  in the official protocol, 5 of 5 decisions under the right one, 75 % of its words in the protocol (Qwen 74 %). More literal: it
  leaves misheard words and „[неясно]“ (46 against 27). BgGPT (`api.bggpt.ai/v1`, „друга услуга“), the same meeting, one run each
  (2027-01-01): BgGPT-4-Q3.8-27B-long 7.5 min, BgGPT-4-G4-31B-long 7.8 min; points and decisions as right as Gemini's, 74 % of the words, but
  plausible wrong words („Европейския съюз“ for „съд“) and, in G4, two changed dates. The other services are tried only with fakes. Useful without a GPU. Google's terms: unpaid use may be read by people and used for training, and only paid services may be offered
  to users in the EEA.
  Backup (`sekretar/backup.py`, 2026-12-29): `sekretar.run` makes one zip (database snapshot, voiceprints, settings
  without the key) in `data/backup` before the API starts, because the API may add columns; the last 10 and one per
  month are kept, nothing new when nothing changed. A second folder (external disk, settings page) gets the same zips and the
  new recordings, in a separate process. It is recognized by its `sekretar-backup` subfolder: without it nothing is written.
  Restore from the settings page works while the app runs: SQLite writes the copy over the open database in one
  transaction, refused while a job runs or waits; the current state becomes a new copy first, and the dialog lists what
  each meeting gains or loses. The command (`--restore`, app stopped) is a last resort. Not encrypted — encryption comes before any cloud folder (user's decision).
  Recovery mode (`sekretar/recovery.py`, 2026-12-29): the database is checked at every start (`quick_check` — `create_all` does
  not notice damage in the middle of the file). With a problem the API starts as a small app that offers only what fits the kind:
  damaged or missing → copy, empty database, restart; busy, full disk, no access → restart only. A missing file in a used
  installation is a problem, never a silent new database. While running, a database error opens the same page over the screen
  (unsaved text stays) with restart only; the full check follows it. Restart: the API exits with code 75 and `sekretar.run`
  starts API and worker again. Nothing is deleted: old files go to `data/backup/преди-…`.
  Members live in `Organization.members` (names only): they feed the attendance list of a new
  meeting (nothing is pre-marked — attendance is legally significant), the glossary and the
  name suggestions. Misheard variants of a name still go in the glossary („име | грешно“).
  Only one worker may run (lock file `data/worker.lock`): a second one marks the
  first one's running job as interrupted and competes for the GPU — on 2026-12-20 a
  stray transcription next to Qwen made reading an 18k-token draft input take 24 min.
  Progress: LLM steps stream the response and write `jobs.progress` (stage, tokens,
  tok/s, expected tokens = transcript chars × ratio of the last finished draft); the
  UI shows a bar with an estimate. bgmasr gives no progress — only the stage.
- **DB:** PostgreSQL (meetings, transcripts, voiceprints, glossaries, protocols).
- **Workers:** GPU node with CUDA; CPU fallback supported (bgmasr runs on CPU — slow but works).
- **Frontend:** React + Vite; player with timeline.
- **LLM inference:** Ollama or llama.cpp (GGUF) for local models; API backend (Claude/Gemini)
  behind a flag for fast development.
- **LLM output:** function calling / JSON-schema validation (pydantic) — retry on invalid response.

## Hardware (CONSTRAINT — important!)

- CPU: Intel Core Ultra 7 255H (laptop), 32 GB RAM.
- GPU: **NVIDIA RTX 3060 Ti — only 8 GB VRAM.**
- Design consequences:
  - bgmasr: ~3.4 GB VRAM — fits, but close to the limit; use `batch_s=120` to cut memory.
    Speaker diarization adds up to 2.5 GB — do not run ASR and diarization simultaneously on
    the same card, or run diarization on CPU.
  - **Do NOT** try to run Gemma 4 31B dense or Qwen4-35B locally on 8 GB VRAM.
    Realistic options: (a) Ollama GGUF Q4 at 12B class (Gemma 4 12B) — fits in 8 GB VRAM or
    spills into 32 GB RAM (slow, but fine for an offline mode); (b) API model for development.
  - Develop the pipeline against an API/small model first; local large-model inference is a
    final-phase optimization.
- Disk: bgmasr ~3.2 GB + EmbeddingGemma ~1.5 GB + KenLM 2 GB + LLM ~8–20 GB → plan ≥50 GB free.

## Build order

1. venv + install bgmasr, run on a test recording, export JSON/SRT.
2. `transcribe.py`: input file → JSON with turns and words.
3. Prompt + pydantic schema for the protocol JSON; run via API (for now) on a mock transcript.
4. Eval harness on 5–10 real meetings.
5. Glossary + number normalization.
6. Voiceprint library (enrollment CLI).
7. FastAPI + DB.
8. Frontend editor.
9. DOCX/PDF export.
10. Anonymization step for the public version (people outside the body → initials).

## Code rules

- Python, type hints, pydantic for schemas.
- All external services (LLM API) behind an `LlmClient` abstraction so the model can be
  swapped without rework.
- Test with real data early — do not build UI before transcript and LLM-draft quality is
  known.
- Keep the MIT license attribution for bgmasr in the README.
