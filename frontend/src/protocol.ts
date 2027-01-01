// Помощни функции върху протокола и транскрипта.
import { splitTime } from './align'
import type { Transcript, Протокол, Решение, Точка } from './api'
import { formatTime, parseTime } from './time'
import { lastStarted } from './transcriptEdit'

/** Етикет на неразпознат глас от diarization (`SPEAKER_08`). */
export const isUnknownVoice = (speaker: string) => /^SPEAKER_\d+$/.test(speaker)

/** id на изказване в редактора — за прехвърляне от транскрипта. */
export const statementId = (номер: number, i: number) => `изказване-${номер}-${i}`

export const pointId = (номер: number) => `точка-${номер}`
export const decisionId = (номер: number, k: number) => `решение-${номер}-${k}`

/** Започва нова точка от изказване ``i``: то, следващите и решенията, гласувани след него, минават в нея. */
export function splitPoint(p: Протокол, номер: number, i: number) {
  const at = p.точки.findIndex((т) => т.номер === номер)
  const from = p.точки[at]
  const start = parseTime(from.изказвания[i].час)
  const later = (р: Решение) => {
    const time = parseTime(р.час ?? '')
    return start !== null && time !== null && time >= start
  }
  p.точки.splice(at + 1, 0, {
    номер: Math.max(...p.точки.map((т) => т.номер)) + 1,
    заглавие: '', обсъждане: '', добавена: false,
    изказвания: from.изказвания.splice(i),
    решения: from.решения.filter(later),
  })
  from.решения = from.решения.filter((р) => !later(р))
}

/** Началото на думата, в която или пред която е курсорът; null — няма какво да се раздели. */
export function splitAt(text: string, caret: number | null): number | null {
  if (caret === null || caret > text.length) return null
  let at = caret
  while (at > 0 && !/\s/.test(text[at - 1])) at--
  return text.slice(0, at).trim() && text.slice(at).trim() ? at : null
}

/**
 * Дели изказване на две пред знак ``at``. Часът на второто се търси в транскрипта и остава празен, ако не се
 * намери; говорителят му е този от транскрипта, ако там в този момент вече говори друг.
 */
export function splitStatement(p: Протокол, номер: number, i: number, at: number, transcript: Transcript | null) {
  const rows = p.точки.find((т) => т.номер === номер)!.изказвания
  const и = rows[i]
  const [before, after] = [и.резюме.slice(0, at).trimEnd(), и.резюме.slice(at).trimStart()]
  const start = parseTime(и.час)
  let [час, говорител] = ['', и.говорител]
  // Резюмето преразказва: на истинските протоколи намереният по него час често беше грешен.
  if (p.вид === 'стенографски' && transcript && start !== null) {
    const later = p.точки.flatMap((т) => т.изказвания).map((x) => parseTime(x.час)).filter((t) => t !== null && t > start)
    const time = splitTime(before, after, transcript, start, later.length ? Math.min(...(later as number[])) : Infinity)
    if (time !== null) {
      час = formatTime(time)
      // Часът на изказването е без частите от секундата.
      const [was, now] = [start + 1, time].map((t) => lastStarted(transcript.turns, t))
      if (now > was) говорител = transcript.turns[now].speaker
    }
  }
  rows.splice(i, 1, { ...и, резюме: before }, { час, говорител, резюме: after })
}

/** Слива изказването с предишното; остават часът и говорителят на предишното. */
export function mergeStatement(т: Точка, i: number) {
  const [into, from] = [т.изказвания[i - 1], т.изказвания[i]]
  into.резюме = [into.резюме, from.резюме].filter((t) => t.trim()).join('\n')
  т.изказвания.splice(i, 1)
}

/** Слива точката с предишната; заглавието на предишната остава. */
export function mergePoint(p: Протокол, номер: number) {
  const at = p.точки.findIndex((т) => т.номер === номер)
  if (at < 1) return
  const [into, from] = [p.точки[at - 1], p.точки[at]]
  into.изказвания.push(...from.изказвания)
  into.решения.push(...from.решения)
  into.обсъждане = [into, from].map((т) => т.обсъждане).filter((t) => t && t !== NOT_DISCUSSED).join('\n\n')
  p.точки.splice(at, 1)
}

/** Изказването, в което е гласувано решението; -1 — без час или преди първото. */
export function statementAt(т: Точка, реш: Решение): number {
  const voted = parseTime(реш.час ?? '')
  if (voted === null) return -1
  return т.изказвания.findLastIndex((и) => (parseTime(и.час) ?? Infinity) <= voted)
}

/** sekretar/verbatim.py: НЕ_Е_ОБСЪЖДАНА */
const NOT_DISCUSSED = 'Не е обсъждана в записа.'

