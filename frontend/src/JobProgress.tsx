import { useEffect, useState } from 'react'
import type { Job } from './api'
import { formatTime } from './time'

const STAGE: Record<string, string> = {
  'чака модела': 'изпраща към модела',
  'чете входа': 'моделът чете транскрипта',
  мисли: 'моделът мисли',
  пише: 'моделът пише протокола',
}

const KIND: Record<string, string> = { транскрипция: 'Транскрипция', чернова: 'Чернова', корекция: 'Езикова корекция', 'второ мнение': 'Второ мнение', 'определяне на точките': 'Определяне на точките', 'определяне на говорителите': 'Определяне на говорителите' }

const number = (n: number) => n.toLocaleString('bg-BG')

/** Секунди от началото на задачата — опреснява се всяка секунда. */
function useElapsed(since: string | null): number {
  const [now, setNow] = useState(() => Date.now())
  useEffect(() => {
    if (!since) return
    const timer = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(timer)
  }, [since])
  return since ? Math.max(0, (now - Date.parse(since)) / 1000) : 0
}

/**
 * Напредък на задача от работника. Процентът е приблизителен — колко токена
 * е написал моделът спрямо очакваните по предишната чернова.
 */
export function JobProgress({ job, compact = false }: { job: Job; compact?: boolean }) {
  const elapsed = useElapsed(job.status === 'работи' ? job.started_at : null)
  if (job.status === 'чака') {
    return <div className="job-progress muted">{KIND[job.kind] ?? job.kind}: чака на опашката</div>
  }
  const p = job.progress ?? {}
  const tokens = p.токени ?? 0
  const expected = p.очаквани ?? null
  // Сравняването на гласовете няма токени — напредъкът е по изказвания.
  const voices = job.kind === 'определяне на говорителите'
  const percent = voices && p.части ? Math.round(((p.част ?? 0) / p.части) * 100) : expected && tokens ? Math.min(99, Math.round((tokens / expected) * 100)) : null
  // Остава: по скоростта на писане (без четенето на входа); след първите стотина токена.
  const remaining = expected && p.скорост && tokens > 300 ? Math.max(0, (expected - tokens) / p.скорост) : null

  const parts = [STAGE[p.етап ?? ''] ?? p.етап ?? 'започва']
  if (p.части && p.части > 1) parts.unshift(`${voices ? 'изказване' : 'част'} ${p.част} от ${p.части}`)
  if (tokens) parts.push(`${number(tokens)}${expected ? ` от ≈${number(expected)}` : ''} токена`)
  if (p.мислене && p.етап === 'пише') parts.push(`(${number(p.мислене)} за мислене)`)
  if (p.скорост) parts.push(`${p.скорост} т/с`)
  if (p.опит && p.опити && p.опит > 1) parts.push(`опит ${p.опит} от ${p.опити} — предишният отговор не беше валиден`)

  return (
    <div className={`job-progress${compact ? ' compact' : ''}`}>
      <div className="job-progress-head">
        <strong>{KIND[job.kind] ?? job.kind}</strong>
        <span className="muted">
          {formatTime(elapsed)}
          {remaining !== null && ` · остават ≈${Math.max(1, Math.round(remaining / 60))} мин`}
        </span>
      </div>
      <div className={`bar${percent === null ? ' indeterminate' : ''}`}>
        <div style={percent === null ? undefined : { width: `${percent}%` }} />
      </div>
      <div className="muted small">
        {parts.join(' · ')}
        {percent !== null && ` · ≈${percent}%`}
      </div>
    </div>
  )
}
