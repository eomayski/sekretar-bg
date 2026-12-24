import type { ReactNode } from 'react'
import type { Гласуване, Изказване, Протокол, Решение, Точка } from './api'
import { parseTime, splitTimes } from './time'
import { isUnknownVoice, statementId } from './protocol'

export type Update = (change: (p: Протокол) => void) => void

interface Props {
  protocol: Протокол
  update: Update
  readOnly: boolean
  warningsByPoint: Map<number, string[]>
  names: string[]
  onSeek: (seconds: number) => void
}

const lines = (text: string) => text.split('\n').map((l) => l.trim()).filter(Boolean)
const orNull = (text: string) => (text.trim() ? text : null)

/** Текст с часове в квадратни скоби, по които се щраква за пускане на записа. */
export function TimedText({ text, onSeek }: { text: string; onSeek: (s: number) => void }) {
  return (
    <>
      {splitTimes(text).map((part, i) =>
        typeof part === 'string' ? (
          part
        ) : (
          <button key={i} className="time inline" onClick={() => onSeek(part.seconds)}>
            [{part.time}]
          </button>
        ),
      )}
    </>
  )
}

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="field">
      <span className="field-label">{label}</span>
      {children}
    </label>
  )
}

export function ProtocolEditor({ protocol, update, readOnly, warningsByPoint, names, onSeek }: Props) {
  return (
    <div className="protocol">
      <datalist id="names">
        {names.map((n) => (
          <option key={n} value={n} />
        ))}
      </datalist>
      <section className="card">
        <div className="two">
          <Field label="Орган">
            <input value={protocol.орган} readOnly={readOnly} onChange={(e) => update((p) => { p.орган = e.target.value })} />
          </Field>
          <Field label="Дата">
            <input value={protocol.дата} readOnly={readOnly} onChange={(e) => update((p) => { p.дата = e.target.value })} />
          </Field>
        </div>
        <div className="two">
          <Field label="Присъстващи (по едно име на ред)">
            <textarea
              defaultValue={protocol.присъстващи.join('\n')}
              readOnly={readOnly}
              onBlur={(e) => update((p) => { p.присъстващи = lines(e.target.value) })}
            />
          </Field>
          <Field label="Отсъстващи">
            <textarea
              defaultValue={protocol.отсъстващи.join('\n')}
              readOnly={readOnly}
              onBlur={(e) => update((p) => { p.отсъстващи = lines(e.target.value) })}
            />
          </Field>
        </div>
      </section>

      {protocol.точки.map((точка, ti) => (
        <PointEditor
          key={точка.номер}
          точка={точка}
          verbatim={protocol.вид === 'стенографски'}
          warnings={warningsByPoint.get(точка.номер) ?? []}
          readOnly={readOnly}
          onSeek={onSeek}
          change={(fn) => update((p) => fn(p.точки[ti]))}
        />
      ))}
    </div>
  )
}

interface PointProps {
  точка: Точка
  verbatim: boolean
  warnings: string[]
  readOnly: boolean
  onSeek: (seconds: number) => void
  change: (fn: (т: Точка) => void) => void
}

function PointEditor({ точка, verbatim, warnings, readOnly, onSeek, change }: PointProps) {
  return (
    <section className="card point" id={`точка-${точка.номер}`}>
      <div className="point-head">
        <span className="point-number">{точка.номер}.</span>
        <textarea
          className="point-title"
          value={точка.заглавие}
          readOnly={readOnly}
          onChange={(e) => change((т) => { т.заглавие = e.target.value })}
        />
      </div>
      {warnings.length > 0 && (
        <ul className="warnings">
          {warnings.map((w, i) => (
            <li key={i}>
              <TimedText text={w.replace(/^Точка \d+[,:]\s*/, '')} onSeek={onSeek} />
            </li>
          ))}
        </ul>
      )}
      {(!verbatim || точка.обсъждане) && (
        <Field label="Обсъждане">
          <textarea
            value={точка.обсъждане}
            readOnly={readOnly}
            onChange={(e) => change((т) => { т.обсъждане = e.target.value })}
          />
        </Field>
      )}

      <h3>Изказвания</h3>
      {точка.изказвания.length === 0 && <p className="muted small">Няма изказвания.</p>}
      {точка.изказвания.map((изк, i) => (
        <StatementEditor
          key={i}
          id={statementId(точка.номер, i)}
          изк={изк}
          readOnly={readOnly}
          onSeek={onSeek}
          change={(fn) => change((т) => fn(т.изказвания[i]))}
          remove={() => change((т) => { т.изказвания.splice(i, 1) })}
        />
      ))}
      {!readOnly && (
        <button className="add" onClick={() => change((т) => { т.изказвания.push({ час: '', говорител: '', резюме: '' }) })}>
          + изказване
        </button>
      )}

      <h3>Решения</h3>
      {точка.решения.length === 0 && <p className="muted small">Не е прието решение.</p>}
      {точка.решения.map((реш, k) => (
        <DecisionEditor
          key={k}
          number={k + 1}
          реш={реш}
          readOnly={readOnly}
          change={(fn) => change((т) => fn(т.решения[k]))}
          remove={() => change((т) => { т.решения.splice(k, 1) })}
        />
      ))}
      {!readOnly && (
        <button
          className="add"
          onClick={() =>
            change((т) => {
              т.решения.push({ текст: '', предложение: null, гласуване: null, отговорник: null, срок: null })
            })
          }
        >
          + решение
        </button>
      )}
    </section>
  )
}

