import { useEffect, useState } from 'react'
import { api, type BackupCopy, type CopyMeeting } from './api'

const when = (iso: string) => new Date(iso).toLocaleString('bg-BG', { dateStyle: 'short', timeStyle: 'short' })
const PLACE = { local: 'този компютър', second: 'втората папка' }

const state = (m: CopyMeeting['now']) =>
  !m ? 'няма го' : m.version === null ? 'без протокол'
    : `${m.approved ? 'одобрен, ' : ''}версия ${m.version}${m.saved_at ? ` от ${when(m.saved_at)}` : ''}`

const same = (m: CopyMeeting) => m.copy && m.now && m.copy.version === m.now.version && m.copy.saved_at === m.now.saved_at
  && m.copy.approved === m.now.approved

/** Избор на копие и какво има в него. Копието е за връщане, след като е прочетено без грешка. */
export function CopyChooser({ showNow, disabled, onReady }: {
  /** Сравнява със сегашната база; при повредена няма с какво. */
  showNow: boolean
  disabled: boolean
  onReady: (copy: BackupCopy | null) => void
}) {
  const [copies, setCopies] = useState<BackupCopy[] | null>(null)
  const [chosen, setChosen] = useState<BackupCopy | null>(null)
  const [meetings, setMeetings] = useState<CopyMeeting[] | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    api.copies().then(setCopies, (e: Error) => setError(e.message))
  }, [])

  useEffect(() => {
    if (!chosen) return
    let current = true
    api.compareCopy(chosen).then(
      (rows) => {
        if (!current) return
        setMeetings(rows)
        onReady(chosen)
      },
      (e: Error) => { if (current) setError(e.message) },
    )
    return () => { current = false }
  }, [chosen, onReady])

  const choose = (copy: BackupCopy | null) => {
    setError(null)
    setMeetings(null)
    onReady(null)
    setChosen(copy)
  }

  const lost = showNow ? meetings?.filter((m) => m.now && !m.copy).length ?? 0 : 0
  const reopened = showNow ? meetings?.filter((m) => m.now?.approved && !m.copy?.approved).length ?? 0 : 0
  return (
    <>
      {copies?.length === 0 && <p>Няма копия.</p>}
      {copies && copies.length > 0 && (
        <label className="field">
          <span className="field-label">Копие</span>
          <select value={chosen ? `${chosen.place}/${chosen.name}` : ''} disabled={disabled}
            onChange={(e) => choose(copies.find((c) => `${c.place}/${c.name}` === e.target.value) ?? null)}>
            <option value="">изберете…</option>
            {copies.map((c) => (
              <option key={`${c.place}/${c.name}`} value={`${c.place}/${c.name}`}>{when(c.at)} — {PLACE[c.place]}</option>
            ))}
          </select>
        </label>
      )}
      {chosen && !meetings && !error && <p className="muted">Проверка на копието…</p>}
      {meetings?.length === 0 && <p>В копието няма заседания.</p>}
      {meetings && meetings.length > 0 && (
        <table className="compare">
          <thead><tr><th>Заседание</th><th>В копието</th>{showNow && <th>Сега</th>}</tr></thead>
          <tbody>
            {meetings.map((m, i) => (
              <tr key={i} className={showNow && same(m) ? 'muted' : ''}>
                <td>{m.date} · {m.organization}</td>
                <td>{state(m.copy)}</td>
                {showNow && <td>{same(m) ? 'същото' : state(m.now)}</td>}
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {lost > 0 && <p className="error">Заседания, които ще изчезнат от списъка: {lost}.</p>}
      {reopened > 0 && <p className="error">Одобрени протоколи, които вече няма да са одобрени: {reopened}.</p>}
      {error && <p className="error">{error}</p>}
    </>
  )
}
