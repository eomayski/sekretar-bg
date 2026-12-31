// Къде в протокола е онова, за което говори предупреждението — за линк и оцветяване.
// Само на екрана: протоколът не се променя.
import { createContext } from 'react'
import { findSlot, type Range, type Slot, type Token } from './align'
import type { Протокол, Transcript, Точка, ЗаПреглед } from './api'
import { decisionId, pointAt, pointId, statementId, warningPoint } from './protocol'
import { parseTime } from './time'
import { groupOf, isMinor, type Group } from './warnings'

export interface Mark {
  id: string
  start: number
  end: number
  /** място — само за показване след щракване, без постоянно оцветяване. */
  kind: 'важно' | 'дребно' | 'място'
}

export interface Marks {
  /** По поле: statementId, `${decisionId}-текст` и т.н. */
  fields: Map<string, Mark[]>
  /** По предупреждение: местата в протокола, в реда им. */
  places: Map<string, Place[]>
}

export interface Place {
  id: string
  /** Мястото е само по времето: самата дума не е намерена в черновата. */
  approximate?: boolean
}

// Изказванията рядко се сменят, а предупрежденията се търсят наново при всяка редакция.
const cache = new Map<string, Token[]>()
function tokens(text: string): Token[] {
  let found = cache.get(text)
  if (!found) {
    found = [...text.matchAll(/[\p{L}\p{N}]+/gu)].map((m) => ({ word: m[0].toLowerCase(), start: m.index, end: m.index + m[0].length }))
    if (cache.size > 3000) cache.clear()
    cache.set(text, found)
  }
  return found
}

/** Числото, както го чете sekretar/checks.py: „10 000“ е едно, водещите нули не се броят. */
function numberRanges(text: string, number: string): Range[] {
  return [...text.matchAll(/(?<!\d)\d{1,3}(?:[ \u00a0]\d{3})+(?!\d)|\d+/g)]
    .filter((m) => (m[0].replace(/\D/g, '').replace(/^0+/, '') || '0') === number)
    .map((m) => [m.index, m.index + m[0].length])
}

const wordRanges = (text: string, word: string): Range[] =>
  tokens(text).filter((t) => t.word === word.toLowerCase()).map((t) => [t.start, t.end])

const nearest = (ranges: Range[], at: number): Range | undefined =>
  ranges.length ? ranges.reduce((a, b) => (Math.abs(b[0] - at) < Math.abs(a[0] - at) ? b : a)) : undefined

/** Приблизително кой знак от изказването е казан в този момент — по дела на изречените думи. */
function positioner(p: Протокол, transcript: Transcript | null) {
  const spoken = (transcript?.words ?? []).map((w) => w.start)
  const before = (at: number) => {
    let [low, high] = [0, spoken.length]
    while (low < high) {
      const middle = (low + high) >> 1
      if (spoken[middle] < at) low = middle + 1
      else high = middle
    }
    return low
  }
  const starts = [...new Set(p.точки.flatMap((т) => т.изказвания.map((и) => parseTime(и.час) ?? -1)))]
    .filter((s) => s >= 0).sort((a, b) => a - b)
  const span = (час: string): Range => {
    const start = parseTime(час) ?? 0
    return [start, starts.find((s) => s > start) ?? Infinity]
  }
  const position = (час: string, text: string, at: number) => {
    const start = parseTime(час) ?? 0
    const first = before(start)
    const count = before(starts.find((s) => s > start) ?? Infinity) - first
    return count > 0 ? (Math.min(Math.max(before(at) - first, 0), count) / count) * text.length : 0
  }
  return { position, span }
}

// Търсенето по съседни думи е бавно за всяка буква; текстът на другите изказвания не се е променил.
const slots = new Map<string, Slot | undefined>()

