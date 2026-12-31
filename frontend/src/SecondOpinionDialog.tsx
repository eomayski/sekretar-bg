import { useEffect, useRef, useState } from 'react'
import { api, type Meeting, type Settings } from './api'
import { ExternalChoice } from './ExternalChoice'

/** Потвърждение за второ мнение с избор на модел. */
export function SecondOpinionDialog({ meeting, onClose, onStarted }: {
  meeting: Meeting
  onClose: () => void
  onStarted: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [settings, setSettings] = useState<Settings | null>(null)
  const [external, setExternal] = useState(meeting.options?.external_check ?? false)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    dialog.current?.showModal()
    api.settings().then(setSettings, (e: Error) => setError(e.message))
  }, [])

  const start = async () => {
    setSending(true)
    try {
      await api.secondOpinion(meeting.id, external && (settings?.external_ready ?? false))
      onStarted()
    } catch (e) {
      setError((e as Error).message)
      setSending(false)
    }
  }

  return (
    <dialog ref={dialog} className="card dialog" onClose={onClose}>
      <h2>Второ мнение</h2>
      <p>
        Вторият модел ще определи точките и решенията от транскрипта и ще отбележи къде се различават от протокола. Текстът не се
        променя.
      </p>
      <ExternalChoice settings={settings} options={[{ label: 'Второ мнение', checked: external, onChange: setExternal }]} />
      <p className="hint small">С локалния модел отнема около 10–15 минути за час запис.</p>
      {error && <p className="error">{error}</p>}
      <div className="dialog-actions">
        <button onClick={() => dialog.current?.close()}>Отказ</button>
        <button className="primary" onClick={start} disabled={sending || !settings}>Поискай</button>
      </div>
    </dialog>
  )
}
