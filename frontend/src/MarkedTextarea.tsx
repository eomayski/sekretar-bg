import { useContext, type ReactNode, type TextareaHTMLAttributes } from 'react'
import { BackToWarning, type Mark } from './marks'

/**
 * Текстово поле с оцветени места. В textarea не може да се оформя част от текста, затова
 * същият текст стои отзад — прозрачен, само с цвета под думите. Полето остава на мястото си
 * в дървото, за да не губи фокуса, когато цветът изчезне при поправка.
 */
export function MarkedTextarea({ marks, value, ...rest }: Omit<TextareaHTMLAttributes<HTMLTextAreaElement>, 'value'> & {
  marks: Mark[] | undefined
  value: string
}) {
  const back = useContext(BackToWarning)
  const parts: ReactNode[] = []
  let last = 0
  for (const m of marks ?? []) {
    parts.push(
      value.slice(last, m.start),
      <mark key={m.id} id={m.id} className={m.kind}>{value.slice(m.start, m.end)}</mark>,
      // Без ширина: иначе редовете отзад няма да съвпадат с тези в полето.
      <span key={`${m.id}-назад`} className="back">
        <button type="button" tabIndex={-1} title="към забележката" onClick={() => back(m.id)} />
      </span>,
    )
    last = m.end
  }
  return (
    <div className={`marked${parts.length ? ' has-marks' : ''}${rest.readOnly ? ' readonly' : ''}`}>
      <textarea value={value} {...rest} />
      {parts.length > 0 && <div className="marks" aria-hidden="true">{parts}{value.slice(last)}{'\n'}</div>}
    </div>
  )
}
