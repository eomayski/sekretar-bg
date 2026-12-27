import { useMemo, useState } from 'react'
import type { Протокол } from './api'
import { decisionId, decisionsInOrder, decisionTitle, pointId, statementId } from './protocol'
import { parseTime } from './time'

const START_WORDS = 14
const start = (text: string) => {
  const words = text.split(/\s+/)
  return words.slice(0, START_WORDS).join(' ') + (words.length > START_WORDS ? '…' : '')
}

interface Row {
  id: string
  at: number | null
  time: string
  speaker: string | null
  text: string
}

/** „◀ т. [3] от 10 ▶“: със стрелките или с написан номер (Enter). ``position`` е от 0; -1 — още никъде. */
function Stepper({ label, name, empty, total, position, title, onGo }: {
  label: string
  name: string
  empty: string
  total: number
  position: number
  title?: string
  onGo: (position: number) => void
}) {
  // Докато се пише, номерът е само тук; null — показва се текущата позиция.
  const [typed, setTyped] = useState<string | null>(null)
  if (!total) return <span className="muted small">{empty}</span>
  const current = Math.min(position, total - 1)
  const finish = () => {
    const number = Number(typed)
    setTyped(null)
    if (typed?.trim() && Number.isInteger(number) && number >= 1) onGo(Math.min(number, total) - 1)
  }
  return (
    <span className="nav-step" title={title}>
      <button onClick={() => onGo(current - 1)} disabled={current <= 0} aria-label={`Предишна позиция: ${name}`}>◀</button>
      <label>
        {label}
        <input
          value={typed ?? (current < 0 ? '' : String(current + 1))}
          inputMode="numeric"
          placeholder="–"
          aria-label={`Номер: ${name}`}
          onFocus={(e) => e.target.select()}
          onChange={(e) => setTyped(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') finish()
            if (e.key === 'Escape') setTyped(null)
          }}
          onBlur={() => typed !== null && finish()}
        />
        от {total}
      </label>
      <button onClick={() => onGo(current + 1)} disabled={current >= total - 1} aria-label={`Следваща позиция: ${name}`}>▶</button>
    </span>
  )
}

/** Лента за придвижване: точки и решения подред или по номер, и съдържание с филтър по говорител. */
export function ProtocolNav({ protocol, onGo }: { protocol: Протокол; onGo: (id: string) => void }) {
  const [open, setOpen] = useState(false)
  const [speaker, setSpeaker] = useState('')
  const [point, setPoint] = useState(0)
  const [decision, setDecision] = useState(-1)
  const points = protocol.точки
  const decisions = decisionsInOrder(protocol)
  const goToPoint = (i: number) => {
    setPoint(i)
    onGo(pointId(points[i].номер))
  }
  const goToDecision = (i: number) => {
    setDecision(i)
    setPoint(points.findIndex((т) => т.номер === decisions[i].номер))
    onGo(decisionId(decisions[i].номер, decisions[i].k))
  }
  // Избраното от съдържанието мести и броячите.
  const goTo = (id: string, номер: number) => {
    const i = decisions.findIndex((d) => decisionId(d.номер, d.k) === id)
    if (i >= 0) goToDecision(i)
    else {
      setPoint(points.findIndex((т) => т.номер === номер))
      onGo(id)
    }
  }
  return (
    <nav className="protocol-nav" aria-label="Навигация в протокола">
      <div className="nav-bar">
        <Stepper label="т." name="точка" empty="няма точки" total={points.length} position={point}
          title={points[point]?.заглавие} onGo={goToPoint} />
        <Stepper label="решение" name="решение" empty="няма решения" total={decisions.length} position={decision} onGo={goToDecision} />
        <span className="spacer" />
        <button aria-expanded={open} onClick={() => setOpen(!open)}>Съдържание {open ? '▴' : '▾'}</button>
      </div>
      {open && <Contents protocol={protocol} speaker={speaker} onSpeaker={setSpeaker} onGo={goTo} />}
    </nav>
  )
}

function Contents({ protocol, speaker, onSpeaker, onGo }: {
  protocol: Протокол
  speaker: string
  onSpeaker: (name: string) => void
  onGo: (id: string, номер: number) => void
}) {
  const speakers = useMemo(() => {
    const counts = new Map<string, number>()
    protocol.точки.forEach((т) => т.изказвания.forEach((и) => counts.set(и.говорител, (counts.get(и.говорител) ?? 0) + 1)))
    return [...counts].sort((a, b) => b[1] - a[1])
  }, [protocol])
  // „решения“ — само те; иначе изказванията на избрания с решенията между тях.
  const only = speaker === 'решения:'
  const points = useMemo(() => protocol.точки.map((т) => {
    const rows: Row[] = т.изказвания.flatMap((и, i) => (only || (speaker && и.говорител !== speaker) ? [] : [{
      id: statementId(т.номер, i), at: parseTime(и.час), time: и.час, speaker: и.говорител, text: start(и.резюме),
    }]))
    т.решения.forEach((реш, k) => {
      const at = реш.час ? parseTime(реш.час) : null
      const row = { id: decisionId(т.номер, k), at, time: реш.час ?? '', speaker: null, text: `${decisionTitle(реш, protocol.дата)} — ${start(реш.текст)}` }
      // Решението е след изказването, в което е прието.
      const next = at === null ? -1 : rows.findIndex((r) => r.at !== null && r.at > at)
      if (next < 0) rows.push(row)
      else rows.splice(next, 0, row)
    })
    return { т, rows }
  }), [protocol, speaker, only])
  return (
    <div className="contents">
      <select aria-label="Покажи" value={speaker} onChange={(e) => onSpeaker(e.target.value)}>
        <option value="">Всички изказвания и решения</option>
        <option value="решения:">Само решенията</option>
        {speakers.map(([name, n]) => <option key={name} value={name}>{name || 'без говорител'} ({n})</option>)}
      </select>
      <div className="contents-list">
        {points.map(({ т, rows }) => (
          <section key={т.номер}>
            <button className="contents-point" onClick={() => onGo(pointId(т.номер), т.номер)}>
              {т.номер}. {т.заглавие.replace(/^\d+\.\s*/, '')}
              <span className="muted small"> — {т.изказвания.length} изказвания, {т.решения.length} решения</span>
            </button>
            {rows.map((r) => (
              <button key={r.id} className={`contents-row${r.speaker === null ? ' is-decision' : ''}`} onClick={() => onGo(r.id, т.номер)}>
                <span className="contents-time">{r.time}</span>
                <span>{r.speaker !== null && <strong>{r.speaker}: </strong>}{r.text}</span>
              </button>
            ))}
          </section>
        ))}
      </div>
    </div>
  )
}
