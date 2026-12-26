import { useEffect, useRef, useState } from 'react'
import { api, ApiError, recordingUrl, type Meeting, type MeetingSpeaker, type Organization, type Piece, type Voice } from './api'
import { isUnknownVoice } from './protocol'
import { formatTime } from './time'

type Source = 'microphone' | 'file' | 'meeting'

const SOURCES: [Source, string][] = [
  ['microphone', 'От микрофона'],
  ['file', 'От файл'],
  ['meeting', 'От заседание'],
]
const MAX_RECORDING_S = 30

/** Записва пробата; force — въпреки съмнението чий е гласът. */
type Submit = (force: boolean) => Promise<Voice[]>

/** Гласовите проби на организацията: нова от микрофон, файл или заседание, и списък със старите. */
export function VoicesPanel({ org, initialName, onChange, onClose }: {
  org: Organization
  initialName: string
  onChange: (names: string[]) => void
  onClose: () => void
}) {
  const [voices, setVoices] = useState<Voice[] | null>(null)
  const [name, setName] = useState(initialName)
  const [source, setSource] = useState<Source>('microphone')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [doubt, setDoubt] = useState<{ text: string; submit: Submit } | null>(null)
  const [done, setDone] = useState<string | null>(null)
  // Нов ключ след запис изчиства избраното.
  const [round, setRound] = useState(0)

  useEffect(() => {
    api.voices(org.slug).then(setVoices, (e: Error) => setError(e.message))
  }, [org.slug])

  const update = (all: Voice[]) => {
    setVoices(all)
    onChange(all.map((v) => v.name))
  }
  const reset = () => {
    setError(null)
    setDoubt(null)
    setDone(null)
  }

  const save = async (submit: Submit, force = false) => {
    reset()
    setBusy(true)
    try {
      update(await submit(force))
      setDone(`Записана е проба на ${name.trim()}.`)
      setName('')
      setRound((n) => n + 1)
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) setDoubt({ text: e.message, submit })
      else setError((e as Error).message)
    } finally {
      setBusy(false)
    }
  }

  const remove = async (voice: Voice, id: string) => {
    if (!window.confirm(`Да изтрия ли тази проба на ${voice.name}?`)) return
    reset()
    try {
      update(await api.deleteVoice(org.slug, id))
    } catch (e) {
      setError((e as Error).message)
    }
  }

  const upload = (recording: Blob, filename: string, label: string): Submit => (force) => {
    const form = new FormData()
    form.set('name', name)
    form.set('recording', recording, filename)
    form.set('source', label)
    form.set('force', String(force))
    return api.addVoice(org.slug, form)
  }

  const ready = name.trim() !== '' && !busy
  const listId = `voices-${org.slug}`
  return (
    <div className="samples">
      <div className="page-head">
        <h3>Гласови проби</h3>
        <button onClick={onClose} disabled={busy}>Затвори</button>
      </div>
      <p className="muted small">
        По пробите се разпознава кой говори в следващите заседания. Пази се само отпечатъкът на гласа, не и записът от
        микрофона или файла. Това са биометрични данни — нужно е съгласието на човека.
      </p>
      <label className="field">
        <span>Чий е гласът</span>
        <input list={listId} value={name} disabled={busy} placeholder="Име и фамилия"
          onChange={(e) => { setName(e.target.value); setDoubt(null) }} />
        <datalist id={listId}>{org.members.map((m) => <option key={m} value={m} />)}</datalist>
      </label>
      {name.trim() && !org.members.includes(name.trim()) && (
        <p className="muted small">Няма член с точно това име — пробата ще се запази като на друг участник.</p>
      )}

      <div className="tabs">
        {SOURCES.map(([key, label]) => (
          <button key={key} className={source === key ? 'active' : ''} disabled={busy}
            onClick={() => { setSource(key); reset() }}>{label}</button>
        ))}
      </div>
      <div key={round}>
        {source === 'microphone' && (
          <Microphone ready={ready} onChange={reset}
            onSave={(blob, filename) => save(upload(blob, filename, `микрофон, ${new Date().toLocaleDateString('bg-BG')}`))} />
        )}
        {source === 'file' && <FileSample ready={ready} onChange={reset} onSave={(f) => save(upload(f, f.name, f.name))} />}
        {source === 'meeting' && (
          <MeetingSample org={org} ready={ready} onName={(n) => { setName(n); reset() }} onChange={reset}
            onSave={(meeting_id, spans) => save((force) => api.addVoiceFromMeeting(org.slug, { name, meeting_id, spans, force }))} />
        )}
      </div>

      {busy && <p className="muted">Обработва гласа — до половин минута…</p>}
      {error && <p className="error">{error}</p>}
      {doubt && (
        <div className="error">
          <p>{doubt.text} Пробата не е записана. Преслушайте я и проверете името.</p>
          <button onClick={() => save(doubt.submit, true)} disabled={!ready}>Запиши въпреки това</button>
        </div>
      )}
      {done && <p className="saved">{done}</p>}

      {voices !== null && voices.length > 0 && (
        <details>
          <summary>Записани проби ({voices.reduce((n, v) => n + v.samples.length, 0)})</summary>
          <ul className="sample-list">
            {voices.flatMap((v) => v.samples.map((s) => (
              <li key={s.id}>
                <strong>{v.name}</strong>
                <span className="muted small">{Math.round(s.seconds)} s · {s.source}</span>
                <button className="small" disabled={busy} onClick={() => remove(v, s.id)}>Изтрий</button>
              </li>
            )))}
          </ul>
        </details>
      )}
    </div>
  )
}

