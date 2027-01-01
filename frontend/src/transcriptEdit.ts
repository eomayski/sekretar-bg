// Ръчни поправки в транскрипта, без да се губят времената на думите.
import type { Transcript, Turn, Word } from './api'

// Под тази увереност думата е за проверка — вероятно е разпозната грешно.
export const LOW_CONF = 0.5

export const isLowConf = (w: Word) => w.conf !== null && w.conf < LOW_CONF

/**
 * Дума за преслушване: несигурна, а при ``withFixed`` и сменена от KenLM
 * (повечето смени са верни поправки на правописа — затова не по подразбиране).
 */
export const needsCheck = (w: Word, withFixed = false) => isLowConf(w) || (withFixed && w.orig !== null)

/** Индексът на последния елемент с ``start <= time`` (или -1). */
export function lastStarted(items: { start: number }[], time: number): number {
  let lo = 0
  let hi = items.length - 1
  let found = -1
  while (lo <= hi) {
    const mid = (lo + hi) >> 1
    if (items[mid].start <= time) {
      found = mid
      lo = mid + 1
    } else hi = mid - 1
  }
  return found
}

/** Интервалът [от, до) в ``transcript.words`` за всяко изказване (bgmasr дава думите в общ списък). */
export function turnRanges(transcript: Transcript): Array<[number, number]> {
  const ranges: Array<[number, number]> = transcript.turns.map(() => [0, 0])
  let t = 0
  let from = 0
  transcript.words.forEach((word, i) => {
    while (t < transcript.turns.length - 1 && word.start >= transcript.turns[t + 1].start) {
      ranges[t] = [from, i]
      from = i
      t++
    }
  })
  if (transcript.turns.length) ranges[t] = [from, transcript.words.length]
  for (let k = t + 1; k < ranges.length; k++) ranges[k] = [transcript.words.length, transcript.words.length]
  return ranges
}

const norm = (s: string) => s.toLowerCase().replace(/[^\p{L}\p{N}]/gu, '')

/**
 * Думите след поправка на текста ``old``: подравняване по разстояние на
 * Левенщайн между думите. Запазените думи пазят времената си, сменените
 * заемат времената на старите и се смятат за проверени, вмъкнатите получават
 * време между съседите си.
 */
export function realign(old: Word[], text: string, fallbackStart: number): Word[] {
  const tokens = text.split(/\s+/).filter(Boolean)
  const n = old.length
  const m = tokens.length
  const width = m + 1
  const d = new Uint32Array((n + 1) * width)
  for (let i = 0; i <= n; i++) d[i * width] = i
  for (let j = 0; j <= m; j++) d[j] = j
  for (let i = 1; i <= n; i++) {
    const a = norm(old[i - 1].word)
    for (let j = 1; j <= m; j++) {
      const cost = a === norm(tokens[j - 1]) ? 0 : 1
      d[i * width + j] = Math.min(d[(i - 1) * width + j - 1] + cost, d[(i - 1) * width + j] + 1, d[i * width + j - 1] + 1)
    }
  }

  // Обратен ход: за всяка нова дума — коя стара дума заменя (или null).
  const pairs: Array<[Word | null, string]> = []
  let i = n
  let j = m
  while (i > 0 || j > 0) {
    if (i > 0 && j > 0) {
      const cost = norm(old[i - 1].word) === norm(tokens[j - 1]) ? 0 : 1
      if (d[i * width + j] === d[(i - 1) * width + j - 1] + cost) {
        pairs.push([old[i - 1], tokens[j - 1]])
        i--
        j--
        continue
      }
    }
    if (i > 0 && d[i * width + j] === d[(i - 1) * width + j] + 1) i--
    else {
      pairs.push([null, tokens[j - 1]])
      j--
    }
  }
  pairs.reverse()

  const out: Word[] = []
  pairs.forEach(([source, token], k) => {
    if (source) {
      const same = norm(source.word) === norm(token)
      // Само пунктуация — думата остава за проверка; иначе я е поправил човек.
      out.push(same ? { ...source, word: token } : { ...source, word: token, conf: 1, orig: null })
      return
    }
    const next = pairs.slice(k + 1).find(([s]) => s)?.[0]
    const prev = out.at(-1)
    const start = prev?.end ?? next?.start ?? old[0]?.start ?? fallbackStart
    out.push({ word: token, start, end: next ? Math.max(start, next.start) : start, conf: 1, orig: null })
  })
  return out
}

