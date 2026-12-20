// Часове като в транскрипта: „MM:SS“ или „H:MM:SS“ (sekretar/transcript.py).

export function formatTime(seconds: number): string {
  const total = Math.floor(seconds)
  const h = Math.floor(total / 3600)
  const m = Math.floor((total % 3600) / 60)
  const s = total % 60
  const mm = String(m).padStart(2, '0')
  const ss = String(s).padStart(2, '0')
  return h ? `${h}:${mm}:${ss}` : `${mm}:${ss}`
}

/** „1:49:36“ или „05:12“ → секунди; null при друг формат. */
export function parseTime(text: string): number | null {
  const parts = text.trim().split(':')
  if (parts.length < 2 || parts.length > 3 || parts.some((p) => !/^\d+$/.test(p))) return null
  return parts.reduce((acc, p) => acc * 60 + Number(p), 0)
}

/** Части от текст, в които часовете в квадратни скоби („[1:45:26]“) са отделени. */
export function splitTimes(text: string): Array<string | { time: string; seconds: number }> {
  const out: Array<string | { time: string; seconds: number }> = []
  let last = 0
  for (const match of text.matchAll(/\[(\d+:\d{2}(?::\d{2})?)\]/g)) {
    const seconds = parseTime(match[1])
    if (seconds === null) continue
    out.push(text.slice(last, match.index))
    out.push({ time: match[1], seconds })
    last = match.index + match[0].length
  }
  out.push(text.slice(last))
  return out.filter((part) => part !== '')
}
