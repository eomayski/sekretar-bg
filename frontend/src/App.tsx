import { useEffect, useState } from 'react'
import { MeetingList } from './MeetingList'
import { MeetingPage } from './MeetingPage'
import { SettingsPage } from './SettingsPage'

// Навигация през адреса: #/ — списък, #/meetings/5 — заседание, #/settings — настройки.
function useHash(): string {
  const [hash, setHash] = useState(window.location.hash)
  useEffect(() => {
    const onChange = () => setHash(window.location.hash)
    window.addEventListener('hashchange', onChange)
    return () => window.removeEventListener('hashchange', onChange)
  }, [])
  return hash
}

export default function App() {
  const hash = useHash()
  const match = hash.match(/^#\/meetings\/(\d+)/)
  return (
    <div className="app">
      <header className="topbar">
        <a href="#/" className="brand">Секретар</a>
        <span className="subtitle">чернови на протоколи от заседания</span>
        <a href="#/settings" className="settings-link">Настройки</a>
      </header>
      {match ? <MeetingPage key={match[1]} id={Number(match[1])} />
        : hash.startsWith('#/settings') ? <SettingsPage /> : <MeetingList />}
    </div>
  )
}