export function findMarks(p: Протокол, warnings: string[], opinions: ЗаПреглед[], transcript: Transcript | null, checked: Set<string>): Marks {
  const fields = new Map<string, Mark[]>()
  const places = new Map<string, Place[]>()
  const { position, span } = positioner(p, transcript)

  // Провереното не се оцветява, но линкът му пак води до мястото.
  let done = false
  const mark = (field: string, [start, end]: Range, wanted: Mark['kind']): string => {
    const kind = done ? 'място' : wanted
    const list = fields.get(field) ?? []
    fields.set(field, list)
    const same = list.find((m) => m.start < end && start < m.end)
    if (same) {
      if (kind === 'важно' || same.kind === 'място') same.kind = kind
      return same.id
    }
    const id = `място-${field}-${start}`
    list.push({ id, start, end, kind })
    return id
  }

  /** Думата, казана около този момент. */
  const markTime = (т: Точка, i: number, at: number): string => {
    const и = т.изказвания[i]
    const words = tokens(и.резюме).map((t): Range => [t.start, t.end])
    const found = nearest(words, position(и.час, и.резюме, at))
    const field = statementId(т.номер, i)
    return found ? mark(field, found, 'място') : field
  }

  /** Мястото на казаното в този момент — по думите около него. */
  const slotAt = (и: Точка['изказвания'][number], said: string[], time: string, omitted = false): Slot | undefined => {
    if (!transcript || !said.length) return undefined
    const [from, to] = span(и.час)
    const key = [from, to, time, omitted, said.join(' '), transcript.words.length, и.резюме].join('|')
    if (!slots.has(key)) {
      if (slots.size > 3000) slots.clear()
      const at = parseTime(time) ?? 0
      const reach = Math.max(400, и.резюме.length * 0.15)
      slots.set(key, findSlot(tokens(и.резюме), transcript, said, at, [from, to], position(и.час, и.резюме, at), reach, omitted))
    }
    return slots.get(key)
  }

  /** Чутото при разпознаването: поправени имена, несигурни думи, изпуснат текст. */
  const locateHeard = (w: string, точка: Точка, own: number[]): Place[] => {
    const found: Place[] = []
    const add = (place: Place) => { if (!found.some((f) => f.id === place.id)) found.push(place) }
    const omitted = w.includes('изпуснат текст')
    for (const m of w.matchAll(/\[([\d:]+)\] „([^“]*)“(?: → „([^“]*)“)?/g)) {
      const name = m[3] !== undefined
      const said = tokens(m[3] ?? m[2]).map((t) => t.word)
      const kind = name || omitted ? 'важно' : 'дребно'
      let place: Place | undefined
      for (const i of own) {
        const и = точка.изказвания[i]
        const slot = slotAt(и, said, m[1], omitted)
        // Изпусната несигурна дума („Не“, „А“) не е за оцветяване; линкът пак води точно там.
        if (slot) place = { id: mark(statementId(точка.номер, i), slot.range, slot.missing && kind === 'дребно' ? 'място' : kind) }
        else if (name && said.some((word) => word.length > 2)) {
          // Съседните думи са други, но самото име е там.
          const range = nearest(said.flatMap((word) => (word.length > 2 ? wordRanges(и.резюме, word) : [])), position(и.час, и.резюме, parseTime(m[1]) ?? 0))
          if (range) place = { id: mark(statementId(точка.номер, i), range, kind) }
        }
        if (place) break
      }
      add(place ?? { id: markTime(точка, own[0], parseTime(m[1]) ?? 0), approximate: true })
    }
    return found
  }

  const locate = (w: string, group: Group): (string | Place)[] => {
    const точка = p.точки.find((т) => т.номер === warningPoint(p, w))
    if (!точка) return []
    const kind = isMinor(group) ? 'дребно' : 'важно'
    const all = (field: string, text: string | null, find: (text: string) => Range[]) =>
      find(text ?? '').map((r) => mark(field, r, kind))
    const inDecision = (k: number, find: (text: string) => Range[]) => {
      const id = decisionId(точка.номер, k)
      return [...all(`${id}-текст`, точка.решения[k].текст, find), ...all(`${id}-предложение`, точка.решения[k].предложение, find)]
    }

    const number = w.match(/числото „(\d+)“/)?.[1]
    const latin = w.match(/: (?:дума на латиница|смесени кирилица и латиница) „([^“]+)“/)?.[1]
    const dated = w.match(/годината в „([^“]+)“/)?.[1]
    const dateRanges = (t: string): Range[] => (dated ? t.split(dated).slice(0, -1) : []).map((_, i, parts) => {
      const at = parts.slice(0, i + 1).join(dated).length
      return [at, at + dated!.length]
    })
    const find = dated ? dateRanges : number ? (t: string) => numberRanges(t, number) : latin ? (t: string) => wordRanges(t, latin) : null

    const caseNumber = w.match(/номерът на дело „(\d+)“/)?.[1]
    if (caseNumber) {
      const ranges = (t: string) => numberRanges(t, caseNumber)
      return [
        ...all(`${pointId(точка.номер)}-обсъждане`, точка.обсъждане, ranges),
        ...точка.изказвания.flatMap((и, i) => all(statementId(точка.номер, i), и.резюме, ranges)),
        ...точка.решения.flatMap((_, k) => inDecision(k, ranges)),
      ]
    }

    const decision = w.match(/^Точка \d+, решение (\d+)/)
    if (decision) {
      const k = Number(decision[1]) - 1
      if (!точка.решения[k]) return []
      const found = find ? inDecision(k, find) : []
      return found.length ? found : [decisionId(точка.номер, k)]
    }
    const part = w.match(/^Точка \d+, (обсъждане|заглавие)/)?.[1] as 'обсъждане' | 'заглавие' | undefined
    if (part && find) {
      const found = all(`${pointId(точка.номер)}-${part}`, точка[part], find)
      return found.length ? found : [pointId(точка.номер)]
    }

    const час = w.match(/\[([\d:]+)\]/)?.[1]
    const own = точка.изказвания.flatMap((и, i) => (и.час === час ? [i] : []))
    if (!own.length) return [pointId(точка.номер)]
    const first = statementId(точка.номер, own[0])
    if (find) {
      const found = own.flatMap((i) => all(statementId(точка.номер, i), точка.изказвания[i].резюме, find))
      return found.length ? found : [first]
    }

    if (w.includes(': преслушайте [') || group === 'текст') {
      const heard = locateHeard(w, точка, own)
      if (heard.length) return heard
    }

    // „[час] „дума““ — всяка от своето място в изказването.
    if (group === 'думи') {
      const found: string[] = []
      for (const m of w.matchAll(/\[([\d:]+)\] „([^“]*)“/g)) {
        const words = tokens(m[2])
        if (!words.length) continue
        for (const i of own) {
          const text = точка.изказвания[i].резюме
          let at = position(точка.изказвания[i].час, text, parseTime(m[1]) ?? 0)
          const ids: string[] = []
          for (const { word } of words) {
            const range = nearest(wordRanges(text, word), at)
            if (!range) continue
            ids.push(mark(statementId(точка.номер, i), range, kind))
            at = range[1]
          }
          if (ids.length) {
            found.push(ids[0])
            break
          }
        }
      }
      return found.length ? [...new Set(found)] : [first]
    }
    const second = [...w.matchAll(/\[([\d:]+)\]/g)][1]?.[1]
    const at = parseTime(second ?? '')
    return [at === null ? first : { id: markTime(точка, own[0], at), approximate: true }]
  }

  for (const w of warnings) {
    done = checked.has(w)
    places.set(w, locate(w, groupOf(w)).map((x) => (typeof x === 'string' ? { id: x } : x)))
  }
  done = false
  for (const r of opinions) {
    const at = parseTime(r.час ?? '')
    const точка = r.час ? p.точки.find((т) => т.номер === pointAt(p, r.час!)) : undefined
    if (at === null || !точка) continue
    const own = p.точки.flatMap((т) => т.решения.map((реш, k) => ({ id: decisionId(т.номер, k), реш }))).find((d) => d.реш.текст === r.след)
    const i = точка.изказвания.findLastIndex((и) => (parseTime(и.час) ?? Infinity) <= at)
    places.set(opinionText(r), [own ? { id: own.id } : i < 0 ? { id: pointId(точка.номер) } : { id: markTime(точка, i, at), approximate: true }])
  }
  for (const list of fields.values()) list.sort((a, b) => a.start - b.start)
  return { fields, places }
}

/** Второто мнение като ред в списъка на точката. */
export const opinionText = (r: ЗаПреглед) => `[${r.час}] ${r.причина}${r.след ? ` „${r.след}“` : ''}`

/** От оцветеното място в черновата обратно към забележката. */
export const BackToWarning = createContext<(placeId: string) => void>(() => {})

/** Кои забележки са проверени и как се отбелязват. */
export const CheckedWarnings = createContext<{ checked: Set<string>; mark: ((warning: string, done: boolean) => void) | null }>(
  { checked: new Set(), mark: null })

const KEY = 'sekretar.оцветяване'
export const storedMarking = () => localStorage.getItem(KEY) !== 'не'
export const storeMarking = (on: boolean) => localStorage.setItem(KEY, on ? 'да' : 'не')
