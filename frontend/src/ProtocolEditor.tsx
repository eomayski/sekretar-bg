import { Fragment, useState, type ReactNode } from 'react'
import type { Transcript, Гласуване, Изказване, Поименно, Протокол, Решение, Точка } from './api'
import { FillAttendance } from './FillAttendance'
import { MarkedTextarea } from './MarkedTextarea'
import { CheckWarning } from './CheckWarning'
import type { Mark, Marks } from './marks'
import { parseTime } from './time'
import { WarningText } from './WarningText'
import { groupOf, isMinor } from './warnings'
import { decisionId, decisionsInOrder, decisionTitle, isUnknownVoice, mergePoint, mergeStatement, nameUnanimous, numberDecisions, pointId, pointsInSequence, splitAt, splitPoint, splitStatement, statementAt, statementId, unnamedUnanimous, voters } from './protocol'

export type Update = (change: (p: Протокол) => void) => void

interface Props {
  meetingId: number
  /** За часа и говорителя при делене на изказване. */
  transcript: Transcript | null
  protocol: Протокол
  update: Update
  readOnly: boolean
  warningsByPoint: Map<number, string[]>
  marks: Marks
  /** Към място в протокола (id на елемент). */
  onGo: (elementId: string) => void
  members: string[]
  onSeek: (seconds: number) => void
  /** Към изказването, в което е казаното в този момент. */
  onShowTime: (seconds: number) => void
}

const lines = (text: string) => text.split('\n').map((l) => l.trim()).filter(Boolean)
const orNull = (text: string) => (text.trim() ? text : null)

function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="field">
      <span className="field-label">{label}</span>
      {children}
    </label>
  )
}

export function ProtocolEditor({ meetingId, transcript, protocol, update, readOnly, warningsByPoint, marks, onGo, members, onSeek, onShowTime }: Props) {
  const ordered = decisionsInOrder(protocol)
  const canVote = voters(protocol, members)
  const unanimous = unnamedUnanimous(protocol, canVote)
  const previousVote = (номер: number, k: number): Поименно | null => {
    const at = ordered.findIndex((d) => d.номер === номер && d.k === k)
    return ordered.slice(0, at).findLast((d) => d.реш.гласуване?.поименно)?.реш.гласуване?.поименно ?? null
  }
  return (
    <div className="protocol">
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
              key={protocol.присъстващи.join()}
              defaultValue={protocol.присъстващи.join('\n')}
              readOnly={readOnly}
              onBlur={(e) => update((p) => { p.присъстващи = lines(e.target.value) })}
            />
          </Field>
          <Field label="Отсъстващи">
            <textarea
              key={protocol.отсъстващи.join()}
              defaultValue={protocol.отсъстващи.join('\n')}
              readOnly={readOnly}
              onBlur={(e) => update((p) => { p.отсъстващи = lines(e.target.value) })}
            />
          </Field>
        </div>
        {!readOnly && protocol.присъстващи.length === 0 && (
          <FillAttendance meetingId={meetingId} members={members} onSeek={onSeek} onFill={(present, absent) =>
            update((p) => { p.присъстващи = present; p.отсъстващи = absent })} />
        )}
        {!readOnly && ordered.length > 0 && (
          <NumberDecisions count={ordered.length} first={ordered[0].реш.номер}
            onNumber={(first) => update((p) => numberDecisions(p, first))} />
        )}
        {!readOnly && unanimous.length > 0 && canVote.length > 0 && (
          <div className="number-decisions">
            <button onClick={() => update((p) => nameUnanimous(p, canVote))}>
              Всички присъстващи ({canVote.length}) са „за“ в единодушните решения ({unanimous.length})
            </button>
            <span className="muted small">Ако някой е излизал или се е включил по-късно, поправете го в самото решение.</span>
          </div>
        )}
        {!readOnly && !pointsInSequence(protocol) && (
          <div className="number-decisions">
            <button onClick={() => update((p) => p.точки.forEach((т, i) => { т.номер = i + 1 }))}>Номерирай точките подред</button>
            <span className="muted small">Номерата на точките не са последователни.</span>
          </div>
        )}
      </section>

      {protocol.точки.map((точка, ti) => (
        <PointEditor
          key={точка.номер}
          точка={точка}
          verbatim={protocol.вид === 'стенографски'}
          warnings={warningsByPoint.get(точка.номер) ?? []}
          marks={marks}
          onGo={onGo}
          readOnly={readOnly}
          date={protocol.дата}
          voters={canVote}
          previousVote={previousVote}
          onSeek={onSeek}
          onShowTime={onShowTime}
          change={(fn) => update((p) => fn(p.точки[ti]))}
          onSplit={(i) => update((p) => splitPoint(p, точка.номер, i))}
          onDivide={(i, at) => update((p) => splitStatement(p, точка.номер, i, at, transcript))}
          onMerge={ti > 0 ? () => update((p) => mergePoint(p, точка.номер)) : null}
        />
      ))}
    </div>
  )
}

