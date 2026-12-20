import { useEffect, useState } from 'react'
import { MeetingList } from './MeetingList'
import { MeetingPage } from './MeetingPage'

// Навигация през адреса: #/ — списък, #/meetings/5 — заседание.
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
      </header>
      {match ? <MeetingPage key={match[1]} id={Number(match[1])} /> : <MeetingList />}
    </div>
  )
}
