// Състоянието на заседанието в pipeline-а (sekretar/jobs.py).
function tone(status: string): string {
  if (status === 'одобрен') return 'ok'
  if (status === 'за преглед') return 'review'
  if (status === 'грешка') return 'bad'
  return 'busy'
}

export function StatusBadge({ status }: { status: string }) {
  const working = !status.endsWith('чака') && tone(status) === 'busy'
  return (
    <span className={`badge ${tone(status)}`}>
      {status}
      {working && '…'}
    </span>
  )
}
