import { useEffect, useState, type FormEvent } from 'react'
import { api, ASR_DEVICES, type Meeting, type Organization, type Settings } from './api'
import { AttendanceField, type Attendance } from './AttendanceField'
import { ExternalChoice } from './ExternalChoice'
import { OrganizationForm } from './OrganizationsPage'

export function NewMeetingForm({ onCreated }: { onCreated: (m: Meeting) => void }) {
  const [orgs, setOrgs] = useState<Organization[] | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [sending, setSending] = useState(false)
  const [slug, setSlug] = useState<string | null>(null)
  const [attendance, setAttendance] = useState<Attendance>({})
  const [defaults, setDefaults] = useState<Settings | null>(null)
  const [externalDraft, setExternalDraft] = useState(false)
  const [externalCheck, setExternalCheck] = useState(false)

  useEffect(() => {
    api.organizations().then(setOrgs, (e: Error) => setError(e.message))
    // Без тях секцията не се показва и важат общите настройки на сървъра.
    api.settings().then(setDefaults, () => undefined)
  }, [])

  const org = orgs?.find((o) => o.slug === slug) ?? orgs?.[0]
  const members = org?.members ?? []
  const summary = org?.protocol_kind !== 'стенографски'

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const transcript = form.get('transcript')
    if (transcript instanceof File && transcript.size === 0) form.delete('transcript')
    // Неотметната отметка не влиза във формата, а трябва да се изпрати като „не“.
    if (defaults) form.set('proofread', String(form.has('proofread')))
    form.set('external_draft', String(externalDraft))
    form.set('external_check', String(externalCheck && form.get('proofread') === 'true'))
    if (members.length > 0) {
      const marked = (state: string) => members.filter((m) => attendance[m] === state)
      const [present, absent] = [marked('присъства'), marked('отсъства')]
      const others = String(form.get('others') ?? '').trim()
      form.delete('others')
      members.forEach((_, i) => form.delete(`attendance-${i}`))
      if ((present.length + absent.length > 0 || others) && present.length + absent.length < members.length) {
        setError('Отбележете за всеки член дали присъства, или изчистете присъствието.')
        return
      }
      form.set('present', [...present, others].filter(Boolean).join('\n'))
      form.set('absent', absent.join('\n'))
    }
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
    return <OrganizationForm title="Първо добавете организация" onSaved={(o) => setOrgs([o])} />
  }

  return (
    <form className="card form" onSubmit={submit}>
      <h2>Ново заседание</h2>
      <label>
        Организация
        <select
          name="organization"
          required
          value={org?.slug}
          onChange={(e) => {
            setSlug(e.target.value)
            setAttendance({})
          }}
        >
          {orgs?.map((o) => (
            <option key={o.id} value={o.slug}>
              {o.name}
            </option>
          ))}
        </select>
        <a className="small" href="#/organizations/new">Нова организация</a>
        {org && <span className="hint">Протокол: {org.protocol_kind}</span>}
      </label>
      <label>
        Дата
        <input type="date" name="date" required />
      </label>
      <label>
        Дневен ред <span className="hint">— по една точка на ред; може да е непълен или празен, тогава моделът добавя точките</span>
        <textarea name="agenda" rows={6} />
      </label>
      {members.length > 0 ? (
        <>
          <AttendanceField members={members} value={attendance} onChange={setAttendance} />
          <label>
            Други присъстващи <span className="hint">— извън членовете, по едно име на ред</span>
            <textarea name="others" rows={2} />
          </label>
        </>
      ) : <div className="two">
        <label>
          Присъстващи <span className="hint">— от проверката на кворума, по едно име на ред</span>
          <textarea name="present" rows={5} />
        </label>
        <label>
          Отсъстващи
          <textarea name="absent" rows={5} />
        </label>
      </div>}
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
            Проверка с втори модел след черновата{' '}
            <span className="hint">
              — {summary ? 'езикова корекция' : 'второ мнение за точките и решенията'}; при дълги заседания е бавна
            </span>
          </label>
          <label>
            Разпознаване на речта
            <select name="asr_device" defaultValue={defaults.asr_device}>
              {ASR_DEVICES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </label>
          <ExternalChoice settings={defaults} options={[
            { label: 'Чернова', checked: externalDraft, onChange: setExternalDraft },
            { label: 'Проверка', checked: externalCheck, onChange: setExternalCheck },
          ]} />
        </details>
      )}
      {error && <p className="error">{error}</p>}
      <button className="primary" disabled={sending}>
        {sending ? 'Качване…' : 'Качи и започни обработката'}
      </button>
    </form>
  )
}
