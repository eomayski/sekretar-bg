import type { Place } from './marks'
import { TimedText } from './TimedText'

/** Предупреждение с линкове: часовете пускат записа, „в протокола“ води до самото място. */
export function WarningText({ text, places, onSeek, onGo }: {
  text: string
  places: Place[]
  onSeek: (seconds: number) => void
  onGo: (elementId: string) => void
}) {
  return (
    <>
      <TimedText text={text} onSeek={onSeek} />
      {places.length === 1 && (
        <button className="time inline place" data-place={places[0].id} onClick={() => onGo(places[0].id)}>
          в протокола{places[0].approximate && ' (приблизително)'}
        </button>
      )}
      {places.length > 1 && (
        <span className="place">
          в протокола:
          {places.map(({ id, approximate }, i) => (
            <button key={id} className="time inline" data-place={id} onClick={() => onGo(id)} aria-label={`в протокола, място ${i + 1}${approximate ? ', приблизително' : ''}`}
              title={approximate ? 'приблизително място' : undefined}>{approximate && '≈'}{i + 1}</button>
          ))}
        </span>
      )}
    </>
  )
}