function NumberDecisions({ count, first, onNumber }: { count: number; first: string | null; onNumber: (first: number) => void }) {
  const [value, setValue] = useState(first ?? '')
  const valid = /^[1-9]\d*$/.test(value.trim())
  return (
    <div className="number-decisions">
      <label>
        Първо решение №{' '}
        <input value={value} inputMode="numeric" placeholder="219" onChange={(e) => setValue(e.target.value)} />
      </label>
      <button disabled={!valid} onClick={() => onNumber(Number(value))}>Номерирай всички ({count})</button>
      <span className="muted small">Подред на приемането; всеки номер може да се поправи отделно.</span>
    </div>
  )
}

interface PointProps {
  date: string
  voters: string[]
  previousVote: (номер: number, k: number) => Поименно | null
  onShowTime: (seconds: number) => void
  точка: Точка
  verbatim: boolean
  warnings: string[]
  marks: Marks
  onGo: (elementId: string) => void
  readOnly: boolean
  onSeek: (seconds: number) => void
  change: (fn: (т: Точка) => void) => void
  onSplit: (statement: number) => void
  /** Дели изказването на две пред знак ``at``. */
  onDivide: (statement: number, at: number) => void
  /** null — няма предишна точка. */
  onMerge: (() => void) | null
}

function PointEditor({ точка, verbatim, warnings, marks, onGo, readOnly, date, voters, previousVote, onSeek, onShowTime, change, onSplit, onDivide, onMerge }: PointProps) {
  const begins = parseTime(точка.изказвания[0]?.час ?? '')
  const important = warnings.filter((w) => !isMinor(groupOf(w)))
  const minor = warnings.filter((w) => isMinor(groupOf(w)))
  const warningList = (rows: string[]) => (
    <ul className="warnings">
      {rows.map((w, i) => (
        <li key={`${w}-${i}`}>
          <WarningText text={w.replace(/^Точка \d+[,:]\s*/, '')} places={marks.places.get(w) ?? []} onSeek={onSeek} onGo={onGo} />
          <CheckWarning text={w} />
        </li>
      ))}
    </ul>
  )
  const decision = (реш: Решение, k: number) => (
    <DecisionEditor
      key={k}
      id={decisionId(точка.номер, k)}
      marks={marks}
      title={decisionTitle(реш, date)}
      реш={реш}
      readOnly={readOnly}
      voters={voters}
      previousVote={previousVote(точка.номер, k)}
      onSeek={onSeek}
      onShowTime={onShowTime}
      change={(fn) => change((т) => fn(т.решения[k]))}
      remove={() => change((т) => { т.решения.splice(k, 1) })}
    />
  )
  /** Ново решение; с час застава след изказването, в което е гласувано. */
  const addDecision = (час: string | null) => {
    change((т) => {
      т.решения.push({ текст: '', предложение: null, гласуване: null, отговорник: null, срок: null, номер: null, час })
    })
    const id = decisionId(точка.номер, точка.решения.length)
    setTimeout(() => document.getElementById(id)?.querySelector('textarea')?.focus())
  }
  // В стенографския протокол решението е в текста, след изказването, в което е гласувано.
  const after = точка.решения.map((реш) => (verbatim ? statementAt(точка, реш) : -1))
  const atEnd = точка.решения.map((реш, k) => ({ реш, k })).filter(({ k }) => after[k] < 0)
  return (
    <section className="card point" id={pointId(точка.номер)}>
      <div className="point-head">
        <span className="point-number">{точка.номер}.</span>
        <MarkedTextarea
          className="point-title"
          marks={marks.fields.get(`${pointId(точка.номер)}-заглавие`)}
          value={точка.заглавие}
          readOnly={readOnly}
          placeholder="Заглавие на точката"
          onChange={(e) => change((т) => { т.заглавие = e.target.value; т.добавена = false })}
        />
      </div>
      {(точка.добавена || (onMerge && !readOnly)) && (
        <div className="point-tools">
          {точка.добавена && (
            <>
              <span className="badge busy" title="Не е в зададения дневен ред — проверете дали наистина е отделна точка">добавена от модела</span>
              {begins !== null && (
                <button className="time" onClick={() => onSeek(begins)} title="Пусни записа от началото на точката">
                  ▶ {точка.изказвания[0].час}
                </button>
              )}
              {!readOnly && <button className="time" onClick={() => change((т) => { т.добавена = false })}>потвърди</button>}
              {точка.основание && <span className="muted small">по думите „{точка.основание}“</span>}
            </>
          )}
          <span className="spacer" />
          {onMerge && !readOnly && <button className="time" onClick={onMerge}>слей с предишната точка</button>}
        </div>
      )}
      {important.length > 0 && warningList(important)}
      {minor.length > 0 && (
        <details className="warning-group">
          <summary>{important.length > 0 ? 'Още' : 'Дребни'} ({minor.length}): неразпознати думи и латиница</summary>
          {warningList(minor)}
        </details>
      )}
      {(!verbatim || точка.обсъждане) && (
        <Field label="Обсъждане">
          <MarkedTextarea
            marks={marks.fields.get(`${pointId(точка.номер)}-обсъждане`)}
            value={точка.обсъждане}
            readOnly={readOnly}
            onChange={(e) => change((т) => { т.обсъждане = e.target.value })}
          />
        </Field>
      )}

      <h3>Изказвания</h3>
      {точка.изказвания.length === 0 && <p className="muted small">Няма изказвания.</p>}
      {точка.изказвания.map((изк, i) => (
        <Fragment key={i}>
          <StatementEditor
            id={statementId(точка.номер, i)}
            marks={marks.fields.get(statementId(точка.номер, i))}
            изк={изк}
            readOnly={readOnly}
            onSeek={onSeek}
            change={(fn) => change((т) => fn(т.изказвания[i]))}
            remove={() => change((т) => { т.изказвания.splice(i, 1) })}
            split={i > 0 ? () => onSplit(i) : null}
            decide={verbatim ? () => addDecision(parseTime(изк.час) === null ? null : изк.час) : null}
            merge={i > 0 ? () => change((т) => mergeStatement(т, i)) : null}
            divide={(at) => {
              onDivide(i, at)
              // Говорителят на новото изказване е следващото, което се попълва.
              setTimeout(() => document.getElementById(statementId(точка.номер, i + 1))?.querySelector<HTMLInputElement>('.statement-speaker')?.select())
            }}
          />
          {точка.решения.map((реш, k) => after[k] === i && decision(реш, k))}
        </Fragment>
      ))}
      {!readOnly && (
        <button className="add" onClick={() => change((т) => { т.изказвания.push({ час: '', говорител: '', резюме: '' }) })}>
          + изказване
        </button>
      )}

      <h3>Решения</h3>
      {точка.решения.length === 0 && <p className="muted small">Не е прието решение.</p>}
      {atEnd.length < точка.решения.length && (
        <p className="muted small">
          {точка.решения.length - atEnd.length} от {точка.решения.length} са в текста по-горе, на мястото на гласуването.
        </p>
      )}
      {atEnd.map(({ реш, k }) => decision(реш, k))}
      {!readOnly && (
        <button
          className="add"
          onClick={() => addDecision(null)}
        >
          + решение
        </button>
      )}
    </section>
  )
}

