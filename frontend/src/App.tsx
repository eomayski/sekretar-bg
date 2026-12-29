import { useEffect, useState } from 'react'
import { api, ApiError, DATABASE_PROBLEM, type Health, type Problem } from './api'
import { MeetingList } from './MeetingList'
import { MeetingPage } from './MeetingPage'
import { OrganizationsPage } from './OrganizationsPage'
import { RecoveryPage } from './RecoveryPage'
import { SettingsPage } from './SettingsPage'

// Навигация през адреса: #/ — списък, #/meetings/5 — заседание, #/organizations и #/settings.
function useHash(): string {
  const [hash, setHash] = useState(window.location.hash)
  useEffect(() => {
    const onChange = () => setHash(window.location.hash)
    window.addEventListener('hashchange', onChange)
    return () => window.removeEventListener('hashchange', onChange)
  }, [])
  return hash
}

/** Състоянието на API-то; null — още не отговаря (страницата тръгва преди него). */
function useHealth() {
  const [health, setHealth] = useState<Health | null>(null)
  const [slow, setSlow] = useState(false)
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout>
    let stopped = false
    let tries = 0
    const ask = async () => {
      try {
        const answer = await api.health()
        if (!stopped) setHealth(answer)
      } catch (e) {
        if (stopped) return
        if (e instanceof ApiError && e.status === 404) { // API отпреди режима за възстановяване
          setHealth({ state: 'ok', instance: '', can_restart: false, problem: null })
          return
        }
        if (++tries === 20) setSlow(true)
        timer = setTimeout(ask, 1000)
      }
    }
    void ask()
    return () => {
      stopped = true
      clearTimeout(timer)
    }
  }, [])
  return { health, slow }
}

/** Проблем с базата по време на работа. */
function useProblem() {
  const [problem, setProblem] = useState<Problem | null>(null)
  useEffect(() => {
    const onProblem = (e: Event) => setProblem((e as CustomEvent<Problem>).detail)
    window.addEventListener(DATABASE_PROBLEM, onProblem)
    return () => window.removeEventListener(DATABASE_PROBLEM, onProblem)
  }, [])
  return problem
}

export default function App() {
  const hash = useHash()
  const { health, slow } = useHealth()
  const problem = useProblem()
  const [hidden, setHidden] = useState(false)
  const match = hash.match(/^#\/meetings\/(\d+)/)
  if (!health || health.problem) {
    return (
      <div className="app">
        <header className="topbar"><span className="brand">Секретар</span></header>
        {health?.problem ? <RecoveryPage problem={health.problem} health={health} /> : (
          <main className="page">
            <p className="muted">Приложението тръгва…</p>
            {slow && <p className="error">Още не отговаря. Вижте съобщенията в прозореца, от който е пуснато.</p>}
          </main>
        )}
      </div>
    )
  }
  return (
    <div className={match ? 'app whole' : 'app'}>
      <header className="topbar">
        <a href="#/" className="brand">Секретар</a>
        <span className="subtitle">чернови на протоколи от заседания</span>
        <nav className="topnav">
          <a href="#/organizations">Организации</a>
          <a href="#/settings">Настройки</a>
        </nav>
      </header>
      {/* Екранът отдолу остава, за да не се губи незапазеното. */}
      {problem && (hidden ? (
        <p className="error problem-bar">
          Проблем с базата данни — промените не се записват. <button onClick={() => setHidden(false)}>Какво да направя</button>
        </p>
      ) : (
        <div className="recovery-cover">
          <RecoveryPage problem={problem} health={health} onBack={() => setHidden(true)} />
        </div>
      ))}
      {match ? <MeetingPage key={match[1]} id={Number(match[1])} />
        : hash.startsWith('#/settings') ? <SettingsPage />
          : hash.startsWith('#/organizations') ? <OrganizationsPage key={hash} startNew={hash.endsWith('/new')} />
            : <MeetingList />}
    </div>
  )
}
