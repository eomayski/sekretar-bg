export type Attendance = Record<string, 'присъства' | 'отсъства'>

/**
 * Кворумът по списъка на членовете. Нищо не е отбелязано предварително:
 * присъствието влиза в протокола и трябва да е изрично.
 */
export function AttendanceField({ members, value, onChange }: {
  members: string[]
  value: Attendance
  onChange: (value: Attendance) => void
}) {
  const present = members.filter((m) => value[m] === 'присъства').length
  const absent = members.filter((m) => value[m] === 'отсъства').length
  return (
    <fieldset className="attendance">
      <legend>Присъствие <span className="hint">— от проверката на кворума; може да се попълни и в протокола</span></legend>
      <div className="attendance-tools">
        <button
          type="button"
          onClick={() => onChange(Object.fromEntries(members.map((m) => [m, value[m] ?? 'присъства'])))}
        >
          Останалите присъстват
        </button>
        <button type="button" onClick={() => onChange({})} disabled={present + absent === 0}>Изчисти</button>
        <span className="muted small">
          присъстват {present}, отсъстват {absent}, неотбелязани {members.length - present - absent}
        </span>
      </div>
      {members.map((name, i) => (
        <div key={name} className="attendance-row" role="radiogroup" aria-label={name}>
          <span>{name}</span>
          {(['присъства', 'отсъства'] as const).map((state) => (
            <label key={state} className="check">
              <input
                type="radio"
                name={`attendance-${i}`}
                checked={value[name] === state}
                onChange={() => onChange({ ...value, [name]: state })}
              />
              {state}
            </label>
          ))}
        </div>
      ))}
    </fieldset>
  )
}