interface StatementProps {
  id: string
  изк: Изказване
  readOnly: boolean
  onSeek: (seconds: number) => void
  change: (fn: (и: Изказване) => void) => void
  remove: () => void
}

function StatementEditor({ id, изк, readOnly, onSeek, change, remove }: StatementProps) {
  const seconds = parseTime(изк.час)
  return (
    <div className="statement" id={id}>
      <div className="statement-head">
        <button className="time" disabled={seconds === null} onClick={() => seconds !== null && onSeek(seconds)} title="Пусни оттук">
          ▶
        </button>
        <input
          className="statement-time"
          value={изк.час}
          readOnly={readOnly}
          placeholder="ч:мм:сс"
          onChange={(e) => change((и) => { и.час = e.target.value })}
        />
        <input
          className={`statement-speaker${isUnknownVoice(изк.говорител) ? ' unknown' : ''}`}
          value={изк.говорител}
          readOnly={readOnly}
          list="names"
          placeholder="говорител"
          onChange={(e) => change((и) => { и.говорител = e.target.value })}
        />
        {!readOnly && (
          <button className="remove" onClick={remove} title="Премахни изказването">
            ×
          </button>
        )}
      </div>
      <textarea value={изк.резюме} readOnly={readOnly} onChange={(e) => change((и) => { и.резюме = e.target.value })} />
    </div>
  )
}

interface DecisionProps {
  number: number
  реш: Решение
  readOnly: boolean
  change: (fn: (р: Решение) => void) => void
  remove: () => void
}

function DecisionEditor({ number, реш, readOnly, change, remove }: DecisionProps) {
  const vote = реш.гласуване
  const setVote = (fn: (г: Гласуване) => void) =>
    change((р) => {
      if (р.гласуване) fn(р.гласуване)
    })
  const count = (key: 'за' | 'против' | 'въздържали') => (
    <label className="count">
      {key === 'въздържали' ? 'въздържали се' : key}
      <input
        type="number"
        min={0}
        value={vote?.[key] ?? ''}
        readOnly={readOnly}
        onChange={(e) => setVote((г) => { г[key] = e.target.value === '' ? null : Number(e.target.value) })}
      />
    </label>
  )
  return (
    <div className="decision">
      <div className="decision-head">
        <strong>Решение {number}</strong>
        {!readOnly && (
          <button className="remove" onClick={remove} title="Премахни решението">
            ×
          </button>
        )}
      </div>
      <Field label="Текст на решението">
        <textarea value={реш.текст} readOnly={readOnly} onChange={(e) => change((р) => { р.текст = e.target.value })} />
      </Field>
      <Field label="Предложение">
        <textarea
          value={реш.предложение ?? ''}
          readOnly={readOnly}
          onChange={(e) => change((р) => { р.предложение = orNull(e.target.value) })}
        />
      </Field>
      <div className="vote">
        <label className="check">
          <input
            type="checkbox"
            checked={vote !== null}
            disabled={readOnly}
            onChange={(e) =>
              change((р) => {
                р.гласуване = e.target.checked ? { за: null, против: null, въздържали: null, единодушно: false } : null
              })
            }
          />
          гласуване
        </label>
        {vote && (
          <>
            <label className="check">
              <input
                type="checkbox"
                checked={vote.единодушно}
                disabled={readOnly}
                onChange={(e) =>
                  setVote((г) => {
                    г.единодушно = e.target.checked
                    if (e.target.checked) {
                      г.против = 0
                      г.въздържали = 0
                    }
                  })
                }
              />
              единодушно
            </label>
            {count('за')}
            {count('против')}
            {count('въздържали')}
          </>
        )}
      </div>
      <div className="two">
        <Field label="Отговорник">
          <input value={реш.отговорник ?? ''} readOnly={readOnly} list="names" onChange={(e) => change((р) => { р.отговорник = orNull(e.target.value) })} />
        </Field>
        <Field label="Срок">
          <input value={реш.срок ?? ''} readOnly={readOnly} onChange={(e) => change((р) => { р.срок = orNull(e.target.value) })} />
        </Field>
      </div>
    </div>
  )
}
