import type { Протокол, ЗаПреглед } from './api'
import { textField } from './protocol'
import { TimedText } from './ProtocolEditor'
import { parseTime } from './time'

const KIND_LABEL: Record<ЗаПреглед['вид'], string> = {
  поправка: 'Приета езикова поправка',
  отхвърлена: 'Отхвърлена поправка',
  съмнение: 'Съмнение на коректора',
  липсва: 'Коректорът не върна текста',
}

interface Props {
  protocol: Протокол
  review: ЗаПреглед[]
  warnings: string[]
  readOnly: boolean
  onSeek: (seconds: number) => void
  setText: (id: string, text: string) => void
}

export function ReviewPanel({ protocol, review, warnings, readOnly, onSeek, setText }: Props) {
  const listen = warnings.filter((w) => w.includes('преслушайте'))
  const other = warnings.filter((w) => !w.includes('преслушайте'))
  return (
    <div className="review">
      <section className="card">
        <h2>Проверки ({other.length})</h2>
        <p className="muted small">Обновяват се при всяко запазване.</p>
        {other.length === 0 ? <p className="muted">Няма.</p> : (
          <ul className="warnings">
            {other.map((w, i) => <li key={i}><TimedText text={w} onSeek={onSeek} /></li>)}
          </ul>
        )}
      </section>

      <section className="card">
        <h2>Преслушайте ({listen.length})</h2>
        <p className="muted small">Места, където разпознаването на речта не е сигурно или имена са сменени автоматично.</p>
        {listen.length === 0 ? <p className="muted">Няма.</p> : (
          <ul className="warnings">
            {listen.map((w, i) => <li key={i}><TimedText text={w} onSeek={onSeek} /></li>)}
          </ul>
        )}
      </section>

      <section className="card">
        <h2>Езикова корекция ({review.length})</h2>
        {review.length === 0 && <p className="muted">Няма корекция за тази чернова.</p>}
        {review.map((item, i) => {
          const current = textField(protocol, item.id)
          const seconds = item.час ? parseTime(item.час) : null
          const showsAfter = current === item.след
          return (
            <div key={i} className={`review-item ${item.вид}`}>
              <div className="review-head">
                <span className="review-kind">{KIND_LABEL[item.вид]}</span>
                {seconds !== null && (
                  <button className="time inline" onClick={() => onSeek(seconds)}>[{item.час}]</button>
                )}
                {item.говорител && <span className="muted">{item.говорител}</span>}
              </div>
              {item.причина && <div className="review-reason">{item.причина}</div>}
              <div className="review-texts">
                <div><span className="field-label">преди</span>{item.преди}</div>
                {item.след && item.след !== item.преди && (
                  <div><span className="field-label">предложено</span>{item.след}</div>
                )}
              </div>
              {!readOnly && current !== null && item.след && item.след !== item.преди && (
                <div className="review-actions">
                  {showsAfter ? (
                    <button onClick={() => setText(item.id, item.преди)}>Върни оригинала</button>
                  ) : (
                    <button onClick={() => setText(item.id, item.след!)}>Приеми предложението</button>
                  )}
                  {current !== item.преди && current !== item.след && (
                    <span className="muted small">полето е редактирано ръчно</span>
                  )}
                </div>
              )}
            </div>
          )
        })}
      </section>
    </div>
  )
}
