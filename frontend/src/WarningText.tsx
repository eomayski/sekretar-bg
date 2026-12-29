import { TimedText } from './TimedText'

/** Предупреждение с линкове: часовете пускат записа, „в протокола“ води до самото място. */
export function WarningText({ text, places, onSeek, onGo }: {
  text: string
  places: string[]
  onSeek: (seconds: number) => void
  onGo: (elementId: string) => void
}) {
  return (
    <>
      <TimedText text={text} onSeek={onSeek} />
      {places.length === 1 && (
        <button className="time inline place" onClick={() => onGo(places[0])}>в протокола</button>
      )}
      {places.length > 1 && (
        <span className="place">
          в протокола:
          {places.map((id, i) => (
            <button key={id} className="time inline" onClick={() => onGo(id)} aria-label={`в протокола, място ${i + 1}`}>{i + 1}</button>
          ))}
        </span>
      )}
    </>
  )
}