function Microphone({ ready, onSave, onChange }: {
  ready: boolean
  onSave: (recording: Blob, filename: string) => void
  onChange: () => void
}) {
  const [state, setState] = useState<'idle' | 'asking' | 'recording'>('idle')
  const [seconds, setSeconds] = useState(0)
  const [recording, setRecording] = useState<{ blob: Blob; url: string } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const recorder = useRef<MediaRecorder | null>(null)
  const mounted = useRef(true)

  // При затваряне на панела микрофонът се освобождава.
  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      recorder.current?.stream.getTracks().forEach((t) => t.stop())
    }
  }, [])
  useEffect(() => () => { if (recording) URL.revokeObjectURL(recording.url) }, [recording])
  useEffect(() => {
    if (state !== 'recording') return
    const started = Date.now()
    const timer = setInterval(() => {
      const passed = (Date.now() - started) / 1000
      setSeconds(passed)
      if (passed >= MAX_RECORDING_S && recorder.current?.state === 'recording') recorder.current.stop()
    }, 200)
    return () => clearInterval(timer)
  }, [state])

  const start = async () => {
    onChange()
    setError(null)
    setRecording(null)
    setSeconds(0)
    if (!navigator.mediaDevices?.getUserMedia) {
      setError('Браузърът не дава достъп до микрофон на този адрес. Отворете приложението през http://localhost:5173.')
      return
    }
    setState('asking')
    try {
      // Без обработка на звука: шумопотискането променя гласа.
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false },
      })
      if (!mounted.current) {
        stream.getTracks().forEach((t) => t.stop())
        return
      }
      const chunks: Blob[] = []
      const current = new MediaRecorder(stream)
      recorder.current = current
      current.ondataavailable = (e) => chunks.push(e.data)
      current.onstop = () => {
        stream.getTracks().forEach((t) => t.stop())
        if (!mounted.current) return
        const blob = new Blob(chunks, { type: current.mimeType })
        setRecording({ blob, url: URL.createObjectURL(blob) })
        setState('idle')
      }
      current.start()
      setState('recording')
    } catch (e) {
      if (!mounted.current) return
      setState('idle')
      const kind = (e as DOMException).name
      setError(
        kind === 'NotAllowedError' ? 'Достъпът до микрофона е отказан. Разрешете го от иконата до адреса и опитайте пак.'
          : kind === 'NotFoundError' ? 'Не е намерен микрофон.'
            : `Микрофонът не може да се включи: ${(e as Error).message}`,
      )
    }
  }

  return (
    <>
      <p className="muted small">
        Човекът говори 15–20 секунди с обичайния си глас, например: „Казвам се…, адвокат съм от… Днес ще кажа няколко думи
        за работата на съвета…“ Записът спира сам на {MAX_RECORDING_S} секунди.
      </p>
      <div className="sample-row">
        {state === 'recording'
          ? <button className="primary" onClick={() => recorder.current?.stop()}>■ Спри ({Math.floor(seconds)} s)</button>
          : <button onClick={start} disabled={state === 'asking'}>
              {state === 'asking' ? 'Разрешете микрофона…' : recording ? '● Запиши отново' : '● Започни запис'}
            </button>}
        {recording && <audio controls src={recording.url} />}
        {recording && (
          <button className="primary" disabled={!ready}
            onClick={() => onSave(recording.blob, recording.blob.type.includes('mp4') ? 'запис.mp4' : 'запис.webm')}>
            Запази пробата
          </button>
        )}
      </div>
      {error && <p className="error">{error}</p>}
    </>
  )
}

