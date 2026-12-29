import { useState } from 'react'
import { api, ApiError, type BackupCopy, type Health, type Problem } from './api'
import { CopyChooser } from './CopyChooser'

const pause = (ms: number) => new Promise((resolve) => setTimeout(resolve, ms))

/** Чака новото пускане на API-то; false — не се е върнало за минута. */
async function restarted(instance: string): Promise<boolean> {
  for (let i = 0; i < 60; i++) {
    await pause(1000)
    try {
      if ((await api.health()).instance !== instance) return true
    } catch {
      // още не е тръгнало
    }
  }
  return false
}

/** Режим за възстановяване: проблемът с базата и действията, които имат смисъл за него. */
export function RecoveryPage({ problem, health, onBack }: {
  problem: Problem
  health: Health
  /** Към екрана отдолу — при проблем по време на работа. */
  onBack?: () => void
}) {
  const [copy, setCopy] = useState<BackupCopy | null>(null)
  const [word, setWord] = useState('')
  const [working, setWorking] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [interrupts, setInterrupts] = useState(false)
  const [done, setDone] = useState<string | null>(null)

  const act = async (label: string, action: () => Promise<{ restarting: boolean; missing_recordings: string[] }>) => {
    setWorking(label)
    setError(null)
    try {
      const result = await action()
      const missing = result.missing_recordings.length
        ? ` Липсват записи: ${result.missing_recordings.join(', ')}.` : ''
      if (!result.restarting) {
        setDone(`Готово.${missing} Спрете приложението с Ctrl+C в прозореца му и го пуснете пак.`)
      } else {
        setWorking('Рестартиране…')
        if (!await restarted(health.instance)) {
          setError('Приложението не се върна. Вижте съобщенията в прозореца, от който е пуснато.')
        } else if (missing) {
          setDone(`Готово.${missing}`)
        } else {
          window.location.reload()
          return
        }
      }
    } catch (e) {
      setInterrupts(e instanceof ApiError && e.status === 423)
      setError((e as Error).message)
    }
    setWorking(null)
  }

  if (done) {
    return (
      <main className="page recovery">
        <section className="card">
          <p>{done}</p>
          <button className="primary" onClick={() => window.location.reload()}>Към приложението</button>
        </section>
      </main>
    )
  }

  const section = {
    рестарт: (
      <section className="card" key="рестарт">
        <h2>Рестартиране на приложението</h2>
        {onBack && (
          <p>
            Незапазеното се губи. Ако имате такова, първо се върнете към екрана и копирайте текста на друго място.
          </p>
        )}
        {health.can_restart ? (
          <button className={problem.actions[0] === 'рестарт' ? 'primary' : ''} disabled={working !== null}
            onClick={() => void act('Рестартиране…', () => api.restart(interrupts))}>
            {interrupts ? 'Рестартирай въпреки това' : 'Рестартирай'}
          </button>
        ) : <p>Спрете приложението с Ctrl+C в прозореца му и го пуснете пак.</p>}
      </section>
    ),
    копие: (
      <section className="card" key="копие">
        <h2>Възстановяване от резервно копие</h2>
        <CopyChooser showNow={false} disabled={working !== null} onReady={setCopy} />
        <p className="muted small">
          Промените след копието няма да ги има. Сегашният файл се запазва отделно в папката с копията.
          Записите от втората папка може да се копират няколко минути.
        </p>
        <button className={problem.actions[0] === 'копие' ? 'primary' : ''} disabled={!copy || working !== null}
          onClick={() => copy && void act('Възстановяване…', () => api.recoverFromCopy(copy))}>
          Възстанови
        </button>
      </section>
    ),
    нулиране: (
      <details className="card" key="нулиране">
        <summary>Няма подходящо копие — започни с празна база</summary>
        <p>
          Няма да има организации, заседания, транскрипти и протоколи. Записите и гласовите проби остават на диска, а
          сегашният файл на базата се запазва отделно.
        </p>
        <label className="field">
          <span className="field-label">За потвърждение напишете „нулирай“</span>
          <input value={word} onChange={(e) => setWord(e.target.value)} />
        </label>
        <button disabled={word.trim().toLowerCase() !== 'нулирай' || working !== null}
          onClick={() => void act('Нулиране…', api.resetDatabase)}>
          Нулирай базата
        </button>
      </details>
    ),
  }

  return (
    <main className="page recovery">
      <div className="page-head">
        <h1>Проблем с базата данни</h1>
        {onBack && <button disabled={working !== null} onClick={onBack}>Назад към екрана</button>}
      </div>
      <section className="card">
        <p>{problem.text}</p>
        {problem.details && (
          <details><summary className="muted small">Техническо съобщение</summary><code>{problem.details}</code></details>
        )}
      </section>
      {working && <p className="working">{working}</p>}
      {error && <p className="error">{error}</p>}
      {problem.actions.map((action) => section[action])}
    </main>
  )
}
