import { useCallback, useEffect, useState } from 'react'
import { activeJob, api, isBusy, type Meeting } from './api'
import { JobProgress } from './JobProgress'
import { NewMeetingForm } from './NewMeetingForm'
import { StatusBadge } from './StatusBadge'

export function MeetingList() {
  const [meetings, setMeetings] = useState<Meeting[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [creating, setCreating] = useState(false)

  const load = useCallback(() => {
    api.meetings().then(setMeetings, (e: Error) => setError(e.message))
  }, [])

  useEffect(load, [load])

  // Докато работникът пише, състоянието се опреснява само.
  const busy = meetings?.some(isBusy) ?? false
  useEffect(() => {
    if (!busy) return
    const timer = setInterval(load, 5000)
    return () => clearInterval(timer)
  }, [busy, load])

  const retry = async (m: Meeting) => {
    const failed = [...m.jobs].reverse().find((j) => j.status === 'грешка')
    if (!failed) return
    try {
      await api.retry(failed.id)
      load()
    } catch (e) {
      setError((e as Error).message)
    }
  }

  return (
    <main className="page">
      <div className="page-head">
        <h1>Заседания</h1>
        <button className="primary" onClick={() => setCreating(!creating)}>
          {creating ? 'Затвори' : 'Ново заседание'}
        </button>
      </div>
      {error && <p className="error">{error}</p>}
      {creating && (
        <NewMeetingForm
          onCreated={(m) => {
            setCreating(false)
            window.location.hash = `#/meetings/${m.id}`
          }}
        />
      )}
      {meetings === null ? (
        <p className="muted">Зареждане…</p>
      ) : meetings.length === 0 ? (
        <p className="muted">Още няма заседания.</p>
      ) : (
        <table className="meetings">
          <thead>
            <tr>
              <th>Дата</th>
              <th>Организация</th>
              <th>Точки</th>
              <th>Състояние</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {meetings.map((m) => {
              const failed = [...m.jobs].reverse().find((j) => j.status === 'грешка')
              const job = activeJob(m)
              return (
                <tr key={m.id}>
                  <td>
                    <a href={`#/meetings/${m.id}`}>{m.date}</a>
                  </td>
                  <td>{m.organization_name}</td>
                  <td>{m.agenda.length || '—'}</td>
                  <td>
                    <StatusBadge status={m.status} />
                    {job && <JobProgress job={job} compact />}
                    {failed && m.status === 'грешка' && <div className="job-error">{failed.error}</div>}
                  </td>
                  <td className="actions">
                    {m.status === 'грешка' && failed && <button onClick={() => retry(m)}>Повтори</button>}
                    <a className="button" href={`#/meetings/${m.id}`}>Отвори</a>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      )}
    </main>
  )
}