function FileSample({ ready, onSave, onChange }: { ready: boolean; onSave: (file: File) => void; onChange: () => void }) {
  const [file, setFile] = useState<{ file: File; url: string } | null>(null)
  useEffect(() => () => { if (file) URL.revokeObjectURL(file.url) }, [file])
  return (
    <>
      <p className="muted small">
        Аудио или видео, в което говори само този човек. Нужни са поне 8 секунди реч, най-добре 15–20; ползва се първата минута реч.
      </p>
      <div className="sample-row">
        <input type="file" accept="audio/*,video/*" aria-label="Файл с гласа" onChange={(e) => {
          const chosen = e.target.files?.[0]
          setFile(chosen ? { file: chosen, url: URL.createObjectURL(chosen) } : null)
          onChange()
        }} />
        {file && <audio controls src={file.url} />}
        {file && <button className="primary" disabled={!ready} onClick={() => onSave(file.file)}>Запази пробата</button>}
      </div>
    </>
  )
}

function MeetingSample({ org, ready, onName, onSave, onChange }: {
  org: Organization
  ready: boolean
  onName: (name: string) => void
  onSave: (meetingId: number, spans: [number, number][]) => void
  onChange: () => void
}) {
  const [meetings, setMeetings] = useState<Meeting[] | null>(null)
  const [meetingId, setMeetingId] = useState<number | null>(null)
  const [speakers, setSpeakers] = useState<MeetingSpeaker[] | null>(null)
  const [speaker, setSpeaker] = useState<string | null>(null)
  const [chosen, setChosen] = useState<Piece[]>([])
  const [playing, setPlaying] = useState<Piece | null>(null)
  const [error, setError] = useState<string | null>(null)
  const media = useRef<HTMLVideoElement>(null)

  useEffect(() => {
    api.meetings().then((all) => {
      const own = all.filter((m) => m.organization === org.slug)
      setMeetings(own)
      if (own.length === 1) setMeetingId(own[0].id)
    }, (e: Error) => setError(e.message))
  }, [org.slug])

  useEffect(() => {
    if (meetingId === null) return
    let current = true
    api.speakers(meetingId).then((s) => current && setSpeakers(s), (e: Error) => current && setError(e.message))
    return () => { current = false }
  }, [meetingId])

  const play = (piece: Piece) => {
    const el = media.current
    if (!el) return
    if (playing === piece) {
      el.pause()
      setPlaying(null)
      return
    }
    el.currentTime = piece.start
    setPlaying(piece)
    void el.play().catch(() => setPlaying(null))
  }
  const playButton = (piece: Piece) => (
    <button className="time" onClick={() => play(piece)} title="Чуй откъса">
      {playing === piece ? '■' : '▶'} {formatTime(piece.start)}
    </button>
  )

  const choose = (s: MeetingSpeaker) => {
    setSpeaker(s.speaker)
    setChosen([])
    onChange()
    onName(isUnknownVoice(s.speaker) ? '' : s.speaker)
  }

  const current = speakers?.find((s) => s.speaker === speaker)
  const total = chosen.reduce((n, p) => n + p.end - p.start, 0)
  if (meetings?.length === 0) return <p className="muted">Организацията още няма заседания.</p>
  return (
    <>
      <div className="sample-row">
        <select aria-label="Заседание" value={meetingId ?? ''} onChange={(e) => {
          setMeetingId(Number(e.target.value))
          setSpeakers(null)
          setSpeaker(null)
          setChosen([])
          setPlaying(null)
          setError(null)
          onChange()
        }}>
          <option value="" disabled>Изберете заседание</option>
          {meetings?.map((m) => <option key={m.id} value={m.id}>Заседание от {m.date}</option>)}
        </select>
        {speakers && (
          <select aria-label="Говорител" value={speaker ?? ''}
            onChange={(e) => { const s = speakers.find((x) => x.speaker === e.target.value); if (s) choose(s) }}>
            <option value="" disabled>Изберете говорител</option>
            {speakers.map((s) => (
              <option key={s.speaker} value={s.speaker} disabled={s.pieces.length === 0}>
                {s.speaker} — {s.pieces.length ? formatTime(s.seconds) : 'няма годен откъс'}
                {s.suggestion ? ` — ${s.suggestion.votes > 1 ? 'вероятно' : 'може би'} ${s.suggestion.name}` : ''}
              </option>
            ))}
          </select>
        )}
      </div>
      {error && <p className="error">{error}</p>}
      {meetingId !== null && (
        <video ref={media} src={recordingUrl(meetingId)} preload="metadata" hidden
          onTimeUpdate={(e) => {
            if (playing && e.currentTarget.currentTime >= playing.end) {
              e.currentTarget.pause()
              setPlaying(null)
            }
          }} />
      )}
      {current?.suggestion && (
        <div className="suggestion">
          <p>
            По разговора това {current.suggestion.votes > 1 ? 'вероятно е' : 'може би е'} <strong>{current.suggestion.name}</strong>
            {current.suggestion.votes === 1 ? ' (само едно място — проверете внимателно).' : ` (${current.suggestion.votes} места).`}{' '}
            <button className="small" onClick={() => onName(current.suggestion!.name)}>Използвай името</button>
          </p>
          {current.suggestion.quotes.map((q) => <p key={q.start} className="small">{playButton(q)} {q.text}</p>)}
        </div>
      )}
      {current && (
        <>
          <p className="muted small">Чуйте и отметнете откъси, в които говори само този човек — общо поне 8 секунди, най-добре 15–20.</p>
          <ul className="sample-list">
            {current.pieces.map((p) => (
              <li key={p.start}>
                <input type="checkbox" checked={chosen.includes(p)} aria-label={`Откъс ${formatTime(p.start)}`}
                  onChange={(e) => { setChosen(e.target.checked ? [...chosen, p] : chosen.filter((x) => x !== p)); onChange() }} />
                {playButton(p)}
                <span className="small">{Math.round(p.end - p.start)} s · {p.text}</span>
              </li>
            ))}
          </ul>
          <button className="primary" disabled={!ready || total < 8}
            onClick={() => meetingId !== null && onSave(meetingId, chosen.map((p) => [p.start, p.end]))}>
            Запази пробата ({Math.round(total)} s)
          </button>
        </>
      )}
    </>
  )
}
