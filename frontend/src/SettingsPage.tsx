import { useCallback, useEffect, useState, type FormEvent } from 'react'
import { AsrModels } from './AsrModels'
import { BackupStatus } from './BackupStatus'
import { api, ASR_DEVICES, type AsrDevice, type ExternalService, type ServerModel, type Settings } from './api'

type Connection = { models: ServerModel[] } | { error: string } | null

const KEY_STATE: Record<string, string> = { настройки: 'зададен', среда: 'зададен в .env' }

/** Общите настройки: сървър за модели, ключ, модели и стойности по подразбиране. */
export function SettingsPage() {
  const [saved, setSaved] = useState<Settings | null>(null)
  const [form, setForm] = useState<Settings | null>(null)
  const [key, setKey] = useState('')
  const [externalKey, setExternalKey] = useState('')
  const [external, setExternal] = useState<Connection>(null)
  const [checkingExternal, setCheckingExternal] = useState(false)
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

  // Само при поискване: отваря връзка извън компютъра (без текст от заседанията).
  const checkExternal = async () => {
    // Проверява се запазеното, затова новият ключ първо се записва.
    if (dirty && !(await save())) return
    setCheckingExternal(true)
    try {
      setExternal({ models: await api.serverModels(true) })
    } catch (e) {
      setExternal({ error: (e as Error).message })
    } finally {
      setCheckingExternal(false)
    }
  }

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
  const dirty = JSON.stringify(form) !== JSON.stringify(saved) || key !== '' || externalKey !== ''
  const service = form.external_services.find((s) => s.id === form.external_service)
  const savedService = saved.external_services.find((s) => s.id === form.external_service)
  const newExternal = (service?.url ?? '').trim().replace(/\/+$/, '') !== (savedService?.url ?? '')
  const hasExternalKey = externalKey !== '' || (!!service?.key_set && !newExternal)
  // Записва се само избраната услуга, затова незаписаното за предишната се връща.
  const chooseService = (id: string) => {
    change({ external_service: id || null, external_services: saved.external_services })
    setExternalKey('')
    setExternal(null)
  }
  const changeService = (fields: Partial<ExternalService>) => change({
    external_services: form.external_services.map((s) => (s.id === form.external_service ? { ...s, ...fields } : s)),
  })
  const externalModels = external && 'models' in external ? external.models : []
  const newAddress = form.base_url.trim().replace(/\/+$/, '') !== saved.base_url
  const models = connection && 'models' in connection ? connection.models : []

  const submit = (event: FormEvent) => {
    event.preventDefault()
    void save()
  }

  const save = async (remove?: 'api_key' | 'external_key') => {
    setSaving(true)
    setError(null)
    try {
      const { base_url, draft_model, proofread_model, proofread, asr_device, second_listener, backup_dir, external_service } = form
      const result = await api.saveSettings({
        base_url, draft_model, proofread_model, proofread, asr_device, second_listener, backup_dir: backup_dir ?? '',
        external_service: external_service ?? '', external_url: service && !service.fixed ? (service.url ?? '') : null,
        external_model: service ? (service.model ?? '') : null, external_key: remove === 'external_key' ? '' : externalKey || null,
        api_key: remove === 'api_key' ? '' : key || null,
      })
      setSaved(result)
      setForm(result)
      setKey('')
      setExternalKey('')
      if (newExternal || externalKey || remove === 'external_key') setExternal(null)
      setDone(true)
      void check()
      return true
    } catch (e) {
      setError((e as Error).message)
      return false
    } finally {
      setSaving(false)
    }
  }

  const deleteKey = (which: 'api_key' | 'external_key', name: string) => {
    if (window.confirm(`Да изтрия ли записания ключ за ${name}?`)) void save(which)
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
          <div className="settings-check">
            <button type="button" onClick={check} disabled={checking || dirty}>
              {checking ? 'Проверка…' : 'Провери връзката'}
            </button>
            {saved.key_source === 'настройки' && !newAddress && (
              <button type="button" onClick={() => deleteKey('api_key', 'Unsloth')} disabled={saving}>Изтрий ключа</button>
            )}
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
          <h2>Външен модел</h2>
          <p className="hint">
            По желание. Не се ползва от само себе си: избира се за отделно заседание и тогава текстът му, с имената, отива към
            услугата. Проверете условията ѝ — дали изпратеното се пази, чете от хора или ползва за обучение.
          </p>
          <label>
            Услуга
            <select value={form.external_service ?? ''} onChange={(e) => chooseService(e.target.value)}>
              <option value="">Без външен модел</option>
              {form.external_services.map((s) => (
                <option key={s.id} value={s.id}>{s.name}{s.key_set ? ' (има ключ)' : ''}</option>
              ))}
            </select>
            {service?.note && <span className="hint small">{service.note}</span>}
          </label>
          {service && (
            <>
              {!service.fixed && (
                <label>
                  Адрес
                  <input value={service.url ?? ''} placeholder="https://…/v1" required
                    onChange={(e) => changeService({ url: e.target.value })} />
                </label>
              )}
              <label>
                Ключ
                <input
                  type="password"
                  autoComplete="new-password"
                  value={externalKey}
                  onChange={(e) => {
                    setExternalKey(e.target.value)
                    setDone(false)
                  }}
                  placeholder={newExternal ? 'въведете ключа за този адрес' : service.key_set ? 'зададен — въведете нов, за да го смените' : 'няма'}
                />
                <span className="hint small">Пази се отделно за всяка услуга. Не се показва и не влиза в резервните копия.</span>
              </label>
              <ModelField label="Модел" value={service.model ?? ''} models={externalModels} optional
                onChange={(model) => changeService({ model })} />
              <div className="settings-check">
                <button type="button" onClick={checkExternal} disabled={checkingExternal || saving || !hasExternalKey}>
                  {checkingExternal ? 'Проверка…' : dirty ? 'Запази и покажи моделите' : 'Провери връзката и покажи моделите'}
                </button>
                {service.key_set && !newExternal && (
                  <button type="button" onClick={() => deleteKey('external_key', service.name)} disabled={saving || checkingExternal}>
                    Изтрий ключа
                  </button>
                )}
                {!hasExternalKey ? (
                  <span className="muted small">първо въведете ключа</span>
                ) : error ? (
                  <span className="connection bad">{error}</span>
                ) : !dirty && external && ('models' in external ? (
                  <span className="connection ok">Има връзка — {external.models.length} модела</span>
                ) : (
                  <span className="connection bad">{external.error}</span>
                ))}
              </div>
            </>
          )}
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
          <AsrModels />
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
function ModelField({ label, value, models, optional = false, onChange }: {
  label: string
  value: string
  models: ServerModel[]
  optional?: boolean
  onChange: (value: string) => void
}) {
  const missing = models.length > 0 && !models.some((m) => m.id === value)
  return (
    <label>
      {label}
      {models.length === 0 ? (
        <input value={value} onChange={(e) => onChange(e.target.value)} required={!optional} />
      ) : (
        <select value={value} onChange={(e) => onChange(e.target.value)}>
          {missing && <option value={value}>{value ? `${value} — няма го на сървъра` : 'изберете модел'}</option>}
          {models.map((m) => <option key={m.id} value={m.id}>{m.id}{m.loaded ? ' (зареден)' : ''}</option>)}
        </select>
      )}
    </label>
  )
}
