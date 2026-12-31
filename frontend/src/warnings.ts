// Подреждане на предупрежденията от sekretar/checks.py и sekretar/verbatim.py.
import type { Протокол } from './api'
import { warningPoint } from './protocol'
import { parseTime, splitTimes } from './time'

export type WarningOrder = 'важност' | 'време'

/** По важност. Последните две групи са много на брой и рядко сменят смисъла — показват се свити. */
export const GROUPS = {
  решения: 'Решения, гласувания и точки',
  числа: 'Числа и номера на дела',
  текст: 'Изпуснат или нередактиран текст',
  имена: 'Имена и говорители',
  думи: 'Думи, които не са разпознати в записа',
  дребни: 'Латиница и несигурно чути думи',
} as const
export type Group = keyof typeof GROUPS

export const isMinor = (group: Group) => group === 'думи' || group === 'дребни'

/** Видът се познава по текста, за да важи и за вече записаните версии. Непознатото е важно. */
export function groupOf(warning: string): Group {
  if (/: (дума на латиница|смесени кирилица и латиница) „/.test(warning)) return 'дребни'
  if (warning.includes(': преслушайте [')) return warning.includes('автоматично поправени имена') ? 'имена' : 'дребни'
  if (warning.includes('думи, които не са разпознати в записа')) return 'думи'
  if (warning.includes('изпуснат текст') || warning.includes('моделът не редактира')) return 'текст'
  if (/^Точка \d+, решение \d+/.test(warning)) return 'решения'
  if (/числото „|номерът на дело „|годината в „/.test(warning)) return 'числа'
  if (/в транскрипта няма ред|\] говори .+, а не /.test(warning)) return 'имена'
  return 'решения'
}

/** Мястото в записа; предупреждение за решение няма час — взема се този на гласуването. */
function timeOf(warning: string, group: Group, protocol: Протокол): number {
  const times = splitTimes(warning).flatMap((part) => (typeof part === 'string' ? [] : [part.seconds]))
  // Първият час е на изказването, а то може да е дълго час; вторият е на самото място. По-старите
  // предупреждения за числа нямат място: вторият им час е къде се чува подобно число.
  const own = group !== 'решения' && (group !== 'числа' || warning.includes('“, около ['))
  if (times.length) return own ? (times[1] ?? times[0]) : times[0]
  const точка = protocol.точки.find((т) => т.номер === warningPoint(protocol, warning))
  const decision = warning.match(/^Точка \d+, решение (\d+)/)
  const час = (decision && точка?.решения[Number(decision[1]) - 1]?.час) || точка?.изказвания[0]?.час
  return parseTime(час ?? '') ?? 0
}

export interface Sorted {
  text: string
  group: Group
}

export function sortWarnings(warnings: string[], protocol: Протокол, order: WarningOrder): Sorted[] {
  const rank = Object.keys(GROUPS)
  return warnings
    .map((text) => {
      const group = groupOf(text)
      return { text, group, at: timeOf(text, group, protocol) }
    })
    .sort((a, b) => (order === 'важност' ? rank.indexOf(a.group) - rank.indexOf(b.group) : 0) || a.at - b.at)
}

const KEY = 'sekretar.подредба'

export const storedOrder = (): WarningOrder => (localStorage.getItem(KEY) === 'време' ? 'време' : 'важност')
export const storeOrder = (order: WarningOrder) => localStorage.setItem(KEY, order)
