import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  activeJob,
  api,
  isBusy,
  recordingUrl,
  transcriptDownloadUrl,
  type Meeting,
  type Transcript,
  type Version,
  type Протокол,
  type ЗаПреглед,
} from './api'
import { ProtocolEditor, type Update } from './ProtocolEditor'
import { ProtocolNav } from './ProtocolNav'
import { JobProgress } from './JobProgress'
import { isUnknownVoice, pointAt, statementId, textField, warningPoint } from './protocol'
import { ExportDialog } from './ExportDialog'
import { PointsDialog } from './PointsDialog'
import { RedraftDialog } from './RedraftDialog'
import { SecondOpinionDialog } from './SecondOpinionDialog'
import { SpeakersDialog } from './SpeakersDialog'
import { ReviewPanel, type ReviewView } from './ReviewPanel'
import { StatusBadge } from './StatusBadge'
import { formatTime, parseTime } from './time'
import { BackToWarning, CheckedWarnings, findMarks, opinionText, storedMarking, storeMarking, type Marks } from './marks'
import { groupOf, isMinor, sortWarnings, storedOrder, storeOrder } from './warnings'
import { confirmWord, editWords, lastStarted, mergeTurn, needsCheck, renameSpeaker, setSpeaker, splitTurn } from './transcriptEdit'
import { ToTop } from './ToTop'
import { TranscriptView, type EditTurns, type EditWords } from './TranscriptView'

const KIND_LABEL: Record<string, string> = { чернова: 'чернова', корекция: 'след корекция', редакция: 'редакция' }

