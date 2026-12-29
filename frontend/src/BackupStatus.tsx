import { RestoreDialog } from './RestoreDialog'
import { useEffect, useState } from 'react'
import { api, type Backup } from './api'

const when = (iso: string) => new Date(iso).toLocaleString('bg-BG', { dateStyle: 'short', timeStyle: 'short' })

/** Кога са последните копия, с бутон за ново. */
export function BackupStatus() {
  const [state, setState] = useState<Backup | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [restoring, setRestoring] = useState(false)
  const running = state?.running ?? false

  useEffect(() => {
    const load = () => api.backup().then(setState, (e: Error) => setError(e.message))
    void load()
    if (!running) return
    const timer = setInterval(load, 1500)
    return () => clearInterval(timer)
  }, [running])

  const start = async (newDisk: boolean) => {
    setError(null)
    try {
      setState(await api.makeBackup(newDisk))
    } catch (e) {
      setError((e as Error).message)
    }
  }

  if (!state) return error ? <p className="error">{error}</p> : null
  const unchanged = state.local_at && state.local_checked_at
    && new Date(state.local_checked_at).getTime() - new Date(state.local_at).getTime() > 60_000
  return (
    <div className="backup">
      <p>
        На този компютър:{' '}
        {state.local_at
          ? <>{when(state.local_at)}{unchanged && ` — без промени до ${when(state.local_checked_at!)}`}{' '}
            <span className="muted small">({state.count === 1 ? '1 копие' : `${state.count} копия`} в {state.local_dir})</span></>
          : 'още няма копие'}
      </p>
      {state.local_error && <p className="error">{state.local_error}</p>}
      {state.second_dir && (
        <p>Във втората папка: {state.second_at ? when(state.second_at) : 'още няма копие'}</p>
      )}
      {state.second_error && !running && <p className="error">{state.second_error}</p>}
      {error && <p className="error">{error}</p>}
      <div className="settings-check">
        <button type="button" disabled={running} onClick={() => void start(false)}>
          {running ? 'Копиране…' : 'Направи копие сега'}
        </button>
        <button type="button" disabled={running} onClick={() => setRestoring(true)}>Възстанови от копие…</button>
        {state.second_new && !running && (
          <button type="button" onClick={() => void start(true)}>Дискът е нов — започни копия на него</button>
        )}
        {running && state.progress && <span className="muted small">{state.progress}</span>}
      </div>
      {restoring && <RestoreDialog onClose={() => setRestoring(false)} />}
    </div>
  )
}
