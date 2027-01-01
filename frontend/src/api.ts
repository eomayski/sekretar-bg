// Типове и заявки към API-то (sekretar/api.py). Полетата на протокола са на
// български, както в схемата (sekretar/schema.py).

/** Кой как е гласувал — отбелязва го секретарят. */
export interface Поименно {
  за: string[]
  против: string[]
  въздържали: string[]
}

export interface Гласуване {
  за: number | null
  против: number | null
  въздържали: number | null
  единодушно: boolean
  поименно: Поименно | null
}

export type ВидПротокол = 'резюме' | 'стенографски'

export const PROTOCOL_KINDS: [ВидПротокол, string][] = [
  ['стенографски', 'стенографски — пълните изказвания, почти дословно'],
  ['резюме', 'резюме — кратко обсъждане и по 1–2 изречения за изказване'],
]

export interface Изказване {
  час: string
  говорител: string
  /** В стенографски протокол — пълният текст. */
  резюме: string
}

export interface Решение {
  текст: string
  предложение: string | null
  гласуване: Гласуване | null
  отговорник: string | null
  срок: string | null
  /** Номер по регистъра на решенията, без датата. */
  номер: string | null
  /** Къде в записа е прието (няма го при старите чернови). */
  час: string | null
}

export interface Точка {
  номер: number
  заглавие: string
  обсъждане: string
  изказвания: Изказване[]
  решения: Решение[]
  /** Отбелязана от модела извън зададения дневен ред; чака преглед. */
  добавена: boolean
  /** Думите, с които председателят е преминал към добавената точка. */
  основание?: string | null
}

/** Какво в записа показва дали човекът е присъствал. */
export interface Trace {
  name: string
  member: boolean
  statements: number
  first: number | null
  present: { time: number; text: string }[]
  absent: { time: number; text: string }[]
}

export interface Протокол {
  вид: ВидПротокол
  орган: string
  дата: string
  присъстващи: string[]
  отсъстващи: string[]
  точки: Точка[]
}

