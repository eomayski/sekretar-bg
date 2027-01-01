import { useEffect, useState } from 'react'
import { api, type Meeting, type Име } from './api'

/** Имената извън органа: програмата ги съкращава сама, а тук се връща пълното име. */
export function PublicNames({ meeting, version }: { meeting: Meeting; version: number }) {
  const [rows, setRows] = useState<Име[] | null>(null)
  const [noMembers, setNoMembers] = useState(false)
  const [working, setWorking] = useState(false)
  const [missed, setMissed] = useState('')
  const [note, setNote] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    api.publicNames(meeting.id, version).then(setRows, (e: Error) => setError(e.message))
    api.organizations().then(
      (all) => setNoMembers(!all.find((o) => o.slug === meeting.organization)?.members.length),
      () => {},
    )
  }, [meeting.id, meeting.organization, version])

  const choose = async (име: string, избор: 'пълно' | 'съкрати' | null, винаги: boolean) => {
    setWorking(true)
    setError(null)
    setNote(null)
    try {
      const next = await api.choosePublicName(meeting.id, version, { име, избор, винаги })
      setRows(next)
      return next
    } catch (e) {
      setError((e as Error).message)
      return null
    } finally {
      setWorking(false)
    }
  }

  const add = async () => {
    const name = missed.trim().replace(/\s+/g, ' ')
    const next = await choose(name, 'съкрати', false)
    if (!next) return
    if (next.some((r) => r.съкратено && name.split(' ').every((w) => r.име.split(' ').includes(w)))) setMissed('')
    else {
      await choose(name, null, false)
      setNote(`„${name}“ не се среща в протокола точно така.`)
    }
  }

  if (error && !rows) return <p className="error">{error}</p>
  if (!rows) return <p className="hint small">Търся имената…</p>

  const line = (r: Име) => (
    <li key={`${r.вид} ${r.име}`}>
      <label title={r.пример}>
        <input
          type="checkbox" checked={r.съкратено} disabled={working}
          // Връщането на направен избор го маха, за да важи пак подразбирането.
          onChange={() => choose(r.име, r.избор ? null : r.съкратено ? 'пълно' : 'съкрати', r.избор === 'организация')}
        />
        <span>{r.име}{r.съкратено && <> → <b>{r.става}</b></>} <span className="hint small">×{r.брой}</span></span>
      </label>
      {r.избор && (
        <label className="small">
          <input
            type="checkbox" checked={r.избор === 'организация'} disabled={working}
            onChange={(e) => choose(r.име, r.съкратено ? 'съкрати' : 'пълно', e.target.checked)}
          />
          във всички заседания
        </label>
      )}
      {r.съименник && <p className="hint small">Има член на органа със същата фамилия: където е казана само тя, остава пълна.</p>}
    </li>
  )
  const found = rows.filter((r) => r.вид !== 'дума')
  const words = rows.filter((r) => r.вид === 'дума')

  return (
    <div className="public-names">
      <p className="hint small">
        Отметнатите се съкращават в целия файл. Махнете отметката, за да остане пълното име. Членовете на органа,
        присъстващите, отсъстващите и подписалите остават с имената си. Записаният протокол не се променя.
      </p>
      {noMembers && (
        <p className="error">Организацията няма списък с членове: който не е сред присъстващите и отсъстващите, ще бъде съкратен.</p>
      )}
      {found.length ? <ul>{found.map(line)}</ul> : <p>Не са намерени имена извън органа.</p>}
      {words.length > 0 && (
        <details>
          <summary>Други думи с главна буква, които остават ({words.length})</summary>
          <ul>{words.map(line)}</ul>
        </details>
      )}
      <div className="row">
        <input
          value={missed} placeholder="Пропуснато име, както е в текста" aria-label="Пропуснато име"
          onChange={(e) => setMissed(e.target.value)} onKeyDown={(e) => e.key === 'Enter' && missed.trim() && add()}
        />
        <button onClick={add} disabled={working || !missed.trim()}>Съкрати и него</button>
      </div>
      {note && <p className="hint small">{note}</p>}
      {error && <p className="error">{error}</p>}
      <p className="hint small">Програмата може да пропусне име. Прегледайте файла, преди да го публикувате.</p>
    </div>
  )
}
