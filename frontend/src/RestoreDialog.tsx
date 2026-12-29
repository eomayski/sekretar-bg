import { useEffect, useRef, useState } from 'react'
import { api, type BackupCopy } from './api'
import { CopyChooser } from './CopyChooser'

/** Връщане на копие при работещо приложение: избор, какво ще се промени и потвърждение. */
export function RestoreDialog({ onClose }: { onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [ready, setReady] = useState<BackupCopy | null>(null)
  const [sending, setSending] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    dialog.current?.showModal()
  }, [])

  const restore = async () => {
    if (!ready) return
    setSending(true)
    setError(null)
    try {
      await api.restoreCopy(ready)
      window.location.reload() // всичко на екрана е от предишната база
    } catch (e) {
      setError((e as Error).message)
      setSending(false)
    }
  }

  return (
    <dialog ref={dialog} className="card dialog wide" onClose={onClose}
      onCancel={(e) => { if (sending) e.preventDefault() }}>
      <h2>Възстановяване от копие</h2>
      <CopyChooser showNow disabled={sending} onReady={setReady} />
      {ready && (
        <p>
          Връщат се и транскриптите, организациите, гласовите проби и настройките. Сегашното състояние първо се записва
          като ново копие, така че можете да се върнете към него.
        </p>
      )}
      {error && <p className="error">{error}</p>}
      <div className="dialog-actions">
        <button type="button" disabled={sending} onClick={() => dialog.current?.close()}>Отказ</button>
        <button type="button" className="primary" onClick={() => void restore()} disabled={!ready || sending}>
          {sending ? 'Възстановяване…' : 'Възстанови'}
        </button>
      </div>
    </dialog>
  )
}