interface StatementProps {
  id: string
  marks: Mark[] | undefined
  изк: Изказване
  readOnly: boolean
  onSeek: (seconds: number) => void
  change: (fn: (и: Изказване) => void) => void
  remove: () => void
  /** null — първото изказване: точката вече започва от него. */
  split: (() => void) | null
  merge: (() => void) | null
  /** null — в протокола с резюме решенията са в края на точката. */
  decide: (() => void) | null
  divide: (at: number) => void
}

function StatementEditor({ id, marks, изк, readOnly, onSeek, change, remove, split, merge, decide, divide }: StatementProps) {
  const [caret, setCaret] = useState<number | null>(null)
  const at = splitAt(изк.резюме, caret)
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
          // preventDefault: курсорът остава в текста.
          <button className="time" disabled={at === null} onMouseDown={(e) => e.preventDefault()}
            title="Поставете курсора в текста, пред първата дума на другия говорител"
            onClick={() => {
              if (at === null) return
              setCaret(null)
              divide(at)
            }}>
            раздели
          </button>
        )}
        {!readOnly && merge && (
          <button className="time" onClick={merge} title="Слей с предишното изказване; остава неговият говорител">слей нагоре</button>
        )}
        {!readOnly && split && (
          <button className="time" onClick={split} title="Започни нова точка от това изказване">нова точка</button>
        )}
        {!readOnly && (
          <button className="remove" onClick={remove} title="Премахни изказването">
            ×
          </button>
        )}
      </div>
      <MarkedTextarea marks={marks} value={изк.резюме} readOnly={readOnly}
        onSelect={(e) => setCaret(e.currentTarget.selectionStart)}
        onChange={(e) => change((и) => { и.резюме = e.target.value })} />
      {/* След текста: решението се добавя, след като изказването е прочетено. */}
      {!readOnly && decide && (
        <button className="time" onClick={decide} title="Добави решение, гласувано в това изказване">+ решение</button>
      )}
    </div>
  )
}

