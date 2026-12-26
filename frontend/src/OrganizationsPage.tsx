import { useEffect, useState, type FormEvent } from 'react'
import { api, PROTOCOL_KINDS, type Organization, type ВидПротокол } from './api'
import { VoicesPanel } from './VoicesPanel'

/** Организациите с членовете и речника им; #/organizations/new отваря празна форма. */
export function OrganizationsPage({ startNew }: { startNew: boolean }) {
  const [orgs, setOrgs] = useState<Organization[] | null>(null)
  const [editing, setEditing] = useState<string | null>(null)
  const [creating, setCreating] = useState(startNew)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    api.organizations().then(setOrgs, (e: Error) => setError(e.message))
  }, [])

  const saved = (org: Organization) => {
    setOrgs((all) => (all?.some((o) => o.id === org.id) ? all.map((o) => (o.id === org.id ? org : o)) : [...(all ?? []), org]))
    setEditing(null)
    setCreating(false)
  }

  return (
    <main className="page">
      <div className="page-head">
        <h1>Организации</h1>
        {!creating && <button className="primary" onClick={() => setCreating(true)}>Нова организация</button>}
      </div>
      {error && <p className="error">{error}</p>}
      {creating && <OrganizationForm onSaved={saved} onCancel={() => setCreating(false)} />}
      {orgs === null && !error && <p className="muted">Зареждане…</p>}
      {orgs?.map((org) =>
        editing === org.slug ? (
          <OrganizationForm key={org.id} organization={org} onSaved={saved} onCancel={() => setEditing(null)} />
        ) : (
          <OrganizationCard key={org.id} org={org} onEdit={() => setEditing(org.slug)} onVoices={(voiceprints) =>
            setOrgs((all) => all?.map((o) => (o.id === org.id ? { ...o, voiceprints } : o)) ?? all)} />
        ),
      )}
    </main>
  )
}

function OrganizationCard({ org, onEdit, onVoices }: {
  org: Organization
  onEdit: () => void
  onVoices: (names: string[]) => void
}) {
  // Отвореният панел за проби: за кого (празно — още не е избран) или затворен.
  const [sampling, setSampling] = useState<string | null>(null)
  const members = org.members ?? []
  const voices = org.voiceprints ?? []
  const strangers = voices.filter((name) => !members.includes(name))
  return (
    <section className="card">
      <div className="page-head">
        <h2>{org.name} <span className="hint small">{org.slug}</span></h2>
        <div className="actions">
          {sampling === null && <button onClick={() => setSampling('')}>Гласови проби</button>}
          <button onClick={onEdit}>Редактирай</button>
        </div>
      </div>
      <p className="muted small">Протокол: {org.protocol_kind}</p>
      {members.length === 0 ? (
        <p className="muted">Няма въведени членове.</p>
      ) : (
        <>
          <p className="muted small">
            {members.length} членове, {members.filter((m) => voices.includes(m)).length} с гласов отпечатък
          </p>
          <ul className="members">
            {members.map((name) => (
              <li key={name}>
                {name}
                {voices.includes(name)
                  ? <span className="badge ok">глас</span>
                  : <button className="small" onClick={() => setSampling(name)} aria-label={`Добави глас на ${name}`}>+ глас</button>}
              </li>
            ))}
          </ul>
        </>
      )}
      {strangers.length > 0 && (
        <p className="muted small">Гласов отпечатък без член с това име: {strangers.join(', ')}</p>
      )}
      {sampling !== null && (
        <VoicesPanel key={sampling} org={org} initialName={sampling} onChange={onVoices} onClose={() => setSampling(null)} />
      )}
    </section>
  )
}

/** Нова организация или редакция на съществуваща (краткото име не се сменя). */
export function OrganizationForm({ organization, title, onSaved, onCancel }: {
  organization?: Organization
  title?: string
  onSaved: (org: Organization) => void
  onCancel?: () => void
}) {
  const [error, setError] = useState<string | null>(null)
  const [saving, setSaving] = useState(false)

  const submit = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault()
    const form = new FormData(event.currentTarget)
    const body = {
      slug: organization?.slug ?? String(form.get('slug')),
      name: String(form.get('name')),
      members: String(form.get('members')).split('\n'),
      glossary: String(form.get('glossary')),
      protocol_kind: String(form.get('protocol_kind')) as ВидПротокол,
    }
    setSaving(true)
    setError(null)
    try {
      onSaved(await (organization ? api.updateOrganization(body) : api.createOrganization(body)))
    } catch (e) {
      setError((e as Error).message)
      setSaving(false)
    }
  }

  return (
    <form className="card form" onSubmit={submit}>
      <h2>{title ?? (organization ? organization.name : 'Нова организация')}</h2>
      <label>
        Наименование
        <input name="name" required defaultValue={organization?.name} placeholder="Общински съвет – Пловдив" />
      </label>
      {!organization && (
        <label>
          Кратко име <span className="hint">— малки латински букви, цифри и тире; после не се сменя</span>
          <input name="slug" required pattern="[a-z0-9][a-z0-9\-]*" placeholder="os-plovdiv" />
        </label>
      )}
      <label>
        Вид на протокола <span className="hint">— важи за следващите чернови</span>
        <select name="protocol_kind" defaultValue={organization?.protocol_kind ?? 'резюме'}>
          {PROTOCOL_KINDS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select>
      </label>
      <label>
        Членове <span className="hint">— име и фамилия, по един на ред</span>
        <textarea name="members" rows={8} defaultValue={organization?.members?.join('\n')} />
      </label>
      <label>
        Речник{' '}
        <span className="hint">
          — термини и други имена, по един на ред. Ако дума се разпознава грешно: „правилно | грешно1, грешно2“
        </span>
        <textarea name="glossary" rows={6} defaultValue={organization?.glossary} />
      </label>
      {error && <p className="error">{error}</p>}
      <div className="dialog-actions">
        {onCancel && <button type="button" onClick={onCancel}>Отказ</button>}
        <button className="primary" disabled={saving}>{saving ? 'Запазване…' : 'Запази'}</button>
      </div>
    </form>
  )
}
