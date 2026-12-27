// Помощни функции върху протокола и транскрипта.
import type { Протокол, Решение } from './api'
import { parseTime } from './time'

/** Етикет на неразпознат глас от diarization (`SPEAKER_08`). */
export const isUnknownVoice = (speaker: string) => /^SPEAKER_\d+$/.test(speaker)

/** id на изказване в редактора — за прехвърляне от транскрипта. */
export const statementId = (номер: number, i: number) => `изказване-${номер}-${i}`

export const pointId = (номер: number) => `точка-${номер}`
export const decisionId = (номер: number, k: number) => `решение-${номер}-${k}`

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
