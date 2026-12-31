import type { Settings } from './api'

const host = (url: string) => {
  try {
    return new URL(url).host
  } catch {
    return url
  }
}

/** Изрично включване на външния модел за една стъпка. Показва се само ако той е настроен. */
export function ExternalChoice({ settings, options }: {
  settings: Settings | null
  options: { label: string; checked: boolean; onChange: (value: boolean) => void }[]
}) {
  if (!settings?.external_ready) return null
  const service = settings.external_services.find((s) => s.id === settings.external_service)
  const name = service?.fixed ? service.name : host(service?.url ?? '')
  return (
    <div className="external-choice">
      {options.map(({ label, checked, onChange }) => (
        <label key={label} className="check">
          <input type="checkbox" checked={checked} onChange={(e) => onChange(e.target.checked)} />
          <span>{label} с външния модел <strong>{settings.external_model}</strong> ({name})</span>
        </label>
      ))}
      {options.some((o) => o.checked) && (
        <p className="external-warning small">
          Целият текст на заседанието с имената на участниците, дневният ред и речникът ще бъдат изпратени до{' '}
          <strong>{name}</strong>. Включвайте го само ако органът допуска това. Записът и гласовите
          проби не се изпращат.
        </p>
      )}
    </div>
  )
}
