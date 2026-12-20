import { memo, useEffect, useMemo, useRef } from 'react'
import type { Transcript, Turn, Word } from './api'
import { isUnknownVoice } from './protocol'
import { formatTime } from './time'

// Под тази увереност думата е подчертана — вероятно е разпозната грешно.
const LOW_CONF = 0.5
const PAUSE_S = 1.2

/** Думите на всяко изказване (bgmasr ги дава в общ списък с времена). */
function wordsByTurn(transcript: Transcript): Word[][] {
  const result: Word[][] = transcript.turns.map(() => [])
  let t = 0
  for (const word of transcript.words) {
    while (t < transcript.turns.length - 1 && word.start >= transcript.turns[t + 1].start) t++
    result[t].push(word)
  }
  return result
}

/** Индексът на последния елемент с ``start <= time`` (или -1). */
function lastStarted(items: { start: number }[], time: number): number {
  let lo = 0
  let hi = items.length - 1
  let found = -1
  while (lo <= hi) {
    const mid = (lo + hi) >> 1
    if (items[mid].start <= time) {
      found = mid
      lo = mid + 1
    } else hi = mid - 1
  }
  return found
}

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

interface TurnProps {
  turn: Turn
  words: Word[]
  name: string
  activeWord: number
  active: boolean
  onSeek: (seconds: number) => void
}

// memo: при всяко опресняване на часа се прерисува само текущото изказване.
const TurnView = memo(function TurnView({ turn, words, name, activeWord, active, onSeek }: TurnProps) {
  const unknown = isUnknownVoice(name)
  return (
    <div className={`turn${active ? ' active' : ''}`} data-start={turn.start}>
      <div className="turn-head">
        <button className="time" onClick={() => onSeek(turn.start)} title="Пусни оттук">
          {formatTime(turn.start)}
        </button>
        <span className={`speaker${unknown ? ' unknown' : ''}`} title={unknown ? 'Неразпознат глас' : undefined}>
          {name}
        </span>
      </div>
      {words.length === 0 ? (
        <p className="turn-text">{turn.text}</p>
      ) : (
        paragraphs(words).map(([from, to], pi) => (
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
              if (w.conf !== null && w.conf < LOW_CONF) classes.push('low')
              if (w.orig) classes.push('fixed')
              const title = [
                formatTime(w.start),
                w.conf !== null ? `увереност ${Math.round(w.conf * 100)}%` : null,
                w.orig ? `автоматично поправено от „${w.orig}“` : null,
              ]
                .filter(Boolean)
                .join(' · ')
              return (
                <span key={i} className={classes.join(' ')} title={title} onClick={() => onSeek(w.start)}>
                  {w.word}{' '}
                </span>
              )
            })}
          </p>
        ))
      )}
    </div>
  )
})

interface Props {
  transcript: Transcript
  currentTime: number
  follow: boolean
  speakerNames: Record<string, string>
  onSeek: (seconds: number) => void
}

export function TranscriptView({ transcript, currentTime, follow, speakerNames, onSeek }: Props) {
  const words = useMemo(() => wordsByTurn(transcript), [transcript])
  const activeTurn = lastStarted(transcript.turns, currentTime)
  const activeWord = activeTurn >= 0 ? lastStarted(words[activeTurn], currentTime) : -1
  const container = useRef<HTMLDivElement>(null)

  useEffect(() => {
    if (!follow || activeTurn < 0 || !container.current) return
    const element = container.current.querySelectorAll('.turn')[activeTurn] as HTMLElement | undefined
    if (!element) return
    const box = container.current.getBoundingClientRect()
    const r = element.getBoundingClientRect()
    if (r.top < box.top || r.top > box.bottom - 80) {
      container.current.scrollTop += r.top - box.top - 40
    }
  }, [activeTurn, follow])

  return (
    <div className="transcript" ref={container}>
      {transcript.turns.map((turn, i) => (
        <TurnView
          key={i}
          turn={turn}
          words={words[i]}
          name={speakerNames[turn.speaker] ?? turn.speaker}
          activeWord={i === activeTurn ? activeWord : -1}
          active={i === activeTurn}
          onSeek={onSeek}
        />
      ))}
    </div>
  )
}
