import { useEffect, useState } from 'react'
import { MeetingList } from './MeetingList'
import { MeetingPage } from './MeetingPage'
import { OrganizationsPage } from './OrganizationsPage'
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

export default function App() {
  const hash = useHash()
  const match = hash.match(/^#\/meetings\/(\d+)/)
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
      {match ? <MeetingPage key={match[1]} id={Number(match[1])} />
        : hash.startsWith('#/settings') ? <SettingsPage />
          : hash.startsWith('#/organizations') ? <OrganizationsPage key={hash} startNew={hash.endsWith('/new')} />
            : <MeetingList />}
    </div>
  )
}
