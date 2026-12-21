// Типове и заявки към API-то (sekretar/api.py). Полетата на протокола са на
// български, както в схемата (sekretar/schema.py).

export interface Гласуване {
  за: number | null
  против: number | null
  въздържали: number | null
  единодушно: boolean
}

export interface Изказване {
  час: string
  говорител: string
  резюме: string
}

export interface Решение {
  текст: string
  предложение: string | null
  гласуване: Гласуване | null
  отговорник: string | null
  срок: string | null
}

export interface Точка {
  номер: number
  заглавие: string
  обсъждане: string
  изказвания: Изказване[]
  решения: Решение[]
}

export interface Протокол {
  орган: string
  дата: string
  присъстващи: string[]
  отсъстващи: string[]
  точки: Точка[]
}

export interface ЗаПреглед {
  id: string
  вид: 'поправка' | 'отхвърлена' | 'съмнение' | 'липсва'
  час: string | null
  говорител: string | null
  преди: string
  след: string | null
  причина: string | null
}

/** Напредък от работника (sekretar/jobs.py: report_progress). */
export interface JobProgressData {
  етап?: string
  токени?: number
  мислене?: number
  скорост?: number | null
  очаквани?: number | null
  знаци?: number
  опит?: number
  опити?: number
  част?: number
  части?: number
}

export interface Job {
  id: number
  kind: string
  status: string
  error: string | null
  progress: JobProgressData | null
  created_at: string
  started_at: string | null
  finished_at: string | null
}

export interface VersionSummary {
  version: number
  kind: string
  approved: boolean
  created_at: string
}

export interface Version extends VersionSummary {
  protocol: Протокол
  review: ЗаПреглед[]
  warnings: string[]
}

export interface Meeting {
  id: number
  organization: string
  organization_name: string
  date: string
  agenda: string[]
  present: string[] | null
  absent: string[]
  status: string
  created_at: string
  jobs: Job[]
  versions: VersionSummary[]
}

export interface Organization {
  id: number
  slug: string
  name: string
  glossary: string
}

export interface Word {
  word: string
  start: number
  end: number
  conf: number | null
  orig: string | null
}

export interface Turn {
  speaker: string
  start: number
  end: number
  text: string
}

export interface Transcript {
  text: string
  words: Word[]
  turns: Turn[]
}

export interface Identification {
  начало: number
  край: number
  клъстер: string
  име: string | null
  прилика: number
  разлика: number
  кандидат: string | null
}

export interface TranscriptOut {
  transcript: Transcript
  identification: Identification[]
  edited_at: string | null
}

export class ApiError extends Error {}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api${path}`, init)
  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`
    try {
      const body = await response.json()
      if (typeof body.detail === 'string') message = body.detail
      else if (body.detail) message = JSON.stringify(body.detail)
    } catch {
      // отговорът не е JSON — остава статусът
    }
    throw new ApiError(message)
  }
  return response.json() as Promise<T>
}

const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
})

export const api = {
  organizations: () => request<Organization[]>('/organizations'),
  createOrganization: (org: Omit<Organization, 'id'>) =>
    request<Organization>('/organizations', json('POST', org)),
  meetings: () => request<Meeting[]>('/meetings'),
  meeting: (id: number) => request<Meeting>(`/meetings/${id}`),
  createMeeting: (form: FormData) => request<Meeting>('/meetings', { method: 'POST', body: form }),
  transcript: (id: number) => request<TranscriptOut>(`/meetings/${id}/transcript`),
  saveTranscript: (id: number, transcript: Transcript) =>
    request<TranscriptOut>(`/meetings/${id}/transcript`, json('PUT', transcript)),
  protocol: (id: number, version?: number) =>
    request<Version>(`/meetings/${id}/protocol${version ? `?version=${version}` : ''}`),
  saveProtocol: (id: number, protocol: Протокол) =>
    request<Version>(`/meetings/${id}/protocol`, json('PUT', protocol)),
  approve: (id: number, version: number) =>
    request<Version>(`/meetings/${id}/protocol/${version}/approve`, { method: 'POST' }),
  redraft: (id: number) => request<Job>(`/meetings/${id}/draft`, { method: 'POST' }),
  retry: (jobId: number) => request<Job>(`/jobs/${jobId}/retry`, { method: 'POST' }),
}

export const recordingUrl = (id: number) => `/api/meetings/${id}/recording`
export const transcriptDownloadUrl = (id: number, format: 'docx' | 'txt' | 'srt') =>
  `/api/meetings/${id}/transcript/download?format=${format}`

/** Заседание, по което работникът още не е приключил. */
export const isBusy = (m: Meeting) => m.jobs.some((j) => j.status === 'чака' || j.status === 'работи')

/** Текущата задача на заседанието (работеща или първата чакаща). */
export const activeJob = (m: Meeting) =>
  m.jobs.find((j) => j.status === 'работи') ?? m.jobs.find((j) => j.status === 'чака')
