import { useState } from 'react'
import { api, type Trace } from './api'
import { AttendanceField, type Attendance } from './AttendanceField'
import { formatTime } from './time'

/** Какво предлага записът; null — няма следа и решава секретарят. */
const suggested = (t: Trace) =>
  t.statements > 0 || t.present.length > 0 ? 'присъства' : t.absent.length > 0 ? 'отсъства' : null

/** Присъствието, ако не е въведено при качването. Записът само предлага, секретарят потвърждава. */
export function FillAttendance({ meetingId, members, onSeek, onFill }: {
  meetingId: number
  members: string[]
  onSeek: (seconds: number) => void
  onFill: (present: string[], absent: string[]) => void
}) {
  const [value, setValue] = useState<Attendance>({})
  const [traces, setTraces] = useState<Trace[] | null>(null)
  const [guests, setGuests] = useState<string[]>([])
  const [error, setError] = useState('')

  // Без въведени членове се отбелязват тези, които говорят.
  const speakers = (traces ?? []).filter((t) => !t.member).map((t) => t.name)
  const people = members.length ? members : speakers
  const others = members.length ? speakers : []
  const marked = (state: string) => people.filter((m) => value[m] === state)
  const [present, absent] = [marked('присъства'), marked('отсъства')]

  const suggest = async () => {
    setError('')
    try {
      const found = await api.attendance(meetingId)
      setTraces(found)
      setValue((now) => {
        const next = { ...now }
        for (const t of found) {
          const state = suggested(t)
          if (state && !next[t.name]) next[t.name] = state
        }
        return next
      })
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  const moment = (time: number) => (
    <button type="button" className="time inline" onClick={() => onSeek(time)}>{formatTime(time)}</button>
  )
  const note = (name: string) => {
    const t = traces?.find((x) => x.name === name)
    if (!t) return null
    if (!suggested(t)) return 'няма следа в записа'
    return (
      <>
        {t.statements > 0 && <div>говори: {t.statements}, за първи път в {moment(t.first ?? 0)}</div>}
        {t.present.map((q) => <div key={q.time}>изброен сред присъстващите {moment(q.time)}: „{q.text}“</div>)}
        {t.absent.map((q) => <div key={q.time}><strong>казано е, че отсъства</strong> {moment(q.time)}: „{q.text}“</div>)}
      </>
    )
  }

  return (
    <details className="fill-attendance">
      <summary>Отбележи присъствието</summary>
      <p>
        <button type="button" onClick={() => void suggest()}>Предложи от записа</button>{' '}
        <span className="muted small">По това кой говори и кого изброява председателят. Проверете преди да попълните.</span>
      </p>
      {error && <p className="error">{error}</p>}
      {people.length > 0 && (
        <AttendanceField members={people} value={value} onChange={setValue} note={traces ? note : undefined} />
      )}
      {!members.length && (
        <p className="muted small">
          Организацията няма въведени членове, затова се предлагат само хората, които говорят. Който е мълчал, липсва.
        </p>
      )}
      {others.length > 0 && (
        <fieldset className="attendance">
          <legend>Говорят, но не са членове <span className="hint">— отметнете, ако трябва да са сред присъстващите</span></legend>
          {others.map((name) => (
            <label key={name} className="check">
              <input type="checkbox" checked={guests.includes(name)}
                onChange={(e) => setGuests((g) => (e.target.checked ? [...g, name] : g.filter((n) => n !== name)))} />
              {name}
            </label>
          ))}
        </fieldset>
      )}
      <button className="primary" disabled={present.length + absent.length < people.length || present.length === 0}
        onClick={() => onFill([...present, ...others.filter((n) => guests.includes(n))], absent)}>
        Попълни в протокола
      </button>
    </details>
  )
}
