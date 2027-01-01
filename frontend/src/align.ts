// Къде в черновата е дума от транскрипта — по думите около нея. Самата дума не стига: моделът често
// я сменя („Станимир Братоев“ → „Ценимир Братоев“) или изпуска.
import type { Transcript } from './api'

export interface Token { word: string; start: number; end: number }
export type Range = [number, number]
interface Heard { word: string; at: number }

/** Думи от транскрипта, които се гледат от всяка страна. */
const CONTEXT = 8
/** Най-много толкова думи в черновата могат да стоят на мястото на търсената. */
const MAX_SLOT = 4

const heardCache = new WeakMap<Transcript, Heard[]>()
function heardWords(transcript: Transcript): Heard[] {
  let found = heardCache.get(transcript)
  if (!found) {
    found = transcript.words.flatMap((w) => [...w.word.matchAll(/[\p{L}\p{N}]+/gu)].map((m) => ({ word: m[0].toLowerCase(), at: w.start })))
    heardCache.set(transcript, found)
  }
  return found
}

/** Първата дума, казана в този момент или след него. */
function indexAt(heard: Heard[], at: number): number {
  let [low, high] = [0, heard.length]
  while (low < high) {
    const middle = (low + high) >> 1
    if (heard[middle].at < at) low = middle + 1
    else high = middle
  }
  return low
}

/** Същата дума или друга нейна форма. */
function same(a: string, b: string): boolean {
  if (a === b) return true
  const short = Math.min(a.length, b.length)
  if (short < 5 || Math.abs(a.length - b.length) > 3) return false
  return a.slice(0, Math.max(4, short - 2)) === b.slice(0, Math.max(4, short - 2))
}

interface Side { score: number; count: number }

/** Колко от думите в context следват поред от draft[from] нататък (step 1) или назад (step -1). */
function follow(context: string[], draft: Token[], from: number, step: 1 | -1): Side {
  let [at, score, count] = [from, 0, 0]
  for (const word of context) {
    for (let skip = 0; skip <= 2; skip++) {
      const token = draft[at + skip * step]
      if (!token || !same(word, token.word)) continue
      score += word.length > 3 ? 1 : 0.5
      count++
      at += (skip + 1) * step
      break
    }
  }
  return { score, count }
}

/**
 * Кога започва текстът ``after`` на изказване, казано между ``from`` и ``to`` — по думите от двете страни на
 * мястото, където се дели. null — думите не се намират сигурно.
 */
export function splitTime(before: string, after: string, transcript: Transcript, from: number, to: number): number | null {
  const words = (text: string) => [...text.matchAll(/[\p{L}\p{N}]+/gu)].map((m) => m[0].toLowerCase())
  const [all, next] = [words(before), words(after)]
  const left = all.slice(-CONTEXT).reverse()
  const right = next.slice(0, CONTEXT)
  const said: Token[] = heardWords(transcript).filter((h) => h.at >= from && h.at < to).map((h) => ({ word: h.word, start: h.at, end: h.at }))
  const expected = (all.length / Math.max(1, all.length + next.length)) * said.length
  let best: { at: number; score: number } | undefined
  for (let i = 0; i < said.length; i++) {
    const r = follow(right, said, i, 1)
    if (r.count < Math.min(2, right.length)) continue
    const l = follow(left, said, i - 1, -1)
    // Двата къса се допират тук; от еднакво добри места — по-близкото до очакваното.
    const touching = (same(right[0], said[i].word) ? 1 : 0) + (i > 0 && left[0] && same(left[0], said[i - 1].word) ? 1 : 0)
    const score = l.score + r.score + touching - Math.abs(i - expected) / said.length
    if (l.count + r.count >= 3 && (!best || score > best.score)) best = { at: said[i].start, score }
  }
  return best && best.score >= 3 ? best.at : null
}

export interface Slot {
  /** Думите, които стоят на мястото; null — думата я няма, а range са съседните ѝ. */
  range: Range
  missing: boolean
}

/**
 * Мястото на дума, казана в момента `at`. Търси се само до `reach` знака от `near` и се приема само ако
 * съвпадат думи и от двете страни (или е в самото начало/край на изказването).
 */