export const pointsInSequence = (p: Протокол) => p.точки.every((т, i) => т.номер === i + 1)

/** Точката на предупреждение: по часа на изказването, защото номерата се сменят при делене и сливане. */
export function warningPoint(p: Протокол, warning: string): number | null {
  const m = warning.match(/^Точка (\d+)/)
  if (!m) return null
  const time = warning.match(/\[(\d+(?::\d+){1,2})\]/)?.[1]
  const numbered = p.точки.find((т) => т.номер === Number(m[1]))
  const has = (т?: Точка) => т?.изказвания.some((и) => и.час === time)
  if (has(numbered)) return numbered!.номер
  return (p.точки.find(has) ?? numbered ?? p.точки[0])?.номер ?? null
}

/** Точката, в която е този момент от записа. */
export function pointAt(p: Протокол, time: string): number | null {
  const at = parseTime(time)
  if (at === null) return null
  let best: { start: number; номер: number } | null = null
  for (const т of p.точки) {
    for (const и of т.изказвания) {
      const start = parseTime(и.час)
      if (start !== null && start <= at && (!best || start >= best.start)) best = { start, номер: т.номер }
    }
  }
  return best?.номер ?? p.точки[0]?.номер ?? null
}

export interface DecisionPlace {
  номер: number
  k: number
  реш: Решение
}

/** Решенията в реда на приемане: по часа в записа, а без него — по реда в протокола. */
export function decisionsInOrder(p: Протокол): DecisionPlace[] {
  const all = p.точки.flatMap((т) => т.решения.map((реш, k) => ({ номер: т.номер, k, реш })))
  const times = all.map((d) => (d.реш.час ? parseTime(d.реш.час) : null))
  if (times.some((t) => t === null)) return all
  return all.map((d, i) => ({ d, at: times[i]! })).sort((a, b) => a.at - b.at).map(({ d }) => d)
}

/** „Решение № 219/03.08.2026 г.“ или „Решение (без номер)“. */
export function decisionTitle(реш: Решение, date: string): string {
  if (!реш.номер) return 'Решение без номер'
  const m = date.match(/^(\d{4})-(\d{2})-(\d{2})$/)
  return `Решение № ${реш.номер}${m ? `/${m[3]}.${m[2]}.${m[1]} г.` : ''}`
}

/** Номерира решенията подред от ``first``. */
export function numberDecisions(p: Протокол, first: number) {
  decisionsInOrder(p).forEach(({ номер, k }, i) => {
    p.точки.find((т) => т.номер === номер)!.решения[k].номер = String(first + i)
  })
}

/** Членовете с право на глас сред присъстващите; без въведени членове — всички присъстващи. */
export function voters(p: Протокол, members: string[]): string[] {
  const own = p.присъстващи.filter((n) => members.includes(n))
  return own.length ? own : p.присъстващи
}

/** Единодушните решения без поименен списък; ако е казан друг брой „за“, решението не влиза. */
export function unnamedUnanimous(p: Протокол, names: string[]): Решение[] {
  return p.точки.flatMap((т) => т.решения).filter(({ гласуване: г }) =>
    г?.единодушно && !г.поименно && (г.за === null || г.за === names.length))
}

/** В единодушните решения всички от ``names`` са „за“. */
export function nameUnanimous(p: Протокол, names: string[]) {
  for (const { гласуване: г } of unnamedUnanimous(p, names)) {
    г!.поименно = { за: [...names], против: [], въздържали: [] }
    г!.за = names.length
    г!.против = 0
    г!.въздържали = 0
  }
}

/** Чете или записва текстово поле по id от корекцията (sekretar/proofread.py: _texts). */
export function textField(p: Протокол, id: string, value?: string): string | null {
  const m = id.match(/^т(\d+)\.(обсъждане|решение|предложение|изказване)(\d+)?$/)
  if (!m) return null
  const точка = p.точки.find((t) => t.номер === Number(m[1]))
  if (!точка) return null
  const index = Number(m[3] ?? 1) - 1
  switch (m[2]) {
    case 'обсъждане':
      if (value !== undefined) точка.обсъждане = value
      return точка.обсъждане
    case 'решение': {
      const р = точка.решения[index]
      if (!р) return null
      if (value !== undefined) р.текст = value
      return р.текст
    }
    case 'предложение': {
      const р = точка.решения[index]
      if (!р) return null
      if (value !== undefined) р.предложение = value
      return р.предложение
    }
    case 'изказване': {
      const и = точка.изказвания[index]
      if (!и) return null
      if (value !== undefined) и.резюме = value
      return и.резюме
    }
  }
  return null
}