const savedAt = (iso: string) =>
  new Date(iso).toLocaleString('bg-BG', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' })

export function MeetingPage({ id }: { id: number }) {
  const [meeting, setMeeting] = useState<Meeting | null>(null)
  const [transcript, setTranscript] = useState<Transcript | null>(null)
  const [version, setVersion] = useState<Version | null>(null)
  const [draft, setDraft] = useState<Протокол | null>(null)
  const [exporting, setExporting] = useState(false)
  const [redrafting, setRedrafting] = useState(false)
  const [pointing, setPointing] = useState(false)
  const [asking, setAsking] = useState(false)
  const [speaking, setSpeaking] = useState(false)
  // Изказването, което се слуша от прозореца „Говорители“ — той закрива плейъра, затова спира само.
  const [clip, setClip] = useState<{ start: number; end: number } | null>(null)
  const [review, setReview] = useState<ЗаПреглед[]>([])
  // Версията, с която се пази списъкът — секретарят отбелязва в нея какво е проверил.
  const [reviewVersion, setReviewVersion] = useState<number | null>(null)
  const [dirty, setDirty] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [tab, setTab] = useState<'protocol' | 'review'>('protocol')
  const [order, setOrder] = useState(storedOrder)
  const [marking, setMarking] = useState(storedMarking)
  const [reviewView, setReviewView] = useState<ReviewView>({ minor: false, hideDone: false, open: {} })
  // Къде беше списъкът за преглед, преди да се отиде до място в протокола.
  const pane = useRef<HTMLElement>(null)
  const reviewScroll = useRef(0)
  const [currentTime, setCurrentTime] = useState(0)
  const [follow, setFollow] = useState(true)
  const [audioOnly, setAudioOnly] = useState(false)
  const [speakerNames, setSpeakerNames] = useState<Record<string, string>>({})
  const [transcriptDirty, setTranscriptDirty] = useState(false)
  // Думата, до която е стигнала навигацията по несигурни думи.
  const [focusWord, setFocusWord] = useState<number | null>(null)
  const [checkFixed, setCheckFixed] = useState(false)
  const media = useRef<HTMLVideoElement>(null)

  const fail = (e: unknown) => setError((e as Error).message)

  // Списъкът от втория модел е към последната версия, писана от модел — показва се и
  // след като секретарят е запазил своя редакция върху нея.
  const showReview = useCallback(async (m: Meeting, v: Version) => {
    const source = m.versions.findLast((s) => s.source && s.version <= v.version)
    const from = !source || source.version === v.version ? v : await api.protocol(m.id, source.version)
    setReview(from.review)
    setReviewVersion(from.version)
  }, [])

  const showVersion = useCallback(async (m: Meeting, number?: number) => {
    const v = await api.protocol(m.id, number)
    setVersion(v)
    setDraft(structuredClone(v.protocol))
    setDirty(false)
    await showReview(m, v)
  }, [showReview])

  useEffect(() => {
    api.meeting(id).then(async (m) => {
      setMeeting(m)
      if (m.versions.length) await showVersion(m)
    }).catch(fail)
    api.transcript(id).then((t) => setTranscript(t.transcript), () => setTranscript(null))
  }, [id, showVersion])

  // Докато работникът пише, следим за нова версия (без да губим редакция).
  const busy = meeting ? isBusy(meeting) : false
  useEffect(() => {
    if (!busy) return
    const timer = setInterval(async () => {
      try {
        const m = await api.meeting(id)
        const before = meeting?.versions.length ?? 0
        setMeeting(m)
        // Сравнението на гласовете само предлага — предложенията се показват, щом е готово.
        const done = m.jobs.at(-1)
        if (!isBusy(m) && done?.kind === 'определяне на говорителите' && done.status === 'готова') setSpeaking(true)
        if (m.versions.length !== before && !dirty) await showVersion(m)
        // Второто мнение не прави нова версия — опреснява се само списъкът.
        else if (!isBusy(m) && m.versions.length) await showReview(m, await api.protocol(m.id, version?.version))
        if (!transcript) api.transcript(id).then((t) => setTranscript(t.transcript), () => {})
      } catch (e) {
        fail(e)
      }
    }, 5000)
    return () => clearInterval(timer)
  }, [busy, id, meeting, dirty, transcript, version, showVersion, showReview])

  // Предупреждение при затваряне с незапазени промени.
  const unsaved = dirty || transcriptDirty
  useEffect(() => {
    if (!unsaved) return
    const onLeave = (e: BeforeUnloadEvent) => e.preventDefault()
    window.addEventListener('beforeunload', onLeave)
    return () => window.removeEventListener('beforeunload', onLeave)
  }, [unsaved])

  const seek = useCallback((seconds: number) => {
    const el = media.current
    if (!el) return
    el.currentTime = seconds
    setCurrentTime(seconds)
    void el.play().catch(() => {})
  }, [])

  const playClip = (c: { начало: number; край: number } | null) => {
    setClip(c && { start: c.начало, end: c.край })
    if (c) seek(c.начало)
    else media.current?.pause()
  }

  const update: Update = useCallback((change) => {
    setDraft((prev) => {
      if (!prev) return prev
      const next = structuredClone(prev)
      change(next)
      return next
    })
    setDirty(true)
  }, [])

  const approved = meeting?.status === 'одобрен' || (version?.approved ?? false)
  const latest = meeting?.versions.at(-1)?.version
  const readOnly = approved
  // Написаното от модел и по-старите версии не се презаписват.
  const overwrites = version?.kind === 'редакция' && version.version === latest

  const names = useMemo(() => {
    const set = new Set<string>([...(meeting?.members ?? []), ...(meeting?.present ?? []), ...(meeting?.absent ?? []), ...(draft?.присъстващи ?? [])])
    transcript?.turns.forEach((t) => !isUnknownVoice(t.speaker) && set.add(t.speaker))
    return [...set]
  }, [meeting, draft, transcript])

  const unknownVoices = useMemo(() => {
    const set = new Set<string>()
    transcript?.turns.forEach((t) => isUnknownVoice(t.speaker) && set.add(t.speaker))
    draft?.точки.forEach((т) => т.изказвания.forEach((и) => isUnknownVoice(и.говорител) && set.add(и.говорител)))
    return [...set].sort()
  }, [transcript, draft])

  const warningsByPoint = useMemo(() => {
    const map = new Map<number, string[]>()
    for (const { text: w } of draft ? sortWarnings(version?.warnings ?? [], draft, order) : []) {
      const номер = draft && !w.includes('преслушайте') ? warningPoint(draft, w) : null
      if (номер === null || version?.checked.includes(w)) continue
      const list = map.get(номер) ?? []
      list.push(w)
      map.set(номер, list)
    }
    for (const r of review) {
      if (r.вид !== 'второ мнение' || r.прегледано || !r.час || !draft) continue
      const номер = pointAt(draft, r.час)
      if (номер !== null) map.set(номер, [...(map.get(номер) ?? []), opinionText(r)])
    }
    return map
  }, [version, draft, review, order])

  const checked = useMemo(() => new Set(version?.checked), [version])

  const marks = useMemo<Marks>(
    () => (draft
      ? findMarks(draft, version?.warnings ?? [], review.filter((r) => r.вид === 'второ мнение'), transcript, checked)
      : { fields: new Map(), places: new Map() }),
    [draft, version, review, transcript, checked],
  )

  const showTab = (next: 'protocol' | 'review') => {
    if (next === tab) return
    if (tab === 'review') reviewScroll.current = pane.current?.scrollTop ?? 0
    setTab(next)
    if (next === 'review') setTimeout(() => pane.current?.scrollTo({ top: reviewScroll.current }))
  }

  const markReviewed = (index: number, done: boolean) => {
    if (reviewVersion === null) return
    const mark = (value: boolean) =>
      setReview((prev) => prev.map((r, i) => (i === index ? { ...r, прегледано: value } : r)))
    mark(done)
    api.markReviewed(id, reviewVersion, index, done).catch((e) => {
      mark(!done)
      fail(e)
    })
  }

  /** Отбелязва забележка като проверена — от списъка или при точката, където е и второто мнение. */
  const markChecked = (warning: string, done: boolean) => {
    const opinion = review.findIndex((r) => r.вид === 'второ мнение' && opinionText(r) === warning)
    if (opinion >= 0) return markReviewed(opinion, done)
    if (!version) return
    const number = version.version
    const mark = (value: boolean) =>
      setVersion((v) => (v && v.version === number
        ? { ...v, checked: [...v.checked.filter((w) => w !== warning), ...(value ? [warning] : [])] } : v))
    mark(done)
    api.markChecked(id, number, warning, done).catch((e) => {
      mark(!done)
      fail(e)
    })
  }

  const changeTranscript = useCallback((change: (t: Transcript) => Transcript) => {
    setTranscript((prev) => (prev ? change(prev) : prev))
    setTranscriptDirty(true)
  }, [])

  const editTranscript: EditWords = useCallback(
    (turn, from, to, text) => changeTranscript((t) => editWords(t, turn, from, to, text)),
    [changeTranscript],
  )

  const editTurns: EditTurns = useMemo(() => ({
    // Първо поправките в абзаца: всяка дума от текста става една дума с време.
    split: (turn, from, to, text, at) => changeTranscript((t) => splitTurn(editWords(t, turn, from, to, text), turn, from + at)),
    merge: (turn) => {
      setFocusWord(null)
      changeTranscript((t) => mergeTurn(t, turn))
    },
    speaker: (turn, name) => changeTranscript((t) => setSpeaker(t, turn, name)),
  }), [changeTranscript])

  const renameVoice = (label: string) => {
    const name = speakerNames[label]?.trim()
    if (!name) return
    changeTranscript((t) => renameSpeaker(t, label, name))
    if (draft) update((p) => p.точки.forEach((т) => т.изказвания.forEach((и) => { if (и.говорител === label) и.говорител = name })))
  }

  // Изказванията на всеки неразпознат глас — в транскрипта и в протокола.
  const voiceTurns = useMemo(() => {
    const map = new Map<string, number[]>()
    transcript?.turns.forEach((t) => isUnknownVoice(t.speaker) && map.set(t.speaker, [...(map.get(t.speaker) ?? []), t.start]))
    return map
  }, [transcript])
  const voiceStatements = useMemo(() => {
    const map = new Map<string, Statement[]>()
    draft?.точки.forEach((т) =>
      т.изказвания.forEach((и, i) => {
        if (isUnknownVoice(и.говорител)) map.set(и.говорител, [...(map.get(и.говорител) ?? []), { номер: т.номер, i, час: и.час }])
      }),
    )
    return map
  }, [draft])

  const reveal = (element: Element) => {
    // Само дясната колона — scrollIntoView мести и цялата страница.
    const pane = element.closest('.right')
    if (pane) {
      const r = element.getBoundingClientRect()
      const box = pane.getBoundingClientRect()
      // Под лентата с навигацията: дългото започва от горе, краткото е в средата.
      const nav = (pane.querySelector('.protocol-nav')?.getBoundingClientRect().height ?? 0) + 12
      const gap = Math.max(nav, nav + (box.height - nav - r.height) / 2)
      const by = r.top - box.top - gap
      // Плавно само наблизо: през стотици изказвания превъртането е бавно.
      pane.scrollTo({ top: pane.scrollTop + by, behavior: Math.abs(by) < 2 * box.height ? 'smooth' : 'auto' })
    } else {
      element.scrollIntoView({ block: 'center', behavior: 'smooth' })
    }
    document.querySelectorAll('.flash, .target').forEach((e) => e.classList.remove('flash', 'target'))
  }

  const goTo = (elementId: string) => {
    showTab('protocol')
    setTimeout(() => {
      const element = document.getElementById(elementId)
      if (!element) return
      reveal(element)
      void element.offsetWidth // анимацията тръгва отначало
      element.classList.add(element.tagName === 'MARK' ? 'target' : 'flash')
    }, 50)
  }

  /** От дума в черновата към забележките за нея. */
  const goToWarning = (placeId: string) => {
    const texts = [...marks.places].flatMap(([text, places]) => (places.some((p) => p.id === placeId) ? [text] : []))
    if (!texts.length) return
    const listed = texts.filter((t) => version?.warnings.includes(t))
    // Свитите групи се разгъват, за да се вижда забележката.
    setReviewView((view) => ({
      hideDone: view.hideDone && !listed.some((t) => checked.has(t)),
      minor: view.minor || listed.some((t) => isMinor(groupOf(t))),
      open: { ...view.open, ...Object.fromEntries(listed.map((t) => [groupOf(t), true])) },
    }))
    showTab('review')
    setTimeout(() => {
      const rows = [...document.querySelectorAll<HTMLElement>('div.review [data-warning]')].filter((e) => texts.includes(e.dataset.warning!))
      if (!rows.length) return
      reveal(rows[0])
      for (const row of rows) {
        row.classList.add('target')
        row.querySelectorAll<HTMLElement>('[data-place]').forEach((b) => b.classList.toggle('target', b.dataset.place === placeId))
      }
    }, 50)
  }

  const goToStatement = (номер: number, i: number) => goTo(statementId(номер, i))

  const [styling, setStyling] = useState(false)
  const latestDraft = useRef(draft)
  useEffect(() => {
    latestDraft.current = draft
  }, [draft])
  const restyle = async () => {
    if (!draft) return
    setStyling(true)
    try {
      const styled = await api.restyleProtocol(id, draft)
      if (latestDraft.current !== draft) {
        // Междувременните редакции не бива да се загубят.
        setError('Протоколът беше променен, докато се оформяше. Натиснете „Оформи съкращенията“ отново.')
      } else if (JSON.stringify(styled) !== JSON.stringify(draft)) {
        setDraft(styled)
        setDirty(true)
      }
    } catch (e) {
      fail(e)
    } finally {
      setStyling(false)
    }
  }

  // Маркиран текст вляво → изказването в протокола, което покрива този момент.
  const selectTime = (seconds: number) => {
    if (!draft) return
    const timed = draft.точки.flatMap((т) =>
      т.изказвания.map((и, i) => ({ номер: т.номер, i, at: parseTime(и.час) })),
    ).filter((s): s is { номер: number; i: number; at: number } => s.at !== null)
    if (!timed.length) return
    const before = timed.filter((s) => s.at <= seconds + 1)
    const target = before.length
      ? before.reduce((a, b) => (b.at >= a.at ? b : a))
      : timed.reduce((a, b) => (b.at < a.at ? b : a))
    goToStatement(target.номер, target.i)
  }

  // Несигурни думи: напред/назад от последната посетена (или от текущия момент).
  const toCheck = useMemo(
    () => (transcript ? transcript.words.flatMap((w, i) => (needsCheck(w, checkFixed) ? [i] : [])) : []),
    [transcript, checkFixed],
  )
  const checkPosition = focusWord === null ? -1 : toCheck.indexOf(focusWord)
  const goToWord = (index: number) => {
    if (!transcript) return
    setFocusWord(index)
    seek(Math.max(0, transcript.words[index].start - 1))
  }
  const stepWord = (direction: 1 | -1) => {
    if (!transcript || !toCheck.length) return
    const from = focusWord ?? lastStarted(transcript.words, currentTime)
    const target = direction > 0 ? toCheck.find((i) => i > from) : toCheck.findLast((i) => i < from)
    if (target !== undefined) goToWord(target)
  }
  const confirmFocused = () => {
    if (focusWord === null || checkPosition < 0) return
    changeTranscript((t) => confirmWord(t, focusWord))
    const next = toCheck[checkPosition + 1]
    if (next !== undefined) goToWord(next)
  }
  // F8 / Shift+F8 — следваща / предишна дума за проверка.
  const stepRef = useRef(stepWord)
  useEffect(() => {
    stepRef.current = stepWord
  })
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'F8') return
      e.preventDefault()
      stepRef.current(e.shiftKey ? -1 : 1)
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  const save = async (asNew = false) => {
    if (!meeting) return
    setSaving(true)
    setError(null)
    try {
      // Първо транскриптът — проверките на протокола се правят срещу него.
      if (transcriptDirty && transcript) {
        const saved = await api.saveTranscript(meeting.id, transcript)
        setTranscript(saved.transcript)
        setTranscriptDirty(false)
      }
      if ((dirty || asNew) && draft) {
        const saved = await api.saveProtocol(meeting.id, draft, asNew ? undefined : (version ?? undefined))
        setVersion(saved)
        setDraft(structuredClone(saved.protocol))
        setDirty(false)
      }
      setMeeting(await api.meeting(meeting.id))
    } catch (e) {
      fail(e)
    } finally {
      setSaving(false)
    }
  }

  const approve = async () => {
    if (!meeting || !version) return
    if (unsaved) {
      setError('Първо запазете промените — одобрява се запазена версия.')
      return
    }
    const ok = window.confirm(
      `Одобрявате версия ${version.version} на протокола?\n\nСлед одобрение протоколът не може да се променя.`,
    )
    if (!ok) return
    try {
      const v = await api.approve(meeting.id, version.version)
      setVersion(v)
      setMeeting(await api.meeting(meeting.id))
    } catch (e) {
      fail(e)
    }
  }

  const deleteVersion = async () => {
    if (!meeting || !version) return
    const ok = window.confirm(
      `Да се изтрие ли ${version.version}. ${KIND_LABEL[version.kind] ?? version.kind} от ${savedAt(version.created_at)}${version.model ? ` (${version.model})` : ''}?` +
        `${dirty ? ' Незапазените промени в нея също ще се загубят.' : ''}\n\nИзтриването не може да се върне. Другите версии остават.`,
    )
    if (!ok) return
    try {
      const m = await api.deleteVersion(meeting.id, version.version)
      setMeeting(m)
      await showVersion(m)
    } catch (e) {
      fail(e)
    }
  }

  const askSecondOpinion = () => {
    if (unsaved) {
      setError('Първо запазете промените — вторият модел се сравнява със запазения протокол.')
      return
    }
    setAsking(true)
  }

  const jobStarted = () => {
    setRedrafting(false)
    setAsking(false)
    setSpeaking(false)
    api.meeting(id).then(setMeeting).catch(fail)
  }

  const speakersApplied = async (m: Meeting) => {
    setSpeaking(false)
    setMeeting(m)
    try {
      setTranscript((await api.transcript(id)).transcript)
      await showVersion(m)
    } catch (e) {
      fail(e)
    }
  }

  const changeVersion = async (number: number) => {
    if (!meeting) return
    if (dirty && !window.confirm('Има незапазени промени. Да се загубят ли?')) return
    await showVersion(meeting, number).catch(fail)
  }

  if (!meeting) {
    return <main className="page">{error ? <p className="error">{error}</p> : <p className="muted">Зареждане…</p>}</main>
  }

  const job = activeJob(meeting)
  const failedJob = [...meeting.jobs].reverse().find((j) => j.status === 'грешка')

  return (
    <main className="meeting">
      <div className="meeting-bar">
        <a href="#/" className="back">← Заседания</a>
        <h1>
          {draft?.орган ?? meeting.organization} · {meeting.date}
        </h1>
        <StatusBadge status={meeting.status} />
        <div className="spacer" />
        {meeting.versions.length > 0 && version && (
          <select value={version.version} title={version.model ? `Модел: ${version.model}` : undefined} onChange={(e) => changeVersion(Number(e.target.value))}>
            {meeting.versions.map((v) => (
              <option key={v.version} value={v.version}>
                {v.version}. {KIND_LABEL[v.kind] ?? v.kind}, {savedAt(v.created_at)}
                {v.approved ? ' (одобрена)' : ''}
              </option>
            ))}
          </select>
        )}
        {!approved && version && meeting.versions.length > 1 && (
          <button className="remove" onClick={deleteVersion} disabled={saving || busy} title="Изтрий тази версия" aria-label="Изтрий тази версия">
            ×
          </button>
        )}
        {draft && version && <button onClick={() => setExporting(true)} title="Целият протокол или само решенията, в Word">Изтегли</button>}
        {!approved && (draft || transcript) && (
          <>
            {transcript && <button onClick={() => setRedrafting(true)} disabled={busy}>Нова чернова</button>}
            {transcript && (
              <button onClick={() => setPointing(true)} disabled={busy} title="Дневният ред и точките на протокола">
                Точки
              </button>
            )}
            {transcript && draft && (
              <button onClick={() => setSpeaking(true)} disabled={busy} title="Кой говори — наново по гласовите проби">
                Говорители
              </button>
            )}
            {transcript && draft && (
              <button onClick={askSecondOpinion} disabled={busy} title="Втори модел проверява точките и решенията">
                Второ мнение
              </button>
            )}
            {draft && (
              <button
                onClick={() => save(true)}
                disabled={saving}
                title="Записва промените в нова редакция; сегашната остава, както е записана"
              >
                Нова редакция
              </button>
            )}
            <button
              className="primary"
              onClick={() => save()}
              disabled={!unsaved || saving}
              title={overwrites ? 'Записва върху тази редакция' : 'Ще направи нова редакция — тази версия остава непроменена'}
            >
              {saving ? 'Запазване…' : unsaved ? 'Запази' : 'Запазено'}
            </button>
            {draft && (
              <button className="approve" onClick={approve} disabled={unsaved || busy || version?.version !== latest}>
                Одобри
              </button>
            )}
          </>
        )}
      </div>
      {exporting && version && (
        <ExportDialog
          meeting={meeting}
          version={version.version}
          approved={version.approved}
          unsaved={dirty}
          unchecked={version.warnings.filter((w) => !checked.has(w)).length}
          names={names}
          onClose={() => setExporting(false)}
          onSaved={(details) => setMeeting((m) => (m ? { ...m, details } : m))}
        />
      )}
      {pointing && (
        <PointsDialog
          meeting={meeting}
          verbatim={draft?.вид === 'стенографски'}
          unsaved={unsaved}
          onClose={() => setPointing(false)}
          onChanged={setMeeting}
        />
      )}
      {redrafting && <RedraftDialog meeting={meeting} onClose={() => setRedrafting(false)} onStarted={jobStarted} />}
      {speaking && (
        <SpeakersDialog
          meeting={meeting}
          unsaved={unsaved}
          playing={clip?.start ?? null}
          onPlay={playClip}
          onClose={() => {
            setSpeaking(false)
            if (clip) playClip(null)
          }}
          onStarted={jobStarted}
          onApplied={speakersApplied}
        />
      )}
      {asking && <SecondOpinionDialog meeting={meeting} onClose={() => setAsking(false)} onStarted={jobStarted} />}
      {error && <p className="error bar-error" onClick={() => setError(null)}>{error}</p>}
      {failedJob && meeting.status === 'грешка' && (
        <p className="error bar-error">
          Задача „{failedJob.kind}“ завърши с грешка: {failedJob.error}{' '}
          <button onClick={() => api.retry(failedJob.id).then(() => api.meeting(id)).then(setMeeting).catch(fail)}>
            Повтори
          </button>
        </p>
      )}
      {approved && <p className="notice">Протоколът е одобрен — само за четене.</p>}

      <div className="columns">
        <aside className="left">
          <video
            ref={media}
            className={`player${audioOnly ? ' audio-only' : ''}`}
            src={recordingUrl(meeting.id)}
            controls
            preload="metadata"
            onTimeUpdate={(e) => {
              setCurrentTime(e.currentTarget.currentTime)
              if (clip && e.currentTarget.currentTime >= clip.end) playClip(null)
            }}
            onLoadedMetadata={(e) => setAudioOnly(e.currentTarget.videoWidth === 0)}
          />
          <datalist id="names">
            {names.map((n) => <option key={n} value={n} />)}
          </datalist>
          <div className="transcript-tools">
            <label className="check">
              <input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} />
              следвай записа
            </label>
            <span className="legend">
              <span className="w low">несигурна дума</span> <span className="w fixed">поправена автоматично</span>
            </span>
          </div>
          {transcript && (
            <div className="transcript-tools">
              <span className="word-nav">
                <button onClick={() => stepWord(-1)} disabled={!toCheck.length} title="Предишна дума за проверка (Shift+F8)">
                  ◀
                </button>
                <span className="muted">
                  {toCheck.length === 0
                    ? 'няма думи за проверка'
                    : checkPosition >= 0
                      ? `дума ${checkPosition + 1} от ${toCheck.length} за проверка`
                      : `${toCheck.length} думи за проверка`}
                </span>
                <button onClick={() => stepWord(1)} disabled={!toCheck.length} title="Следваща дума за проверка (F8)">
                  ▶
                </button>
                {!readOnly && checkPosition >= 0 && (
                  <button onClick={confirmFocused} title="Думата е вярна — махни отметката и иди на следващата">
                    ✓ вярна
                  </button>
                )}
                <label className="check muted" title="Думи, сменени от езиковия модел — повечето са верни">
                  <input type="checkbox" checked={checkFixed} onChange={(e) => setCheckFixed(e.target.checked)} />
                  и поправените
                </label>
              </span>
              <span className="downloads">
                Изтегли:
                {(['docx', 'txt', 'srt'] as const).map((format) => (
                  <a
                    key={format}
                    href={transcriptDownloadUrl(meeting.id, format)}
                    onClick={(e) => {
                      if (!transcriptDirty) return
                      e.preventDefault()
                      setError('Първо запазете поправките — изтегля се запазеният транскрипт.')
                    }}
                  >
                    {format.toUpperCase()}
                  </a>
                ))}
              </span>
            </div>
          )}
          {transcript ? (
            <TranscriptView
              transcript={transcript}
              currentTime={currentTime}
              follow={follow}
              focusWord={focusWord}
              readOnly={readOnly}
              onSeek={seek}
              onEdit={editTranscript}
              turns={editTurns}
              onSelectTime={selectTime}
            />
          ) : (
            <p className="muted">Транскриптът още не е готов.</p>
          )}
        </aside>

        <section ref={pane} className={`right${marking && !approved ? ' marking' : ''}`}>
          {job && (
            <div className="card">
              <JobProgress job={job} />
            </div>
          )}
          {!draft ? (
            !job && <p className="muted">Още няма чернова.</p>
          ) : (
            <>
              {unknownVoices.length > 0 && !readOnly && (
                <details className="card voices">
                  <summary>
                    <h2>Неразпознати гласове ({unknownVoices.length})</h2>
                  </summary>
                  <p className="muted small">
                    Чуйте гласа (щракнете час) и посочете кой е — името се сменя навсякъде в транскрипта и
                    протокола.
                  </p>
                  {unknownVoices.map((label) => (
                    <div key={label} className="voice">
                      <div className="voice-row">
                        <span className="speaker unknown">{label}</span>
                        <input
                          list="names"
                          placeholder="име"
                          value={speakerNames[label] ?? ''}
                          onChange={(e) => setSpeakerNames({ ...speakerNames, [label]: e.target.value })}
                        />
                        <button onClick={() => renameVoice(label)} disabled={!speakerNames[label]?.trim()}>
                          Смени навсякъде
                        </button>
                      </div>
                      <VoiceLinks
                        turns={voiceTurns.get(label) ?? []}
                        statements={voiceStatements.get(label) ?? []}
                        onSeek={seek}
                        onStatement={goToStatement}
                      />
                    </div>
                  ))}
                </details>
              )}
              <div className="tabs">
                <button className={tab === 'protocol' ? 'active' : ''} onClick={() => showTab('protocol')}>
                  Протокол
                </button>
                <button className={tab === 'review' ? 'active' : ''} onClick={() => showTab('review')}>
                  За преглед ({(version?.warnings.filter((w) => !checked.has(w)).length ?? 0) + review.filter((r) => !r.прегледано).length})
                </button>
              </div>
              <CheckedWarnings.Provider value={{ checked, mark: readOnly ? null : markChecked }}>
              {tab === 'protocol' ? (
                <>
                <ProtocolNav protocol={draft} onGo={goTo} />
                {(version?.warnings.length ?? 0) > 0 && (
                  <label className="check small">
                    <input type="checkbox" checked={marking} onChange={(e) => {
                      setMarking(e.target.checked)
                      storeMarking(e.target.checked)
                    }} />
                    <span>
                      Оцветявай местата за преглед
                      <span className="mark-sample важно">важно</span>
                      <span className="mark-sample дребно">дребно</span>{' '}
                      <span className="muted">— само на екрана, не влиза в протокола</span>
                    </span>
                  </label>
                )}
                {draft.вид === 'стенографски' && !readOnly && (
                  <p className="muted small">
                    <button className="small" onClick={restyle} disabled={styling}>
                      {styling ? 'Оформя…' : 'Оформи съкращенията'}
                    </button>{' '}
                    „член 36, алинея 4“ → „чл. 36, ал. 4“, „тая“ → „тази“, „2 дни“ → „два дни“. Новите чернови са оформени вече.
                  </p>
                )}
                <BackToWarning.Provider value={goToWarning}>
                  <ProtocolEditor
                    key={version?.version}
                    meetingId={id}
                    transcript={transcript}
                    protocol={draft}
                    update={update}
                    readOnly={readOnly}
                    warningsByPoint={warningsByPoint}
                    marks={marks}
                    onGo={goTo}
                    members={meeting.members}
                    onSeek={seek}
                    onShowTime={selectTime}
                  />
                </BackToWarning.Provider>
                </>
              ) : (
                <ReviewPanel
                  protocol={draft}
                  review={review}
                  warnings={version?.warnings ?? []}
                  readOnly={readOnly}
                  onSeek={seek}
                  marks={marks}
                  onGo={goTo}
                  view={reviewView}
                  onView={setReviewView}
                  order={order}
                  onOrder={(next) => {
                    setOrder(next)
                    storeOrder(next)
                  }}
                  onReviewed={markReviewed}
                  setText={(itemId, text) => update((p) => { textField(p, itemId, text) })}
                />
              )}
              </CheckedWarnings.Provider>
            </>
          )}
          <ToTop pane={pane} />
        </section>
      </div>
    </main>
  )
}

