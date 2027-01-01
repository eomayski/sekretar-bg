import { useEffect, useRef, useState } from 'react'
import { api, protocolDownloadUrl, type Meeting, type ДанниПротокол } from './api'
import { PublicNames } from './PublicNames'

/** Изтегляне на протокола в Word и данните, които ги няма в записа. */
export function ExportDialog({ meeting, version, approved, unsaved, unchecked, names, onClose, onSaved }: {
  meeting: Meeting
  version: number
  approved: boolean
  /** Има незапазени промени — във файла влиза само записаното. */
  unsaved: boolean
  /** Непроверени забележки. */
  unchecked: number
  names: string[]
  onClose: () => void
  onSaved: (details: ДанниПротокол) => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [details, setDetails] = useState(meeting.details)
  const [forPublic, setForPublic] = useState(false)
  const [working, setWorking] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => dialog.current?.showModal(), [])

  const download = async (scope: 'пълен' | 'решения') => {
    setWorking(true)
    setError(null)
    try {
      onSaved(await api.saveDetails(meeting.id, details))
      window.location.assign(protocolDownloadUrl(meeting.id, version, scope, forPublic))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setWorking(false)
    }
  }

  const field = (key: Exclude<keyof ДанниПротокол, 'заседание'>, label: string, more: { placeholder?: string; list?: string } = {}) => (
    <label>
      {label}
      <input value={details[key]} {...more} onChange={(e) => setDetails({ ...details, [key]: e.target.value })} />
    </label>
  )

  return (
    <dialog ref={dialog} className="card dialog export" onClose={onClose}>
      <h2>Изтегляне на протокола (Word)</h2>
      <p className="hint small">Каквото остане празно, излиза с многоточие за попълване.</p>
      <div className="form">
        <div className="two">
          {field('номер', 'Протокол №')}
          <label>
            Заседание
            <select value={details.заседание} onChange={(e) => setDetails({ ...details, заседание: e.target.value as ДанниПротокол['заседание'] })}>
              <option value="редовно">редовно</option>
              <option value="извънредно">извънредно</option>
            </select>
          </label>
          {field('начало', 'Начало (час)', { placeholder: 'напр. 10:28' })}
          {field('край', 'Закрито (час)', { placeholder: 'напр. 19:05' })}
          {field('председател', 'Подписва', { list: 'export-names' })}
          {field('длъжност', 'Длъжност')}
          {field('секретар', 'Подписва', { list: 'export-names' })}
          {field('длъжност_секретар', 'Длъжност')}
        </div>
        <datalist id="export-names">{names.map((n) => <option key={n} value={n} />)}</datalist>
      </div>
      <fieldset className="kind">
        <legend>За какво е файлът</legend>
        <label>
          <input type="radio" name="export-kind" checked={!forPublic} onChange={() => setForPublic(false)} />
          за вътрешна употреба — с пълните имена
        </label>
        <label>
          <input type="radio" name="export-kind" checked={forPublic} onChange={() => setForPublic(true)} />
          за публикуване — хората извън органа с инициали
        </label>
      </fieldset>
      {forPublic && <PublicNames meeting={meeting} version={version} />}
      <p className="hint small">
        {!approved && 'Протоколът не е одобрен — във файла ще пише „ПРОЕКТ“. '}
        {unchecked > 0 && `Остават ${unchecked} непроверени места. `}
        {!forPublic && 'Имената са пълни: този файл не е за публикуване.'}
      </p>
      {unsaved && <p className="error">Има незапазени промени. Запазете ги първо — във файла влиза само записаното.</p>}
      {error && <p className="error">{error}</p>}
      <div className="dialog-actions">
        <button onClick={() => dialog.current?.close()}>Затвори</button>
        <button onClick={() => download('решения')} disabled={working || unsaved}>Само решенията</button>
        <button className="primary" onClick={() => download('пълен')} disabled={working || unsaved}>Целият протокол</button>
      </div>
    </dialog>
  )
}
