import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { BackupStatus } from './BackupStatus'
import { api, ASR_DEVICES, type AsrDevice, type ServerModel, type Settings } from './api'

type Connection = { models: ServerModel[] } | { error: string } | null

const KEY_STATE: Record<string, string> = { настройки: 'зададен', среда: 'зададен в .env' }

/** Общите настройки: сървър за модели, ключ, модели и стойности по подразбиране. */
export function SettingsPage() {
  const [saved, setSaved] = useState<Settings | null>(null)
  const [form, setForm] = useState<Settings | null>(null)
  const [key, setKey] = useState('')
  const [removeKey, setRemoveKey] = useState(false)
  const [connection, setConnection] = useState<Connection>(null)
  const [checking, setChecking] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [done, setDone] = useState(false)

  const check = useCallback(async () => {
    setChecking(true)
    try {
      setConnection({ models: await api.serverModels() })
    } catch (e) {
      setConnection({ error: (e as Error).message })
    } finally {
      setChecking(false)
    }
  }, [])

  useEffect(() => {
    api.settings().then(
      (s) => {
        setSaved(s)
        setForm(s)
        void check()
      },
      (e: Error) => setError(e.message),
    )
  }, [check])

  if (!form || !saved) {
    return <main className="page">{error ? <p className="error">{error}</p> : <p className="muted">Зареждане…</p>}</main>
  }

  const change = (fields: Partial<Settings>) => {
    setForm({ ...form, ...fields })
    setDone(false)
  }
  const dirty = JSON.stringify(form) !== JSON.stringify(saved) || key !== '' || removeKey
  const newAddress = form.base_url.trim().replace(/\/+$/, '') !== saved.base_url
  const models = connection && 'models' in connection ? connection.models : []

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    setSaving(true)
    setError(null)
    try {
      const { base_url, draft_model, proofread_model, proofread, asr_device, second_listener, backup_dir } = form
      const result = await api.saveSettings({
        base_url, draft_model, proofread_model, proofread, asr_device, second_listener, backup_dir: backup_dir ?? '',
        api_key: key || (removeKey ? '' : null),
      })
      setSaved(result)
      setForm(result)
      setKey('')
      setRemoveKey(false)
      setDone(true)
      void check()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <main className="page">
      <div className="page-head">
        <h1>Настройки</h1>
      </div>
      <form onSubmit={submit}>
        <section className="card form">
          <h2>Сървър за модели (Unsloth)</h2>
          <label>
            Адрес
            <input value={form.base_url} onChange={(e) => change({ base_url: e.target.value })} required />
          </label>
          <label>
            Ключ{' '}
            <input
              type="password"
              autoComplete="new-password"
              value={key}
              disabled={removeKey}
              onChange={(e) => {
                setKey(e.target.value)
                setDone(false)
              }}
              placeholder={
                newAddress ? 'въведете ключа за новия адрес'
                  : saved.key_source ? `${KEY_STATE[saved.key_source] ?? 'зададен'} — въведете нов, за да го смените`
                    : 'няма'
              }
            />
            <span className="hint small">
              Записаният ключ не се показва. При смяна на адреса се въвежда отново.
            </span>
          </label>
          {saved.key_source === 'настройки' && !newAddress && (
            <label className="check">
              <input
                type="checkbox"
                checked={removeKey}
                onChange={(e) => {
                  setRemoveKey(e.target.checked)
                  setKey('')
                }}
              />
              Изтрий записания ключ
            </label>
          )}
          <div className="settings-check">
            <button type="button" onClick={check} disabled={checking || dirty}>
              {checking ? 'Проверка…' : 'Провери връзката'}
            </button>
            {dirty ? (
              <span className="muted small">проверяват се запазените настройки — първо запазете</span>
            ) : !checking && connection && ('models' in connection ? (
              <span className="connection ok">Има връзка — {connection.models.length} модела</span>
            ) : (
              <span className="connection bad">{connection.error}</span>
            ))}
          </div>
        </section>

        <section className="card form">
          <h2>Модели</h2>
          {saved.backend !== 'openai' && (
            <p className="hint">Черновата се пише от „{saved.backend}“ (SEKRETAR_LLM_BACKEND), не от избрания тук модел.</p>
          )}
          <ModelField label="Чернова" value={form.draft_model} models={models}
            onChange={(draft_model) => change({ draft_model })} />
          <ModelField label="Втори модел за проверка" value={form.proofread_model} models={models}
            onChange={(proofread_model) => change({ proofread_model })} />
        </section>

        <section className="card form">
          <h2>По подразбиране за всяко заседание</h2>
          <label className="check">
            <input type="checkbox" checked={form.proofread} onChange={(e) => change({ proofread: e.target.checked })} />
            Проверка с втори модел след черновата
          </label>
          <label>
            Разпознаване на речта
            <select value={form.asr_device} onChange={(e) => change({ asr_device: e.target.value as AsrDevice })}>
              {ASR_DEVICES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select>
          </label>
          <label className="check">
            <input type="checkbox" checked={form.second_listener}
              onChange={(e) => change({ second_listener: e.target.checked })} />
            Проверка на чутото с втори модел за реч (bgmasr-tiny)
          </label>
          <span className="hint small">
            Преди черновата записът се чува още веднъж — 2–3 минути за час запис, без видеокартата. Числата, чути
            различно, се показват за проверка, а несигурните думи, които и той е чул така, не се показват.
          </span>
        </section>

        <section className="card form">
          <h2>Резервно копие</h2>
          <label>
            Втора папка
            <input value={form.backup_dir ?? ''} placeholder="например E:\Архив — на външен диск"
              onChange={(e) => change({ backup_dir: e.target.value || null })} />
            <span className="hint small">
              Там отиват същите копия и новите записи. В тях има лични данни — пазете диска.
            </span>
          </label>
          <BackupStatus key={saved.backup_dir ?? ''} />
        </section>

        {error && <p className="error">{error}</p>}
        <button className="primary" disabled={!dirty || saving}>{saving ? 'Запазване…' : 'Запази'}</button>
        {done && !dirty && <span className="connection ok saved">Запазено — важи от следващата задача.</span>}
      </form>
    </main>
  )
}

/** Избор от моделите на сървъра; без връзка — име на ръка. */
function ModelField({ label, value, models, onChange }: {
  label: string
  value: string
  models: ServerModel[]
  onChange: (value: string) => void
}) {
  const missing = models.length > 0 && !models.some((m) => m.id === value)
  return (
    <label>
      {label}
      {models.length === 0 ? (
        <input value={value} onChange={(e) => onChange(e.target.value)} required />
      ) : (
        <select value={value} onChange={(e) => onChange(e.target.value)}>
          {missing && <option value={value}>{value} — няма го на сървъра</option>}
          {models.map((m) => <option key={m.id} value={m.id}>{m.id}{m.loaded ? ' (зареден)' : ''}</option>)}
        </select>
      )}
    </label>
  )
}