interface Statement {
  номер: number
  i: number
  час: string
}

const SHOWN = 12

interface VoiceLinksProps {
  turns: number[]
  statements: Statement[]
  onSeek: (seconds: number) => void
  onStatement: (номер: number, i: number) => void
}

/** Връзки към изказванията на един неразпознат глас. */
function VoiceLinks({ turns, statements, onSeek, onStatement }: VoiceLinksProps) {
  const [all, setAll] = useState(false)
  const shown = all ? turns : turns.slice(0, SHOWN)
  return (
    <div className="voice-links small">
      {statements.length > 0 && (
        <div>
          <span className="muted">В протокола:</span>
          {statements.map((s) => (
            <button key={`${s.номер}-${s.i}`} className="time" onClick={() => onStatement(s.номер, s.i)}>
              т. {s.номер} · {s.час || '?'}
            </button>
          ))}
        </div>
      )}
      {turns.length > 0 && (
        <div>
          <span className="muted">В транскрипта ({turns.length}):</span>
          {shown.map((start, k) => (
            <button key={k} className="time" onClick={() => onSeek(start)} title="Чуй гласа">
              {formatTime(start)}
            </button>
          ))}
          {turns.length > SHOWN && (
            <button className="time" onClick={() => setAll(!all)}>
              {all ? 'по-малко' : `още ${turns.length - SHOWN}`}
            </button>
          )}
        </div>
      )}
    </div>
  )
}
