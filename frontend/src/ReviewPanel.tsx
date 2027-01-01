import { useContext } from 'react'
import type { Протокол, ЗаПреглед } from './api'
import { CheckWarning } from './CheckWarning'
import { textField } from './protocol'
import { CheckedWarnings, opinionText, type Marks } from './marks'
import { parseTime } from './time'
import { WarningText } from './WarningText'
import { GROUPS, isMinor, sortWarnings, type Group, type Sorted, type WarningOrder } from './warnings'

const KIND_LABEL: Record<ЗаПреглед['вид'], string> = {
  поправка: 'Приета езикова поправка',
  отхвърлена: 'Отхвърлена поправка',
  съмнение: 'Съмнение на коректора',
  липсва: 'Коректорът не върна текста',
  'второ мнение': 'Второ мнение',
}

/** Какво е разгънато — помни се, докато секретарят ходи до протокола и обратно. */
export interface ReviewView {
  minor: boolean
  /** Скрий проверените. */
  hideDone: boolean
  open: Record<string, boolean>
}

interface Props {
  marks: Marks
  onGo: (elementId: string) => void
  view: ReviewView
  onView: (view: ReviewView) => void
  protocol: Протокол
  review: ЗаПреглед[]
  warnings: string[]
  order: WarningOrder
  onOrder: (order: WarningOrder) => void
  readOnly: boolean
  onSeek: (seconds: number) => void
  setText: (id: string, text: string) => void
  onReviewed: (index: number, done: boolean) => void
}

export function ReviewPanel({ marks, onGo, view, onView, protocol, review, warnings, order, onOrder, readOnly, onSeek, setText, onReviewed }: Props) {
  const { minor } = view
  const { checked } = useContext(CheckedWarnings)
  const sorted = sortWarnings(warnings, protocol, order)
  const left = (rows: Sorted[]) => rows.filter((w) => !checked.has(w.text)).length
  const done = sorted.length - left(sorted)
  const count = (rows: Sorted[]) => (left(rows) < rows.length ? `${left(rows)} от ${rows.length}` : rows.length)
  const hidden = sorted.filter((w) => isMinor(w.group)).length
  const list = (rows: Sorted[], tagged = false) => (
    <ul className="warnings">
      {rows.filter((w) => !view.hideDone || !checked.has(w.text)).map((w, i) => (
        <li key={`${w.text}-${i}`} data-warning={w.text} data-done={checked.has(w.text) || undefined}>
          {tagged && <span className="warning-kind">{GROUPS[w.group]}</span>}
          <WarningText text={w.text} places={marks.places.get(w.text) ?? []} onSeek={onSeek} onGo={onGo} />
          <CheckWarning text={w.text} />
        </li>
      ))}
    </ul>
  )
  const items = review.map((item, index) => ({ item, index }))
  const opinions = items.filter(({ item }) => item.вид === 'второ мнение')
  const language = items.filter(({ item }) => item.вид !== 'второ мнение')
  return (
    <div className="review">
      {opinions.length > 0 && (
        <section className="card">
          <h2>Второ мнение ({opinions.filter(({ item }) => !item.прегледано).length})</h2>
          <p className="muted small">
            Къде вторият модел вижда точките и решенията различно от черновата. Липсата на разлика не значи, че мястото е вярно.
          </p>
          {opinions.map(({ item, index }) => {
            const seconds = item.час ? parseTime(item.час) : null
            return (
              <div key={index} data-warning={opinionText(item)} className={`review-item ${item.прегледано ? 'поправка' : 'съмнение'}`}>
                <div className="review-head">
                  {seconds !== null && (
                    <button className="time inline" onClick={() => onSeek(seconds)}>[{item.час}]</button>
                  )}
                  <span className={item.прегледано ? 'muted' : undefined}>{item.причина}</span>
                  {marks.places.get(opinionText(item))?.map(({ id }) => (
                    <button key={id} className="time inline place" data-place={id} onClick={() => onGo(id)}>в протокола</button>
                  ))}
                </div>
                {item.след && <div className="review-texts">„{item.след}“</div>}
                {item.час && !readOnly && (
                  <label className="check small">
                    <input type="checkbox" checked={item.прегледано ?? false} onChange={(e) => onReviewed(index, e.target.checked)} />
                    проверено
                  </label>
                )}
              </div>
            )
          })}
        </section>
      )}

      <section className="card">
        <h2>Проверки ({count(sorted)})</h2>
        <div className="warning-order">
          <label>
            Подреди{' '}
            <select value={order} onChange={(e) => onOrder(e.target.value as WarningOrder)}>
              <option value="важност">по важност</option>
              <option value="време">по време в записа</option>
            </select>
          </label>
          {order === 'време' && hidden > 0 && (
            <label className="check">
              <input type="checkbox" checked={minor} onChange={(e) => onView({ ...view, minor: e.target.checked })} />
              и дребните ({hidden})
            </label>
          )}
          {done > 0 && (
            <label className="check">
              <input type="checkbox" checked={view.hideDone} onChange={(e) => onView({ ...view, hideDone: e.target.checked })} />
              скрий проверените ({done})
            </label>
          )}
          <span className="muted small">Обновяват се при всяко запазване.</span>
        </div>
        {sorted.length === 0 && <p className="muted">Няма.</p>}
        {order === 'време'
          ? list(sorted.filter((w) => minor || !isMinor(w.group)), true)
          : (Object.keys(GROUPS) as Group[]).map((group) => {
              const rows = sorted.filter((w) => w.group === group)
              return rows.length > 0 && (
                <details key={group} className="warning-group" open={view.open[group] ?? !isMinor(group)}
                  onToggle={(e) => {
                    const open = e.currentTarget.open
                    if (open !== (view.open[group] ?? !isMinor(group))) onView({ ...view, open: { ...view.open, [group]: open } })
                  }}>
                  <summary>{GROUPS[group]} ({count(rows)})</summary>
                  {(!view.hideDone || left(rows) > 0) && list(rows)}
                </details>
              )
            })}
      </section>

      {protocol.вид !== 'стенографски' && <section className="card">
        <h2>Езикова корекция ({language.length})</h2>
        {language.length === 0 && <p className="muted">Няма корекция за тази чернова.</p>}
        {language.map(({ item, index: i }) => {
          const found = textField(protocol, item.id)
          // Корекцията сочи изказването по номер. След делене, сливане или поправка там вече е друг текст — не се заменя.
          const current = item.id.includes('.изказване') && found !== item.преди && found !== item.след ? null : found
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
      </section>}
    </div>
  )
}