export interface ЗаПреглед {
  id: string
  вид: 'поправка' | 'отхвърлена' | 'съмнение' | 'липсва' | 'второ мнение'
  час: string | null
  говорител: string | null
  преди: string
  след: string | null
  причина: string | null
  /** Отбелязано от секретаря като проверено. */
  прегледано?: boolean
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

export type AsrDevice = 'auto' | 'cuda' | 'cpu'

export const ASR_DEVICES: [AsrDevice, string][] = [
  ['auto', 'автоматично'],
  ['cuda', 'на видеокартата (бързо)'],
  ['cpu', 'на процесора (бавно, картата остава свободна)'],
]

/** Изборът за заседанието; липсващото е по общите настройки. */
export interface MeetingOptions {
  proofread?: boolean
  asr_device?: AsrDevice
  /** Черновата или проверката отива към външния модел — избира се изрично. */
  external_draft?: boolean
  external_check?: boolean
}

/** Общите настройки (sekretar/settings.py). Ключът не се връща — само откъде е. */
export interface Settings {
  base_url: string
  draft_model: string
  proofread_model: string
  proofread: boolean
  asr_device: AsrDevice
  /** Втори модел за реч проверява чутото (sekretar/second_listener.py). */
  second_listener: boolean
  key_source: string | null
  backend: string
  /** Втора папка за резервните копия. */
  backup_dir: string | null
  /** Избраната външна услуга; null — без външен модел. */
  external_service: string | null
  external_name: string | null
  external_model: string | null
  external_ready: boolean
  external_services: ExternalService[]
}

/** Външна услуга и запазеното за нея; ключът не се връща. */
export interface ExternalService {
  id: string
  name: string
  note: string | null
  url: string | null
  /** Адресът е известен и не се въвежда. */
  fixed: boolean
  key_set: boolean
  model: string | null
}

export interface BackupCopy {
  place: 'local' | 'second'
  name: string
  at: string
  size: number
}

interface CopyVersion {
  version: number | null
  saved_at: string | null
  approved: boolean
}

/** Едно заседание в копието и сега; null — няма го. */
export interface CopyMeeting {
  date: string
  organization: string
  copy: CopyVersion | null
  now: CopyVersion | null
}

export interface Backup {
  running: boolean
  progress: string | null
  local_dir: string
  local_at: string | null
  local_checked_at: string | null
  local_error: string | null
  count: number
  second_dir: string | null
  second_at: string | null
  second_error: string | null
  /** Папката я има, но на този диск още не е правено копие. */
  second_new: boolean
}

/** api_key: null — без промяна, празен — маха записания. */
export type SettingsIn = Omit<Settings, 'key_source' | 'backend' | 'external_name' | 'external_ready' | 'external_services'> & {
  external_url: string | null
  api_key: string | null
  external_key: string | null
}

export interface ServerModel {
  id: string
  loaded: boolean | null
}

export interface VersionSummary {
  version: number
  kind: string
  /** Носи списъка от втория модел: писана от модел или наследила изтрита чернова. */
  source: boolean
  model: string | null
  approved: boolean
  created_at: string
}

export interface Version extends VersionSummary {
  protocol: Протокол
  review: ЗаПреглед[]
  warnings: string[]
  /** Предупрежденията, отбелязани като проверени. */
  checked: string[]
}

/** Каквото го няма в записа и влиза само в изтегления протокол. */
export interface ДанниПротокол {
  номер: string
  заседание: 'редовно' | 'извънредно'
  начало: string
  край: string
  председател: string
  длъжност: string
  секретар: string
  длъжност_секретар: string
}

export interface Meeting {
  id: number
  organization: string
  organization_name: string
  date: string
  agenda: string[]
  present: string[] | null
  absent: string[]
  members: string[]
  protocol_kind: ВидПротокол
  status: string
  options: MeetingOptions | null
  details: ДанниПротокол
  created_at: string
  jobs: Job[]
  /** В последната версия на протокола; без протокол — в дневния ред. */
  points: number
  versions: VersionSummary[]
}

export interface Organization {
  id: number
  slug: string
  name: string
  glossary: string
  members: string[]
  protocol_kind: ВидПротокол
  /** Имената с гласов отпечатък. */
  voiceprints: string[]
}

export type OrganizationIn = Omit<Organization, 'id' | 'voiceprints'>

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

export interface VoiceSample {
  id: string
  source: string
  seconds: number
}

/** Човек с гласови проби (самите отпечатъци не се връщат). */
export interface Voice {
  name: string
  samples: VoiceSample[]
}

export interface Piece {
  start: number
  end: number
  text: string
}

/** Говорител от заседание с откъси за проба; предположението е по разговора. */
export interface MeetingSpeaker {
  speaker: string
  seconds: number
  pieces: Piece[]
  suggestion: { name: string; votes: number; quotes: Piece[] } | null
}

/** Предложение за друг говорител на едно изказване от транскрипта. */
export interface SpeakerChange {
  начало: number
  край: number
  сега: string
  предложено: string
  прилика: number
  текст: string
  гласове: string[]
}

export interface SpeakerChanges {
  /** Има сравнение за сегашния транскрипт. */
  ready: boolean
  changes: SpeakerChange[]
  without_voice: string[]
}

/** Версия на втория модел за реч (bgmasr-tiny). */
export interface AsrModel {
  name: string
  version: number
  bits: number
  size: number
}

export interface AsrInstalled {
  ready: boolean
  chosen: string | null
  models: AsrModel[]
}

export interface AsrPublished {
  /** Последната версия е по-нова от изтеглените. */
  newer: boolean
  /** Публикуваните версии, които не са изтеглени; най-новата е първа. */
  files: AsrModel[]
  /** Променените файлове на основния bgmasr; null — не може да се сравни. */
  main_changed: string[] | null
  main_date: string
}

export class ApiError extends Error {
  status: number
  constructor(message: string, status: number) {
    super(message)
    this.status = status
  }
}

/** Базата не може да се ползва (sekretar/recovery.py). */
export interface Problem {
  kind: string
  text: string
  details: string
  actions: ('рестарт' | 'копие' | 'нулиране')[]
}

export interface Health {
  state: 'ok' | 'recovery'
  /** Сменя се при всяко пускане на API-то. */
  instance: string
  can_restart: boolean
  problem: Problem | null
}

interface Done {
  restarting: boolean
  missing_recordings: string[]
}

export const DATABASE_PROBLEM = 'database-problem'

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api${path}`, init)
  if (!response.ok) {
    let message = `${response.status} ${response.statusText}`
    try {
      const body = await response.json()
      if (body.recovery) window.dispatchEvent(new CustomEvent<Problem>(DATABASE_PROBLEM, { detail: body.recovery }))
      if (typeof body.detail === 'string') message = body.detail
      else if (body.detail) message = JSON.stringify(body.detail)
    } catch {
      // отговорът не е JSON — остава статусът
    }
    throw new ApiError(message, response.status)
  }
  return response.json() as Promise<T>
}

const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
})

export const api = {
  health: () => request<Health>('/health'),
  restart: (force: boolean) => request<Done>('/restart', json('POST', { force })),
  recoverFromCopy: ({ place, name }: BackupCopy) => request<Done>('/recovery/restore', json('POST', { place, name })),
  resetDatabase: () => request<Done>('/recovery/reset', json('POST', { confirm: 'нулирай' })),
  settings: () => request<Settings>('/settings'),
  saveSettings: (settings: SettingsIn) => request<Settings>('/settings', json('PUT', settings)),
  asrModels: () => request<AsrInstalled>('/asr-models'),
  asrPublished: () => request<AsrPublished>('/asr-models/published'),
  chooseAsrModel: (name: string) => request<AsrInstalled>(`/asr-models/${name}`, { method: 'PUT' }),
  removeOtherAsrModels: (keep: string) => request<AsrInstalled>(`/asr-models?keep=${keep}`, { method: 'DELETE' }),
  backup: () => request<Backup>('/backup'),
  makeBackup: (newDisk: boolean) => request<Backup>(`/backup?new_disk=${newDisk}`, { method: 'POST' }),
  copies: () => request<BackupCopy[]>('/backup/copies'),
  compareCopy: (copy: BackupCopy) => request<CopyMeeting[]>(`/backup/copies/${copy.place}/${copy.name}`),
  restoreCopy: ({ place, name }: BackupCopy) => request<Backup>('/backup/restore', json('POST', { place, name })),
  serverModels: (external = false) => request<ServerModel[]>(`/settings/models${external ? '?external=true' : ''}`),
  organizations: () => request<Organization[]>('/organizations'),
  createOrganization: (org: OrganizationIn) => request<Organization>('/organizations', json('POST', org)),
  updateOrganization: (org: OrganizationIn) =>
    request<Organization>(`/organizations/${org.slug}`, json('PUT', org)),
  voices: (slug: string) => request<Voice[]>(`/organizations/${slug}/voices`),
  addVoice: (slug: string, form: FormData) =>
    request<Voice[]>(`/organizations/${slug}/voices`, { method: 'POST', body: form }),
  addVoiceFromMeeting: (
    slug: string,
    sample: { name: string; meeting_id: number; spans: [number, number][]; force: boolean },
  ) => request<Voice[]>(`/organizations/${slug}/voices/from-meeting`, json('POST', sample)),
  deleteVoice: (slug: string, id: string) =>
    request<Voice[]>(`/organizations/${slug}/voices/${id}`, { method: 'DELETE' }),
  attendance: (meetingId: number) => request<Trace[]>(`/meetings/${meetingId}/attendance`),
  speakers: (meetingId: number) => request<MeetingSpeaker[]>(`/meetings/${meetingId}/speakers`),
  speakerChanges: (id: number) => request<SpeakerChanges>(`/meetings/${id}/speakers/changes`),
  identifySpeakers: (id: number) => request<Job>(`/meetings/${id}/speakers/identify`, { method: 'POST' }),
  applySpeakers: (id: number, chosen: Pick<SpeakerChange, 'начало' | 'сега' | 'предложено'>[]) =>
    request<Meeting>(`/meetings/${id}/speakers/apply`, json('POST', chosen)),
  meetings: () => request<Meeting[]>('/meetings'),
  meeting: (id: number) => request<Meeting>(`/meetings/${id}`),
  createMeeting: (form: FormData) => request<Meeting>('/meetings', { method: 'POST', body: form }),
  transcript: (id: number) => request<TranscriptOut>(`/meetings/${id}/transcript`),
  saveTranscript: (id: number, transcript: Transcript) =>
    request<TranscriptOut>(`/meetings/${id}/transcript`, json('PUT', transcript)),
  protocol: (id: number, version?: number) =>
    request<Version>(`/meetings/${id}/protocol${version ? `?version=${version}` : ''}`),
  /** С ``base`` презаписва последната редакция, без него прави нова. */
  saveProtocol: (id: number, protocol: Протокол, base?: VersionSummary) =>
    request<Version>(
      `/meetings/${id}/protocol${base ? `?${new URLSearchParams({ base: String(base.version), saved_at: base.created_at })}` : ''}`,
      json('PUT', protocol),
    ),
  deleteVersion: (id: number, version: number) =>
    request<Meeting>(`/meetings/${id}/protocol/${version}`, { method: 'DELETE' }),
  saveAgenda: (id: number, agenda: string) => request<Meeting>(`/meetings/${id}/agenda`, json('PUT', { agenda })),
  redoPoints: (id: number, external: boolean) => request<Job>(`/meetings/${id}/points`, json('POST', { external })),
  secondOpinion: (id: number, external: boolean) => request<Job>(`/meetings/${id}/second-opinion`, json('POST', { external })),
  restyleProtocol: (id: number, protocol: Протокол) =>
    request<Протокол>(`/meetings/${id}/protocol/restyle`, json('POST', protocol)),
  saveDetails: (id: number, details: ДанниПротокол) =>
    request<ДанниПротокол>(`/meetings/${id}/details`, json('PUT', details)),
  publicNames: (id: number, version: number) => request<Име[]>(`/meetings/${id}/protocol/names?version=${version}`),
  choosePublicName: (id: number, version: number, choice: { име: string; избор: 'пълно' | 'съкрати' | null; винаги: boolean }) =>
    request<Име[]>(`/meetings/${id}/protocol/names?version=${version}`, json('PUT', choice)),
  approve: (id: number, version: number) =>
    request<Version>(`/meetings/${id}/protocol/${version}/approve`, { method: 'POST' }),
  markReviewed: (id: number, version: number, index: number, done: boolean) =>
    request<ЗаПреглед>(`/meetings/${id}/protocol/${version}/review/${index}`, json('PUT', { done })),
  markChecked: (id: number, version: number, warning: string, done: boolean) =>
    request<string[]>(`/meetings/${id}/protocol/${version}/checked`, json('PUT', { warning, done })),
  redraft: (id: number, choice: { proofread: boolean | null; external_draft: boolean; external_check: boolean }) =>
    request<Job>(`/meetings/${id}/draft`, json('POST', choice)),
  retry: (jobId: number) => request<Job>(`/jobs/${jobId}/retry`, { method: 'POST' }),
}

/** Ред от списъка за версията за публикуване (sekretar/public_version.py). */
export type Име = {
  име: string
  става: string
  вид: 'име' | 'данни' | 'дума'
  съкратено: boolean
  избор: 'заседание' | 'организация' | null
  брой: number
  пример: string
  съименник: boolean
}

export const recordingUrl = (id: number) => `/api/meetings/${id}/recording`
export const protocolDownloadUrl = (id: number, version: number, scope: 'пълен' | 'решения', forPublic: boolean) =>
  `/api/meetings/${id}/protocol/download?version=${version}&scope=${encodeURIComponent(scope)}${forPublic ? '&public=true' : ''}`
export const transcriptDownloadUrl = (id: number, format: 'docx' | 'txt' | 'srt') =>
  `/api/meetings/${id}/transcript/download?format=${format}`

/** Заседание, по което работникът още не е приключил. */
export const isBusy = (m: Meeting) => m.jobs.some((j) => j.status === 'чака' || j.status === 'работи')

/** Текущата задача на заседанието (работеща или първата чакаща). */
export const activeJob = (m: Meeting) =>
  m.jobs.find((j) => j.status === 'работи') ?? m.jobs.find((j) => j.status === 'чака')