export function findSlot(
  draft: Token[], transcript: Transcript, said: string[], at: number,
  [from, to]: Range, near: number, reach: number, omitted = false,
): Slot | undefined {
  const heard = heardWords(transcript)
  let first = -1
  for (let i = indexAt(heard, at - 1.5); i < heard.length && heard[i].at < at + 1.5; i++) {
    if (omitted ? heard[i].word === said[0] : said.every((w, k) => heard[i + k]?.word === w)) { first = i; break }
  }
  if (first < 0 && omitted) first = indexAt(heard, at - 0.5)
  if (first < 0 || first >= heard.length) return undefined
  const inside = (h: Heard) => h.at >= from && h.at < to
  const left = heard.slice(Math.max(0, first - CONTEXT), first).filter(inside).map((h) => h.word).reverse()
  const after = heard.slice(first + (omitted ? 1 : said.length), first + (omitted ? 400 : said.length + CONTEXT)).filter(inside).map((h) => h.word)

  let best: { a: number; b: number; score: number } | undefined
  const consider = (a: number, b: number, l: Side, r: Side) => {
    const start = draft[Math.max(a, 0)]
    const distance = Math.abs(start.start - near)
    if (distance > reach || l.count + r.count < 3 || l.score + r.score < 2) return
    // По две думи от всяка страна; само една стига, ако другата страна е сигурна. При изпуснат текст — не.
    const [fewer, total] = [Math.min(left.length > 2 ? l.count : 2, after.length > 2 ? r.count : 2), l.count + r.count]
    if (fewer < 1 || (fewer < 2 && (omitted || total < 4))) return
    // Всяка излишна дума в мястото и отдалечеността намаляват сигурността.
    const score = l.score + r.score - 0.4 * Math.abs(b - a - 1 - (omitted ? 0 : said.length)) - distance / reach
    if (!best || score > best.score) best = { a, b, score }
  }
  for (let a = -1; a < draft.length; a++) {
    // Самият съсед може също да е сменен, но поне една от двете най-близки думи трябва да е там.
    if (a >= 0 && !left.slice(0, 2).some((w) => same(w, draft[a].word))) continue
    if (a < 0 && left.length > 2) continue
    if (a >= 0 && Math.abs(draft[a].start - near) > reach) continue
    const l = a < 0 ? { score: 0, count: 0 } : follow(left, draft, a, -1)
    if (omitted) {
      // Краят на изпуснатото не е записан: следващите думи в черновата трябва да са казани по-късно.
      // „[неясно]“ на мястото на пропуска е от модела, не е казано.
      const b = draft[a + 1]?.word === 'неясно' ? a + 2 : a + 1
      const next = draft.slice(b, b + 5).map((t) => t.word)
      let r: Side = { score: 0, count: 0 }
      after.forEach((w, i) => {
        if (!next[0] || !same(w, next[0])) return
        const side = follow(next, after.slice(i, i + 8).map((word) => ({ word, start: 0, end: 0 })), 0, 1)
        if (side.score > r.score) r = side
      })
      consider(a, b, l, r)
      continue
    }
    for (let b = a + 1; b <= Math.min(draft.length, a + 1 + MAX_SLOT); b++) {
      if (b < draft.length && !after.slice(0, 2).some((w) => same(w, draft[b].word))) continue
      if (b === draft.length && after.length > 2) continue
      consider(a, b, l, b === draft.length ? { score: 0, count: 0 } : follow(after.slice(0, CONTEXT), draft, b, 1))
    }
  }
  if (!best) return undefined
  const { a, b } = best
  if (omitted || b === a + 1) {
    const [x, y] = [draft[Math.max(a, 0)], draft[Math.min(b, draft.length - 1)]]
    return { range: [x.start, y.end], missing: true }
  }
  const slot = draft.slice(a + 1, b)
  const exact = slot.filter((t) => said.includes(t.word))
  const shown = exact.length ? exact : slot
  return { range: [shown[0].start, shown[shown.length - 1].end], missing: false }
}