interface DecisionProps {
  id: string
  marks: Marks
  title: string
  voters: string[]
  previousVote: Поименно | null
  onSeek: (seconds: number) => void
  onShowTime: (seconds: number) => void
  реш: Решение
  readOnly: boolean
  change: (fn: (р: Решение) => void) => void
  remove: () => void
}

function DecisionEditor({ id, marks, title, реш, readOnly, voters, previousVote, onSeek, onShowTime, change, remove }: DecisionProps) {
  const seconds = реш.час ? parseTime(реш.час) : null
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
    <div className="decision" id={id}>
      <div className="decision-head">
        <strong>{title}</strong>
        {seconds !== null && (
          <span>
            <button className="time" onClick={() => onSeek(seconds)} title="Пусни записа оттам, където според модела решението се гласува">▶ гласуване, около {реш.час}</button>
            <button className="time" onClick={() => onShowTime(seconds)}>към изказването</button>
          </span>
        )}
        <span className="spacer" />
        <label className="decision-number">
          №
          <input value={реш.номер ?? ''} readOnly={readOnly} aria-label="Номер на решението"
            onChange={(e) => change((р) => { р.номер = orNull(e.target.value) })} />
        </label>
        {!readOnly && (
          <button className="remove" onClick={remove} title="Премахни решението">
            ×
          </button>
        )}
      </div>
      <Field label="Текст на решението">
        <MarkedTextarea marks={marks.fields.get(`${id}-текст`)} value={реш.текст} readOnly={readOnly} onChange={(e) => change((р) => { р.текст = e.target.value })} />
      </Field>
      <Field label="Предложение">
        <MarkedTextarea
          marks={marks.fields.get(`${id}-предложение`)}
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
                р.гласуване = e.target.checked ? { за: null, против: null, въздържали: null, единодушно: false, поименно: null } : null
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
      {vote && (
        <NamedVote vote={vote} voters={voters} previous={previousVote} readOnly={readOnly}
          onChange={(named) => setVote((г) => {
            г.поименно = named
            if (!named) return
            г.за = named.за.length
            г.против = named.против.length
            г.въздържали = named.въздържали.length
            г.единодушно = named.за.length > 0 && !named.против.length && !named.въздържали.length
          })} />
      )}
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

const VOTES: [keyof Поименно, string][] = [['за', 'за'], ['против', 'против'], ['въздържали', 'въздържал се']]

/** Поименно гласуване. Нищо не е отбелязано предварително — списъкът има правна стойност. */
function NamedVote({ vote, voters, previous, readOnly, onChange }: {
  vote: Гласуване
  voters: string[]
  previous: Поименно | null
  readOnly: boolean
  onChange: (named: Поименно | null) => void
}) {
  const named = vote.поименно
  if (!named) {
    if (readOnly) return null
    if (!voters.length) return <p className="muted small">За поименно гласуване първо попълнете присъстващите в началото на протокола.</p>
    return (
      <div className="named-actions">
        <span className="muted small">Поименно:</span>
        <button className="small" onClick={() => onChange({ за: voters, против: [], въздържали: [] })}>
          всички присъстващи ({voters.length}) „за“
        </button>
        {previous && <button className="small" onClick={() => onChange(structuredClone(previous))}>като предишното решение</button>}
        <button className="small" onClick={() => onChange({ за: [], против: [], въздържали: [] })}>отбележи поотделно</button>
      </div>
    )
  }
  const everyone = [...new Set([...voters, ...named.за, ...named.против, ...named.въздържали])]
  const choose = (name: string, key: keyof Поименно | null) => {
    const next: Поименно = { за: [], против: [], въздържали: [] }
    // Подредбата остава тази на присъстващите.
    for (const n of everyone) {
      const now = n === name ? key : VOTES.find(([k]) => named[k].includes(n))?.[0]
      if (now) next[now].push(n)
    }
    onChange(next)
  }
  const rest = everyone.filter((n) => !VOTES.some(([k]) => named[k].includes(n)))
  const total = named.за.length + named.против.length + named.въздържали.length
  return (
    <details className="named" open={total === 0}>
      <summary>
        Гласували поименно: {total}
        {VOTES.map(([k, label]) => named[k].length > 0 && ` · ${label} ${named[k].length}`)}
      </summary>
      <ul>
        {everyone.map((name) => (
          <li key={name}>
            <span>{name}</span>
            <select aria-label={`Глас на ${name}`} disabled={readOnly}
              value={VOTES.find(([k]) => named[k].includes(name))?.[0] ?? ''}
              onChange={(e) => choose(name, (e.target.value || null) as keyof Поименно | null)}>
              <option value="">не е гласувал</option>
              {VOTES.map(([k, label]) => <option key={k} value={k}>{label}</option>)}
            </select>
          </li>
        ))}
      </ul>
      {!readOnly && rest.length > 0 && (
        <button className="small" onClick={() => onChange({ ...named, за: everyone.filter((n) => named.за.includes(n) || rest.includes(n)) })}>
          Останалите ({rest.length}) са „за“
        </button>
      )}{' '}
      {!readOnly && <button className="small" onClick={() => onChange(null)}>Махни поименния списък</button>}
    </details>
  )
}
