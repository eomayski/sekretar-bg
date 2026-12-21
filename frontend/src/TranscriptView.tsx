import { memo, useEffect, useMemo, useRef, useState } from 'react'
import type { Transcript, Turn, Word } from './api'
import { isUnknownVoice } from './protocol'
import { formatTime } from './time'
import { isLowConf, lastStarted, turnRanges } from './transcriptEdit'

const PAUSE_S = 1.2

/**
 * Абзаци в едно изказване: bgmasr слива минути реч на един говорител в едно
 * изказване. Нов абзац при пауза (след поне 25 думи) или след дълго изречение.
 */
function paragraphs(words: Word[]): Array<[number, number]> {
  const result: Array<[number, number]> = []
  let from = 0
  for (let i = 1; i < words.length; i++) {
    const length = i - from
    const pause = words[i].start - words[i - 1].end
    const sentenceEnd = /[.?!]$/.test(words[i - 1].word)
    if ((pause >= PAUSE_S && length >= 25) || (sentenceEnd && length >= 90)) {
      result.push([from, i])
      from = i
    }
  }
  result.push([from, words.length])
  return result
}

/** Редактираният абзац: думите [from, to) на изказване ``turn``. */
interface Editing {
  turn: number
  from: number
  to: number
}

export type EditWords = (turn: number, from: number, to: number, text: string) => void

function ParagraphEditor({ text, onDone, onCancel }: { text: string; onDone: (t: string) => void; onCancel: () => void }) {
  const [value, setValue] = useState(text)
  return (
    <div className="para-edit">
      <textarea
        autoFocus
        value={value}
        onChange={(e) => setValue(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Escape') onCancel()
          if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) onDone(value)
        }}
      />
      <div className="para-edit-actions">
        <button className="primary" onClick={() => onDone(value)}>Готово</button>
        <button onClick={onCancel}>Отказ</button>
        <span className="muted small">Ctrl+Enter · Esc. Времената на думите се запазват.</span>
      </div>
    </div>
  )
}

interface TurnProps {
  index: number
  turn: Turn
  words: Word[]
  offset: number
  activeWord: number
  focusWord: number
  active: boolean
  editing: Editing | null
  readOnly: boolean
  onSeek: (seconds: number) => void
  onStartEdit: (e: Editing | null) => void
  onEdit: EditWords
}

// memo: при всяко опресняване на часа се прерисува само текущото изказване.
const TurnView = memo(function TurnView(props: TurnProps) {
  const { index, turn, words, offset, activeWord, focusWord, active, editing, readOnly, onSeek, onStartEdit, onEdit } = props
  const unknown = isUnknownVoice(turn.speaker)
  const finish = (from: number, to: number) => (text: string) => {
    onEdit(index, from, to, text)
    onStartEdit(null)
  }
  const edit = (from: number, to: number) => !readOnly && onStartEdit({ turn: index, from, to })

  return (
    <div className={`turn${active ? ' active' : ''}`} data-start={turn.start}>
      <div className="turn-head">
        <button className="time" onClick={() => onSeek(turn.start)} title="Пусни оттук">
          {formatTime(turn.start)}
        </button>
        <span className={`speaker${unknown ? ' unknown' : ''}`} title={unknown ? 'Неразпознат глас' : undefined}>
          {turn.speaker}
        </span>
      </div>
      {words.length === 0 ? (
        editing ? (
          <ParagraphEditor text={turn.text} onDone={finish(0, 0)} onCancel={() => onStartEdit(null)} />
        ) : (
          <p className="turn-text" onDoubleClick={() => edit(0, 0)}>
            {turn.text}
            {!readOnly && <button className="edit-para" onClick={() => edit(0, 0)} title="Поправи текста">✎</button>}
          </p>
        )
      ) : (
        paragraphs(words).map(([from, to], pi) =>
          editing && editing.from === from ? (
            <ParagraphEditor
              key={from}
              text={words.slice(from, to).map((w) => w.word).join(' ')}
              onDone={finish(from, to)}
              onCancel={() => onStartEdit(null)}
            />
          ) : (
            <p key={from} className="turn-text">
              {pi > 0 && (
                <button className="time para" onClick={() => onSeek(words[from].start)} title="Пусни оттук">
                  {formatTime(words[from].start)}
                </button>
              )}
              {words.slice(from, to).map((w, j) => {
                const i = from + j
                const classes = ['w']
                if (i === activeWord) classes.push('now')
                if (i === focusWord) classes.push('focus')
                if (isLowConf(w)) classes.push('low')
                if (w.orig) classes.push('fixed')
                const title = [
                  formatTime(w.start),
                  w.conf !== null ? `увереност ${Math.round(w.conf * 100)}%` : null,
                  w.orig ? `автоматично поправено от „${w.orig}“` : null,
                  readOnly ? null : 'двоен клик — поправка',
                ]
                  .filter(Boolean)
                  .join(' · ')
                return (
                  <span
                    key={i}
                    className={classes.join(' ')}
                    data-w={offset + i}
                    title={title}
                    onClick={() => onSeek(w.start)}
                    onDoubleClick={() => edit(from, to)}
                  >
                    {w.word}{' '}
                  </span>
                )
              })}
              {!readOnly && <button className="edit-para" onClick={() => edit(from, to)} title="Поправи абзаца">✎</button>}
            </p>
          ),
        )
      )}
    </div>
  )
})