/** Транскрипт с поправен текст на думите ``[from, to)`` от изказване ``turn``. */
export function editWords(transcript: Transcript, turn: number, from: number, to: number, text: string): Transcript {
  const ranges = turnRanges(transcript)
  const [start, end] = ranges[turn]
  const turns = transcript.turns.map((t) => ({ ...t }))
  let words = transcript.words
  if (start === end) {
    // Изказване без тайминг по думи — сменя се само текстът.
    turns[turn].text = text.trim()
  } else {
    const replaced = realign(words.slice(start + from, start + to), text, turns[turn].start)
    words = [...words.slice(0, start + from), ...replaced, ...words.slice(start + to)]
    const newEnd = end - (to - from) + replaced.length
    turns[turn].text = words.slice(start, newEnd).map((w) => w.word).join(' ')
  }
  return { ...transcript, words, turns, text: turns.map((t) => t.text).join(' ') }
}

const joined = (turns: Turn[]) => turns.map((t) => t.text).join(' ')

/** Второто изказване започва от дума ``at`` на изказване ``turn``; думите пазят времената си. */
export function splitTurn(transcript: Transcript, turn: number, at: number): Transcript {
  const [from, to] = turnRanges(transcript)[turn]
  const old = transcript.turns[turn]
  let words = transcript.words
  const tokens = from === to ? old.text.split(/\s+/).filter(Boolean) : words.slice(from, to).map((w) => w.word)
  if (at <= 0 || at >= tokens.length) return transcript
  let start: number
  let end: number
  if (from === to) {
    // Без тайминг по думи моментът е приблизителен — според дела на текста.
    start = end = old.start + ((old.end - old.start) * at) / tokens.length
  } else {
    const before = words[from + at - 1]
    // Вмъкнатите от човек думи може да започват в един и същи момент, а думите се делят по началото си.
    start = Math.max(words[from + at].start, before.start + 0.01)
    end = Math.min(Math.max(before.end, before.start), start)
    words = words.map((w, i) => (i >= from + at && i < to && w.start < start ? { ...w, start, end: Math.max(w.end, start) } : w))
  }
  const turns = transcript.turns.slice()
  turns.splice(turn, 1,
    { ...old, end, text: tokens.slice(0, at).join(' ') },
    { ...old, start, end: Math.max(old.end, start), text: tokens.slice(at).join(' ') })
  return { ...transcript, words, turns, text: joined(turns) }
}

/** Слива изказването с предишното; остава говорителят на предишното. */
export function mergeTurn(transcript: Transcript, turn: number): Transcript {
  if (turn < 1) return transcript
  const [into, from] = [transcript.turns[turn - 1], transcript.turns[turn]]
  const turns = transcript.turns.slice()
  turns.splice(turn - 1, 2, { ...into, end: Math.max(into.end, from.end), text: [into.text, from.text].filter(Boolean).join(' ') })
  return { ...transcript, turns, text: joined(turns) }
}

/** Сменя говорителя само на това изказване. */
export const setSpeaker = (transcript: Transcript, turn: number, speaker: string): Transcript =>
  ({ ...transcript, turns: transcript.turns.map((t, i) => (i === turn ? { ...t, speaker } : t)) })

/** Отбелязва дума като проверена (вярна е, макар и несигурна за ASR). */
export function confirmWord(transcript: Transcript, index: number): Transcript {
  const words = transcript.words.slice()
  words[index] = { ...words[index], conf: 1, orig: null }
  return { ...transcript, words }
}

/** Сменя етикета на говорител във всички изказвания на транскрипта. */
export function renameSpeaker(transcript: Transcript, label: string, name: string): Transcript {
  return { ...transcript, turns: transcript.turns.map((t) => (t.speaker === label ? { ...t, speaker: name } : t)) }
}
