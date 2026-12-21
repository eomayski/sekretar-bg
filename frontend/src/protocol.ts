// Помощни функции върху протокола и транскрипта.
import type { Протокол } from './api'

/** Етикет на неразпознат глас от diarization (`SPEAKER_08`). */
export const isUnknownVoice = (speaker: string) => /^SPEAKER_\d+$/.test(speaker)

/** id на изказване в редактора — за прехвърляне от транскрипта. */
export const statementId = (номер: number, i: number) => `изказване-${номер}-${i}`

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