interface Props {
  transcript: Transcript
  currentTime: number
  follow: boolean
  focusWord: number | null
  readOnly: boolean
  onSeek: (seconds: number) => void
  onEdit: EditWords
  /** Секретарят е маркирал текст — часът на началото му. */
  onSelectTime: (seconds: number) => void
}

export function TranscriptView({ transcript, currentTime, follow, focusWord, readOnly, onSeek, onEdit, onSelectTime }: Props) {
  const ranges = useMemo(() => turnRanges(transcript), [transcript])
  const words = useMemo(() => ranges.map(([s, e]) => transcript.words.slice(s, e)), [ranges, transcript])
  const [editing, setEditing] = useState<Editing | null>(null)
  const activeTurn = lastStarted(transcript.turns, currentTime)
  const activeWord = activeTurn >= 0 ? lastStarted(words[activeTurn], currentTime) : -1
  const container = useRef<HTMLDivElement>(null)

  // Следване на записа: текущата дума се държи във видимата част.
  useEffect(() => {
    if (!follow || editing || !container.current) return
    const element = container.current.querySelector('.w.now') ?? container.current.querySelectorAll('.turn')[activeTurn]
    if (!element) return
    const box = container.current.getBoundingClientRect()
    const r = element.getBoundingClientRect()
    if (r.top < box.top || r.bottom > box.bottom - 40) {
      container.current.scrollTop += r.top - box.top - 60
    }
  }, [activeTurn, activeWord, follow, editing])

  // Навигация към несигурна дума — в средата на екрана.
  useEffect(() => {
    if (focusWord === null) return
    container.current?.querySelector(`[data-w="${focusWord}"]`)?.scrollIntoView({ block: 'center' })
  }, [focusWord])

  // Натискане върху вече маркиран текст браузърът тълкува като влачене на текста
  // и ново маркиране не започва — затова старото се маха още при натискането.
  const onMouseDown = (e: React.MouseEvent) => {
    if (e.button !== 0 || e.detail > 1) return
    const selection = window.getSelection()
    if (selection && !selection.isCollapsed && container.current?.contains(selection.anchorNode)) {
      selection.removeAllRanges()
    }
  }

  const onMouseUp = (e: React.MouseEvent) => {
    if (e.detail > 1) return // двоен клик отваря поправка
    const selection = window.getSelection()
    if (!selection || selection.isCollapsed || !container.current?.contains(selection.anchorNode)) return
    const node = selection.anchorNode
    const element = node instanceof Element ? node : node?.parentElement
    const word = element?.closest('[data-w]')
    if (word) {
      onSelectTime(transcript.words[Number(word.getAttribute('data-w'))].start)
      return
    }
    const turn = element?.closest('.turn')
    if (turn) onSelectTime(Number(turn.getAttribute('data-start')))
  }

  return (
    <div className="transcript" ref={container} onMouseDown={onMouseDown} onMouseUp={onMouseUp}>
      {transcript.turns.map((turn, i) => {
        const [offset] = ranges[i]
        const focus = focusWord !== null && focusWord >= offset && focusWord < ranges[i][1] ? focusWord - offset : -1
        return (
          <TurnView
            key={i}
            index={i}
            turn={turn}
            words={words[i]}
            offset={offset}
            activeWord={i === activeTurn ? activeWord : -1}
            focusWord={focus}
            active={i === activeTurn}
            editing={editing?.turn === i ? editing : null}
            readOnly={readOnly}
            onSeek={onSeek}
            onStartEdit={setEditing}
            onEdit={onEdit}
          />
        )
      })}
    </div>
  )
}
