import { useEffect, useRef, useState } from 'react'
import { api, type Meeting, type SpeakerChange, type SpeakerChanges } from './api'
import { formatTime } from './time'

// На ВАдвС 26.11.2026 верните предложения бяха от 65 % нагоре, а човек без проба излезе като друг с 51–52 %.
const WEAK = 0.6

const key = (c: SpeakerChange) => `${c.начало}|${c.сега}`

/** Говорителите наново по гласовите проби: сравнение, после избор кои предложения да важат. */
export function SpeakersDialog({ meeting, unsaved, playing, onPlay, onClose, onStarted, onApplied }: {
  meeting: Meeting
  unsaved: boolean
  /** Началото на изказването, което се слуша. */
  playing: number | null
  onPlay: (change: SpeakerChange | null) => void
  onClose: () => void
  onStarted: () => void
  onApplied: (meeting: Meeting) => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [found, setFound] = useState<SpeakerChanges | null>(null)
  const [chosen, setChosen] = useState<Set<string>>(new Set())
  const [sending, setSending] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    dialog.current?.showModal()
    api.speakerChanges(meeting.id).then(setFound, (e: Error) => setError(e.message))
  }, [meeting.id])

  const run = async (action: () => Promise<void>) => {
    setSending(true)
    setError(null)
    try {
      await action()
    } catch (e) {
      setError((e as Error).message)
      setSending(false)
    }
  }
  const toggle = (c: SpeakerChange) => {
    const next = new Set(chosen)
    if (!next.delete(key(c))) next.add(key(c))
    setChosen(next)
  }
  const changes = found?.changes ?? []
  const all = changes.length > 0 && chosen.size === changes.length

  return (
    <dialog ref={dialog} className="card dialog wide" onClose={onClose}>
      <h2>Говорители</h2>
      {!found ? (
        !error && <p className="muted">Зареждане…</p>
      ) : (
        <>
          {!found.ready ? (
            <p>
              Гласът във всяко изказване се сравнява с гласовите проби на организацията. Речта не се разпознава наново и нищо не се
              сменя само — после избирате кои предложения да важат.
            </p>
          ) : changes.length === 0 ? (
            <p>Няма предложения: където гласът се познава сигурно, името е същото.</p>
          ) : (
            <>
              <p>Гласът в тези изказвания прилича на друг човек. Чуйте ги и отбележете верните.</p>
              <label className="check">
                <input type="checkbox" checked={all} onChange={() => setChosen(all ? new Set() : new Set(changes.map(key)))} />
                Всички ({changes.length})
              </label>
              <ul className="speaker-changes">
                {changes.map((c) => (
                  <li key={key(c)}>
                    <label className="check">
                      <input type="checkbox" checked={chosen.has(key(c))} onChange={() => toggle(c)} />
                      <span>{c.сега} → <strong>{c.предложено}</strong></span>
                    </label>
                    <button type="button" className="small" onClick={() => onPlay(playing === c.начало ? null : c)}
                      title={playing === c.начало ? 'Спри' : 'Чуй изказването'}>
                      {playing === c.начало ? '■' : '▶'} {formatTime(c.начало)}
                    </button>
                    <span className="muted small">прилика {Math.round(c.прилика * 100)} %{c.прилика < WEAK && ' — слаба, може да е човек без проба'}</span>
                    <p className="muted small">{c.текст}</p>
                    {found.without_voice.includes(c.сега) && (
                      <p className="small">{c.сега} няма гласова проба, затова сегашното име не може да се провери по гласа.</p>
                    )}
                    {c.гласове.length > 0 && (
                      <p className="small">Чуват се няколко души: {c.гласове.join(', ')}. Името ще важи за цялото изказване — чуйте го и ако е така, първо го разделете: в транскрипта с ✎ и „Раздели тук“, в протокола с „раздели“.</p>
                    )}
                  </li>
                ))}
              </ul>
              <p className="hint small">
                Имената се сменят в транскрипта и в нова редакция на протокола; текстът не се променя, а сегашната версия остава в
                историята.
              </p>
            </>
          )}
          {found.without_voice.length > 0 && (
            <p className="hint small">
              Без гласова проба: {found.without_voice.join(', ')}. Те не могат да бъдат познати, а гласът им може да бъде взет за
              чужд — затова първо добавете проби от страницата „Организации“; стават и от това заседание.
            </p>
          )}
        </>
      )}
      {unsaved && <p className="hint small">Първо запазете промените.</p>}
      {error && <p className="error">{error}</p>}
      <div className="dialog-actions">
        <button onClick={() => dialog.current?.close()}>{changes.length ? 'Отказ' : 'Затвори'}</button>
        <button className={changes.length ? undefined : 'primary'} disabled={sending || unsaved || !found}
          onClick={() => run(async () => {
            await api.identifySpeakers(meeting.id)
            onStarted()
          })}>
          {found?.ready ? 'Сравни отново' : 'Сравни гласовете'}
        </button>
        {changes.length > 0 && (
          <button className="primary" disabled={sending || unsaved || chosen.size === 0}
            onClick={() => run(async () => onApplied(await api.applySpeakers(
              meeting.id, changes.filter((c) => chosen.has(key(c))).map(({ начало, сега, предложено }) => ({ начало, сега, предложено })))))}>
            Смени избраните ({chosen.size})
          </button>
        )}
      </div>
    </dialog>
  )
}
