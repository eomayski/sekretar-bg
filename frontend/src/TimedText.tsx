import { splitTimes } from './time'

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
