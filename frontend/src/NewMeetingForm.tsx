import { useEffect, useState, type FormEvent } from 'react'
import { api, ASR_DEVICES, type Meeting, type Organization, type Settings } from './api'

export function NewMeetingForm({ onCreated }: { onCreated: (m: Meeting) => void }) {
  const [orgs, setOrgs] = useState<Organization[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [sending, setSending] = useState(false)
  const [defaults, setDefaults] = useState<Settings | null>(null)

  useEffect(() => {
    api.organizations().then(setOrgs, (e: Error) => setError(e.message))
    // Без тях секцията не се показва и важат общите настройки на сървъра.
    api.settings().then(setDefaults, () => undefined)
  }, [])

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const transcript = form.get('transcript')
    if (transcript instanceof File && transcript.size === 0) form.delete('transcript')
    // Неотметната отметка не влиза във формата, а трябва да се изпрати като „не“.
    if (defaults) form.set('proofread', String(form.has('proofread')))
    setSending(true)
    setError(null)
    try {
      onCreated(await api.createMeeting(form))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setSending(false)
    }
  }

  if (orgs !== null && orgs.length === 0) {
    return <NewOrganizationForm onCreated={(org) => setOrgs([org])} />
  }

  return (
    <form className="card form" onSubmit={submit}>
      <h2>Ново заседание</h2>
      <label>
        Организация
        <select name="organization" required>
          {orgs?.map((o) => (
            <option key={o.id} value={o.slug}>
              {o.name}
            </option>
          ))}
        </select>
      </label>
      <label>
        Дата
        <input type="date" name="date" required />
      </label>
      <label>
        Дневен ред <span className="hint">— по една точка на ред</span>
        <textarea name="agenda" rows={6} required />
      </label>
      <div className="two">
        <label>
          Присъстващи <span className="hint">— от проверката на кворума, по едно име на ред</span>
          <textarea name="present" rows={5} />
        </label>
        <label>
          Отсъстващи
          <textarea name="absent" rows={5} />
        </label>
      </div>
      <label>
        Запис (аудио или видео)
        <input type="file" name="recording" accept="audio/*,video/*" required />
      </label>
      <label>
        Готов транскрипт <span className="hint">— по желание; без него записът минава през разпознаване на реч</span>
        <input type="file" name="transcript" accept=".json,application/json" />
      </label>
      {defaults && (
        <details className="processing">
          <summary>Настройки на обработката</summary>
          <label className="check">
            <input type="checkbox" name="proofread" defaultChecked={defaults.proofread} />
            Езикова корекция след черновата <span className="hint">— при дълги заседания е бавна</span>
          </label>
          <label>
            Разпознаване на речта
            <select name="asr_device" defaultValue={defaults.asr_device}>
              {ASR_DEVICES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </label>
        </details>
      )}
      {error && <p className="error">{error}</p>}
      <button className="primary" disabled={sending}>
        {sending ? 'Качване…' : 'Качи и започни обработката'}
      </button>
    </form>
  )
}

function NewOrganizationForm({ onCreated }: { onCreated: (org: Organization) => void }) {
  const [error, setError] = useState<string | null>(null)

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    try {
      onCreated(
        await api.createOrganization({
          slug: String(form.get('slug')),
          name: String(form.get('name')),
          glossary: String(form.get('glossary') ?? ''),
        }),
      )
    } catch (e) {
      setError((e as Error).message)
    }
  }

  return (
    <form className="card form" onSubmit={submit}>
      <h2>Първо добавете организация</h2>
      <label>
        Наименование
        <input name="name" required placeholder="Общински съвет – Пловдив" />
      </label>
      <label>
        Кратко име <span className="hint">— латиница, за файловете (напр. гласовите отпечатъци)</span>
        <input name="slug" required pattern="[a-z0-9-]+" placeholder="os-plovdiv" />
      </label>
      <label>
        Речник <span className="hint">— „правилно | грешно1, грешно2“, по един термин на ред</span>
        <textarea name="glossary" rows={6} />
      </label>
      {error && <p className="error">{error}</p>}
      <button className="primary">Добави</button>
    </form>
  )
}
