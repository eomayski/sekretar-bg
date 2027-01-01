import { useEffect, useState } from 'react'
import { api, type AsrInstalled, type AsrModel, type AsrPublished } from './api'

const label = (m: AsrModel) => `версия ${m.version}, ${m.bits} бита (${Math.round(m.size / 1e6)} MB)`

/** Версията на втория модел за реч и проверка за нови. Изборът важи веднага, без „Запази“. */
export function AsrModels() {
  const [have, setHave] = useState<AsrInstalled | null>(null)
  const [news, setNews] = useState<AsrPublished | null>(null)
  const [wanted, setWanted] = useState<string | null>(null)
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    api.asrModels().then(setHave, (e: Error) => setError(e.message))
  }, [])

  const run = async (what: string, action: () => Promise<void>) => {
    setBusy(what)
    setError(null)
    try {
      await action()
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setBusy(null)
    }
  }
  const choose = (name: string, what: string) => run(what, async () => {
    setHave(await api.chooseAsrModel(name))
    setWanted(null)
    // Без ново питане: изтеглената вече не се предлага, а новост има, докато не е взета последната версия.
    setNews((n) => {
      const taken = n?.files.find((f) => f.name === name)
      return n && taken
        ? { ...n, newer: n.newer && taken.version < n.files[0].version, files: n.files.filter((f) => f !== taken) }
        : n
    })
  })

  const others = have?.models.filter((m) => m.name !== have.chosen) ?? []
  const removeOthers = () => {
    if (!have?.chosen) return
    const ok = window.confirm(`Да се изтрият ли от този компютър:\n${others.map((m) => `• ${label(m)}`).join('\n')}\n\n`
      + 'Избраната версия остава. Изтритите могат да се изтеглят пак, докато са публикувани.')
    if (ok) void run('Изтрива…', async () => {
      setHave(await api.removeOtherAsrModels(have.chosen!))
      setNews(null) // изтритите пак могат да се свалят — списъкът вече не е верен
    })
  }

  if (!have) return error ? <p className="error">{error}</p> : null
  const target = news?.files.find((f) => f.name === wanted) ?? news?.files[0]
  return (
    <div className="backup">
      {have.models.length > 0 && (
        <label>
          Версия на втория модел
          <select value={have.chosen ?? ''} disabled={busy !== null} onChange={(e) => void choose(e.target.value, 'Сменя…')}>
            {have.models.map((m) => <option key={m.name} value={m.name}>{label(m)}</option>)}
          </select>
        </label>
      )}
      <div className="settings-check">
        <button type="button" disabled={busy !== null} onClick={() => void run('Проверява…', async () => setNews(await api.asrPublished()))}>
          Провери за нови версии
        </button>
        {others.length > 0 && (
          <button type="button" disabled={busy !== null} onClick={removeOthers}>
            Изтрий другите изтеглени ({others.length})
          </button>
        )}
        {busy && <span className="muted">{busy}</span>}
      </div>
      {error && <p className="error">{error}</p>}
      {news && target && (
        <>
          <label>
            Версия за сваляне
            <span className="settings-check">
              <select value={target.name} disabled={busy !== null} onChange={(e) => setWanted(e.target.value)}>
                {news.files.map((f) => <option key={f.name} value={f.name}>{label(f)}</option>)}
              </select>
              <button type="button" disabled={busy !== null} onClick={() => void choose(target.name, 'Изтегля и проверява…')}>
                Изтегли
              </button>
            </span>
          </label>
          <span className="hint small">8 бита е малко по-точен от 4 бита, а на компютър двата са почти еднакво бързи.</span>
        </>
      )}
      {news && !busy && (
        <>
          <p>
            bgmasr-tiny: {news.newer ? `има нова версия ${news.files[0].version}.` : 'имате последната версия.'}
          </p>
          <p>
            bgmasr (основният модел):{' '}
            {news.main_changed === null
              ? `последната промяна е от ${news.main_date}; не мога да я сравня с вашата.`
              : news.main_changed.length === 0
                ? 'имате последната версия.'
                : `има нова версия от ${news.main_date}. Сменя се ръчно, защото съдържа и програма — вижте README.`}
          </p>
        </>
      )}
      <span className="hint small">
        Проверката се свързва с Hugging Face само когато я поискате; от вашите данни нищо не се изпраща. Новата версия важи
        от следващото чуване, а вече чутите заседания остават както са.
      </span>
    </div>
  )
}
