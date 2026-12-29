import { useContext } from 'react'
import { CheckedWarnings } from './marks'

/** Отметката „проверено“ към забележка. Записва се веднага и не променя протокола. */
export function CheckWarning({ text }: { text: string }) {
  const { checked, mark } = useContext(CheckedWarnings)
  const done = checked.has(text)
  if (!mark && !done) return null
  return (
    <label className="check checked-warning">
      <input type="checkbox" checked={done} disabled={!mark} onChange={(e) => mark?.(text, e.target.checked)} />
      проверено
    </label>
  )
}
