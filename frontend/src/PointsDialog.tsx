import { useEffect, useRef, useState } from 'react'
import { api, type Meeting } from './api'

/** Дневният ред след създаването на заседанието и определяне на точките наново. */
export function PointsDialog({ meeting, verbatim, unsaved, onClose, onChanged }: {
  meeting: Meeting
  verbatim: boolean
  unsaved: boolean
  onClose: () => void
  onChanged: (meeting: Meeting) => void
}) {
  const dialog = useRef<HTMLDialogElement>(null)
  const [agenda, setAgenda] = useState(meeting.agenda.join('\n'))
  const [sending, setSending] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => dialog.current?.showModal(), [])

  const save = async (redo: boolean) => {
    setSending(true)
    setError(null)
    try {
      onChanged(await api.saveAgenda(meeting.id, agenda))
      if (redo) {
        await api.redoPoints(meeting.id)
        onChanged(await api.meeting(meeting.id))
      }
      dialog.current?.close()
    } catch (e) {
      setError((e as Error).message)
      setSending(false)
    }
  }

  return (
    <dialog ref={dialog} className="card dialog wide" onClose={onClose}>
      <h2>Дневен ред и точки</h2>
      <label>
        Дневен ред{' '}
        <span className="hint">— по една точка на ред; подточките „2.1.“ остават към точката си. Може да е непълен или празен.</span>
        <textarea rows={10} value={agenda} onChange={(e) => setAgenda(e.target.value)} />
      </label>
      {verbatim ? (
        <p className="hint small">
          „Определи точките наново“ прави нова редакция: изказванията, решенията и вашите поправки се преместват под новите точки, без да
          се променят. Сегашната версия остава в историята. Отнема няколко минути за час запис.
          {unsaved && ' Първо запазете промените в протокола.'}
        </p>
      ) : (
        <p className="hint small">Новият дневен ред важи за следващата чернова; готовият протокол не се променя.</p>
      )}
      {error && <p className="error">{error}</p>}
      <div className="dialog-actions">
        <button onClick={() => dialog.current?.close()}>Отказ</button>
        <button className={verbatim ? undefined : 'primary'} onClick={() => save(false)} disabled={sending}>Запази дневния ред</button>
        {verbatim && (
          <button className="primary" onClick={() => save(true)} disabled={sending || unsaved}>Определи точките наново</button>
        )}
      </div>
    </dialog>
  )
}
