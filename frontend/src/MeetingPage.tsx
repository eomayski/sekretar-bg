import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import {
  api,
  isBusy,
  recordingUrl,
  type Meeting,
  type Transcript,
  type Version,
  type Протокол,
  type ЗаПреглед,
} from './api'
import { ProtocolEditor, type Update } from './ProtocolEditor'
import { isUnknownVoice, textField } from './protocol'
import { ReviewPanel } from './ReviewPanel'
import { StatusBadge } from './StatusBadge'
import { TranscriptView } from './TranscriptView'

const KIND_LABEL: Record<string, string> = { чернова: 'чернова', корекция: 'след корекция', редакция: 'редакция' }

export function MeetingPage({ id }: { id: number }) {
  const [meeting, setMeeting] = useState<Meeting | null>(null)
  const [transcript, setTranscript] = useState<Transcript | null>(null)
  const [version, setVersion] = useState<Version | null>(null)
  const [draft, setDraft] = useState<Протокол | null>(null)
  const [review, setReview] = useState<ЗаПреглед[]>([])
  const [dirty, setDirty] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)
  const [tab, setTab] = useState<'protocol' | 'review'>('protocol')
  const [currentTime, setCurrentTime] = useState(0)
  const [follow, setFollow] = useState(true)
  const [audioOnly, setAudioOnly] = useState(false)
  const [speakerNames, setSpeakerNames] = useState<Record<string, string>>({})
  // Имената, които секретарят е потвърдил — показват се и в транскрипта.
  const [voiceNames, setVoiceNames] = useState<Record<string, string>>({})
  const media = useRef<HTMLVideoElement>(null)

  const fail = (e: unknown) => setError((e as Error).message)

  const showVersion = useCallback(async (m: Meeting, number?: number) => {
    const v = await api.protocol(m.id, number)
    setVersion(v)
    setDraft(structuredClone(v.protocol))
    setDirty(false)
    // Списъкът от езиковата корекция е към версия „корекция“ — показва се и след
    // като секретарят е запазил своя редакция върху нея.
    const source = [...m.versions].reverse().find((s) => s.kind === 'корекция' && s.version <= v.version)
    if (v.review.length || !source) setReview(v.review)
    else setReview((await api.protocol(m.id, source.version)).review)
  }, [])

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
        if (m.versions.length !== before && !dirty) await showVersion(m)
        if (!transcript) api.transcript(id).then((t) => setTranscript(t.transcript), () => {})
      } catch (e) {
        fail(e)
      }
    }, 5000)
    return () => clearInterval(timer)
  }, [busy, id, meeting, dirty, transcript, showVersion])

  // Предупреждение при затваряне с незапазени промени.
  useEffect(() => {
    if (!dirty) return
    const onLeave = (e: BeforeUnloadEvent) => e.preventDefault()
    window.addEventListener('beforeunload', onLeave)
    return () => window.removeEventListener('beforeunload', onLeave)
  }, [dirty])

  const seek = useCallback((seconds: number) => {
    const el = media.current
    if (!el) return
    el.currentTime = seconds
    setCurrentTime(seconds)
    void el.play().catch(() => {})
  }, [])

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

  const names = useMemo(() => {
    const set = new Set<string>([...(meeting?.present ?? []), ...(meeting?.absent ?? []), ...(draft?.присъстващи ?? [])])
    return [...set]
  }, [meeting, draft])

  const unknownVoices = useMemo(() => {
    const set = new Set<string>()
    transcript?.turns.forEach((t) => isUnknownVoice(t.speaker) && set.add(t.speaker))
    draft?.точки.forEach((т) => т.изказвания.forEach((и) => isUnknownVoice(и.говорител) && set.add(и.говорител)))
    return [...set].sort()
  }, [transcript, draft])

  const warningsByPoint = useMemo(() => {
    const map = new Map<number, string[]>()
    for (const w of version?.warnings ?? []) {
      const m = w.match(/^Точка (\d+)/)
      if (!m || w.includes('преслушайте')) continue
      const list = map.get(Number(m[1])) ?? []
      list.push(w)
      map.set(Number(m[1]), list)
    }
    return map
  }, [version])

  const renameVoice = (label: string) => {
    const name = speakerNames[label]?.trim()
    if (!name) return
    setVoiceNames({ ...voiceNames, [label]: name })
    update((p) => p.точки.forEach((т) => т.изказвания.forEach((и) => { if (и.говорител === label) и.говорител = name })))
  }

  const save = async () => {
    if (!meeting || !draft) return
    setSaving(true)
    setError(null)
    try {
      const saved = await api.saveProtocol(meeting.id, draft)
      const m = await api.meeting(meeting.id)
      setMeeting(m)
      setVersion(saved)
      setDraft(structuredClone(saved.protocol))
      setDirty(false)
    } catch (e) {
      fail(e)
    } finally {
      setSaving(false)
    }
  }

  const approve = async () => {
    if (!meeting || !version) return
    if (dirty) {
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

  const redraft = async () => {
    if (!meeting) return
    if (!window.confirm('Да се състави нова чернова от записа? Текущите версии остават в историята.')) return
    try {
      await api.redraft(meeting.id)
      setMeeting(await api.meeting(meeting.id))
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
          <select value={version.version} onChange={(e) => changeVersion(Number(e.target.value))}>
            {meeting.versions.map((v) => (
              <option key={v.version} value={v.version}>
                версия {v.version} — {KIND_LABEL[v.kind] ?? v.kind}
                {v.approved ? ' (одобрена)' : ''}
              </option>
            ))}
          </select>
        )}
        {!approved && draft && (
          <>
            <button onClick={redraft} disabled={busy}>Нова чернова</button>
            <button className="primary" onClick={save} disabled={!dirty || saving}>
              {saving ? 'Запазване…' : dirty ? 'Запази' : 'Запазено'}
            </button>
            <button className="approve" onClick={approve} disabled={dirty || busy || version?.version !== latest}>
              Одобри
            </button>
          </>
        )}
      </div>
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
            onTimeUpdate={(e) => setCurrentTime(e.currentTarget.currentTime)}
            onLoadedMetadata={(e) => setAudioOnly(e.currentTarget.videoWidth === 0)}
          />
          <div className="transcript-tools">
            <label className="check">
              <input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} />
              следвай записа
            </label>
            <span className="legend">
              <span className="w low">несигурна дума</span> <span className="w fixed">поправена автоматично</span>
            </span>
          </div>
          {transcript ? (
            <TranscriptView
              transcript={transcript}
              currentTime={currentTime}
              follow={follow}
              speakerNames={voiceNames}
              onSeek={seek}
            />
          ) : (
            <p className="muted">Транскриптът още не е готов.</p>
          )}
        </aside>

        <section className="right">
          {!draft ? (
            <p className="muted">
              {busy ? 'Черновата се съставя — това отнема около 15–20 минути за час запис.' : 'Още няма чернова.'}
            </p>
          ) : (
            <>
              {unknownVoices.length > 0 && !readOnly && (
                <details className="card voices">
                  <summary>
                    <h2>Неразпознати гласове ({unknownVoices.length})</h2>
                  </summary>
                  <p className="muted small">
                    Чуйте гласа в транскрипта и посочете кой е — името се сменя във всички изказвания.
                  </p>
                  {unknownVoices.map((label) => (
                    <div key={label} className="voice-row">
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
                  ))}
                </details>
              )}
              <div className="tabs">
                <button className={tab === 'protocol' ? 'active' : ''} onClick={() => setTab('protocol')}>
                  Протокол
                </button>
                <button className={tab === 'review' ? 'active' : ''} onClick={() => setTab('review')}>
                  За преглед ({(version?.warnings.length ?? 0) + review.length})
                </button>
              </div>
              {tab === 'protocol' ? (
                <ProtocolEditor
                  key={version?.version}
                  protocol={draft}
                  update={update}
                  readOnly={readOnly}
                  warningsByPoint={warningsByPoint}
                  names={names}
                  onSeek={seek}
                />
              ) : (
                <ReviewPanel
                  protocol={draft}
                  review={review}
                  warnings={version?.warnings ?? []}
                  readOnly={readOnly}
                  onSeek={seek}
                  setText={(itemId, text) => update((p) => { textField(p, itemId, text) })}
                />
              )}
            </>
          )}
        </section>
      </div>
    </main>
  )
}
