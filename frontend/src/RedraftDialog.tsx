import { useEffect, useRef, useState } from 'react'
import { api, type Meeting } from './api'

/** Потвърждение за нова чернова с избор дали след нея да има проверка с втори модел. */
export function RedraftDialog({ meeting, onClose, onStarted }: {
  meeting: Meeting
  onClose: () => void
  onStarted: () => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  // null — още не е известно; тогава важат общите настройки.
  const [proofread, setProofread] = useState<boolean | null>(meeting.options?.proofread ?? null)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    dialog.current?.showModal()
    api.settings().then((s) => setProofread((current) => current ?? s.proofread), () => undefined)
  }, [])

  const summary = meeting.protocol_kind !== 'стенографски'

  const start = async () => {
    setSending(true)
    try {
      await api.redraft(meeting.id, proofread)
      onStarted()
    } catch (e) {
      setError((e as Error).message)
      setSending(false)
    }
  }

  return (
    <dialog ref={dialog} className="card dialog" onClose={onClose}>
      <h2>Нова чернова</h2>
      <p>
        Моделът ще състави {summary ? 'протокол с резюмета' : 'стенографски протокол'} от транскрипта. Текущите версии остават в
        историята. Видът се избира от „Организации“.
      </p>
      <label className="check">
        <input type="checkbox" checked={proofread ?? false} onChange={(e) => setProofread(e.target.checked)} />
        Проверка с втори модел след черновата
      </label>
      <p className="hint small">
        {summary
          ? 'Поправя езика на текстовете.'
          : 'Определя точките и решенията независимо и отбелязва къде се различават от черновата. Текстът не се променя.'}{' '}
        При дълги заседания е бавна и може да не успее; черновата остава.
      </p>
      {error && <p className="error">{error}</p>}
      <div className="dialog-actions">
        <button onClick={() => dialog.current?.close()}>Отказ</button>
        <button className="primary" onClick={start} disabled={sending}>Състави</button>
      </div>
    </dialog>
  )
}
