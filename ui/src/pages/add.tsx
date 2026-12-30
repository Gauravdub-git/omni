import { cn } from 'cn'
import { useState, type ReactNode } from 'react'

import { attempt } from '@/components/actions'
import { DefinitionEditor, StorageChoice, type FieldErrors } from '@/components/definition-editor'
import { FolderPicker } from '@/components/folder-picker'
import { Needs } from '@/components/needs'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { api, ApiError } from '@/lib/api'
import { blankService, fullDefinition, installable } from '@/lib/format'
import { putProject, reload } from '@/lib/live'
import { Link, navigate } from '@/lib/router'
import type { Definition, Found, ImportResult, Inspection, Mode, Project, ServiceDef, Snapshot } from '@/lib/types'

interface Candidate {
  path: string
  name: string
  kinds: string[]
  registered: boolean
}

export function AddProject({ snapshot }: { snapshot: Snapshot }) {
  const [many, setMany] = useState(() => location.search.includes('many'))
  const [found, setFound] = useState<Inspection | null>(null)
  if (found && !found.registered) return <ReviewStep key={found.root} found={found} onBack={() => setFound(null)} />
  return (
    <div className="grid max-w-3xl gap-8">
      <div>
        <h1>{many ? 'Add a folder of projects' : 'Add a project'}</h1>
        <p className="mt-2 max-w-[62ch] text-soft">
          {many
            ? 'Choose the folder that holds them. Omni lists the projects it recognises, and adds the ones you tick in one go, each with its own ports.'
            : 'Give Omni the folder. It works out what to run, on which ports, and what has to be installed. Nothing is started or changed until you say so.'}
        </p>
      </div>
      <div role="tablist" aria-label="How many" className="flex w-fit gap-1 rounded-md bg-rail p-1">
        {[
          [false, 'One project'],
          [true, 'A folder of projects'],
        ].map(([value, label]) => (
          <button
            key={String(value)}
            type="button"
            role="tab"
            aria-selected={many === value}
            onClick={() => setMany(value as boolean)}
            className={cn(
              'rounded-sm px-4 py-1.5 outline-none focus-visible:ring-2 focus-visible:ring-ring',
              many === value ? 'bg-raised font-semibold' : 'text-soft hover:text-foreground',
            )}
          >
            {label as string}
          </button>
        ))}
      </div>
      {many ? <Many snapshot={snapshot} /> : <One onFound={setFound} registered={found?.registered ?? null} />}
    </div>
  )
}

/** A path field with a Browse button beside it. Pasting a path is the quickest way in. */
function FolderField({ busy, label, action, onSubmit }: { busy: boolean; label: string; action: string; onSubmit: (path: string) => void }) {
  const [path, setPath] = useState('')
  const [picking, setPicking] = useState(false)
  return (
    <form
      className="grid gap-2.5 overflow-hidden rounded-lg border border-line bg-panel p-6"
      onSubmit={(e) => {
        e.preventDefault()
        if (path.trim()) onSubmit(path.trim().replace(/^"|"$/g, ''))
      }}
    >
      <label htmlFor="folder" className="font-semibold">{label}</label>
      <div className="flex flex-wrap gap-2">
        <Input
          id="folder"
          autoFocus
          className="code h-11 min-w-0 flex-1 text-base"
          value={path}
          onChange={(e) => setPath(e.target.value)}
          placeholder="E:\Projects\shop"
          spellCheck={false}
        />
        <Button type="button" size="lg" variant="outline" className="h-11" disabled={busy} onClick={() => setPicking(true)}>
          Browse
        </Button>
        <Button type="submit" size="lg" className="h-11" disabled={!path.trim() || busy}>
          {busy ? 'Reading the folder' : action}
        </Button>
      </div>
      <FolderPicker
        open={picking}
        onOpenChange={setPicking}
        onPick={(p) => {
          setPath(p)
          onSubmit(p)
        }}
      />
    </form>
  )
}

function One({ onFound, registered }: { onFound: (found: Inspection) => void; registered: Inspection['registered'] }) {
  const [busy, setBusy] = useState(false)
  return (
    <div className="grid gap-4">
      <FolderField
        busy={busy}
        label="Project folder"
        action="Work it out"
        onSubmit={async (folder) => {
          setBusy(true)
          const result = await attempt(api.post<Inspection>('/inspect', { path: folder }))
          setBusy(false)
          if (result) onFound(result)
        }}
      />
      {registered && (
        <p>
          That folder is already in Omni as{' '}
          <Link className="word" href={`/projects/${registered.id}`}>
            {registered.name}
          </Link>
          .
        </p>
      )}
    </div>
  )
}

function Many({ snapshot }: { snapshot: Snapshot }) {
  const [busy, setBusy] = useState(false)
  const [list, setList] = useState<{ folder: string; items: Candidate[] } | null>(null)
  const [ticked, setTicked] = useState<Set<string>>(new Set())
  const [results, setResults] = useState<ImportResult[] | null>(null)
  const [install, setInstall] = useState(true)

  const scan = async (folder: string) => {
    setBusy(true)
    setResults(null)
    const items = await attempt(api.post<Candidate[]>('/scan', { path: folder }))
    setBusy(false)
    if (!items) return
    setList({ folder, items })
    setTicked(new Set(items.filter((i) => !i.registered).map((i) => i.path)))
  }
  const add = async () => {
    setBusy(true)
    const reply = await attempt(api.post<{ results: ImportResult[] }>('/import', { paths: [...ticked], setup: install }))
    setBusy(false)
    if (!reply) return
    setResults(reply.results)
    void reload()
  }

  if (results)
    return (
      <section className="grid gap-5">
        <h2>
          Added {results.filter((r) => r.id).length} of {results.length}
        </h2>
        <ul className="divide-y divide-line overflow-hidden rounded-lg border border-line bg-panel [&>li]:px-6">
          {results.map((r) => (
            <li key={r.path} className="grid gap-0.5 py-3">
              {r.id ? (
                <Link className="word w-fit text-lg" href={`/projects/${r.id}`}>
                  {r.name}
                </Link>
              ) : (
                <span className="text-lg">{r.name}</span>
              )}
              <span className={cn('text-sm', r.error ? 'text-warm' : 'text-soft')}>
                {r.error ?? `${r.services} ${r.services === 1 ? 'service' : 'services'}${r.installing ? ', installing what it needs' : ''}`}
              </span>
            </li>
          ))}
        </ul>
        <div className="flex gap-3">
          <Button onClick={() => navigate('/')}>See your projects</Button>
          <Button variant="outline" onClick={() => (setResults(null), setList(null))}>
            Add more
          </Button>
        </div>
      </section>
    )

  const fresh = list?.items.filter((i) => !i.registered) ?? []
  return (
    <div className="grid gap-6">
      <FolderField busy={busy} label="Folder that holds your projects" action="Look inside" onSubmit={scan} />
      {list &&
        (list.items.length ? (
          <section className="grid gap-4">
            <div className="flex flex-wrap items-baseline justify-between gap-3">
              <h2>
                {list.items.length} found in <span className="code font-normal">{list.folder}</span>
              </h2>
              {fresh.length > 1 && (
                <button
                  type="button"
                  className="word text-sm"
                  onClick={() => setTicked(ticked.size === fresh.length ? new Set() : new Set(fresh.map((i) => i.path)))}
                >
                  {ticked.size === fresh.length ? 'Untick all' : 'Tick all'}
                </button>
              )}
            </div>
            <ul className="divide-y divide-line overflow-hidden rounded-lg border border-line bg-panel [&>li]:px-6">
              {list.items.map((item) => (
                <li key={item.path}>
                  <label className={cn('flex items-center gap-4 py-3', item.registered ? 'opacity-60' : 'cursor-pointer')}>
                    <Checkbox
                      disabled={item.registered}
                      checked={item.registered || ticked.has(item.path)}
                      onCheckedChange={(on) => {
                        const next = new Set(ticked)
                        if (on) next.add(item.path)
                        else next.delete(item.path)
                        setTicked(next)
                      }}
                    />
                    <span className="min-w-0 flex-1">
                      <span className="block text-lg">{item.name}</span>
                      <span className="code block truncate text-sm text-soft" title={item.path}>
                        {item.path}
                      </span>
                    </span>
                    <span className="text-sm text-soft">{item.registered ? 'Already in Omni' : item.kinds.join(', ')}</span>
                  </label>
                </li>
              ))}
            </ul>
            <label className="flex items-center gap-3">
              <Checkbox checked={install} onCheckedChange={(on) => setInstall(!!on)} />
              Install what each one needs (Python packages go into a .venv inside each project)
            </label>
            <Button size="lg" className="justify-self-start" disabled={busy || !ticked.size} onClick={add}>
              {busy ? 'Adding' : `Add ${ticked.size} ${ticked.size === 1 ? 'project' : 'projects'}`}
            </Button>
            {snapshot.projects.length > 0 && (
              <p className="text-sm text-soft">Ports already used by your other projects are avoided where the code allows it.</p>
            )}
          </section>
        ) : (
          <p>No projects were recognised in {list.folder}.</p>
        ))}
    </div>
  )
}

/** One service in the plan: what it is, where it listens and why Omni thinks so. */
function PlanRow({ item, service, action }: { item?: Found; service: ServiceDef; action?: ReactNode }) {
  return (
    <li className="grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-5 gap-y-1 py-3.5">
      <span className="min-w-0 break-words">
        <span className="text-lg font-semibold">{service.name}</span>
        <span className="ml-3 text-soft">{item?.kind ?? 'From omni.yaml'}</span>
      </span>
      <span className="text-lg font-semibold">{service.port ?? ''}</span>
      <p className="col-span-2 text-sm break-words text-soft">{item ? item.why : `Runs ${service.target}.`}</p>
      {item?.note && <p className="col-span-2 text-sm text-warm">{item.note}</p>}
      {item?.skipped && <p className="col-span-2 text-sm text-soft">{item.skipped}</p>}
      {action && <div className="col-span-2 mt-1">{action}</div>}
    </li>
  )
}

/** What Omni worked out. Adding takes one press; the details are there for anyone who wants them. */
function ReviewStep({ found, onBack }: { found: Inspection; onBack: () => void }) {
  const [draft, setDraft] = useState<Definition>(() => {
    if (found.existing) return found.existing
    const suggested = fullDefinition(found.suggestion)
    return suggested.services.length ? suggested : { ...suggested, services: [blankService()] }
  })
  const [mode, setMode] = useState<Mode>(found.existing ? 'portable' : 'local')
  const [errors, setErrors] = useState<FieldErrors>([])
  const [saving, setSaving] = useState(false)
  const [editing, setEditing] = useState(!found.existing && !found.found.length)
  const needs = found.needs ?? []
  const setup = installable(needs)
  const names = new Set(draft.services.map((s) => s.name))
  const left = found.existing ? [] : found.found.filter((f) => f.optional && !names.has(f.service.name!))

  const toggle = (item: Found, on: boolean) => {
    setDraft((d) => {
      const services = on ? [...d.services, blankService(item.service)] : d.services.filter((s) => s.name !== item.service.name)
      const keep = new Set(services.map((s) => s.name))
      const fixed = services.map((s) => ({ ...s, depends_on: s.depends_on.filter((n) => keep.has(n)) }))
      const site = fixed.find((s) => found.found.find((f) => f.service.name === s.name)?.website && s.port)
      return { ...d, services: fixed, url: d.url ?? (site ? `http://localhost:${site.port}` : null) }
    })
  }

  const add = async (start: boolean) => {
    setSaving(true)
    setErrors([])
    try {
      const project = await api.post<Project>('/projects', { path: found.root, definition: draft, mode })
      putProject(project)
      navigate(`/projects/${project.id}`)
      if (setup) void attempt(api.post(`/projects/${project.id}/setup`, { then_start: start }))
      else if (start) void attempt(api.post(`/projects/${project.id}/start`))
    } catch (error) {
      if (error instanceof ApiError && error.fields.length) {
        setErrors(error.fields)
        setEditing(true)
      }
      void attempt(Promise.reject(error))
      setSaving(false)
    }
  }

  return (
    <form
      className="flex min-h-full max-w-3xl flex-col gap-9"
      onSubmit={(event) => {
        event.preventDefault()
        void add(true)
      }}
    >
      <div>
        <h1 className="break-words">Add {draft.name || 'this project'}</h1>
        <p className="code mt-2 text-sm break-all text-soft">{found.root}</p>
      </div>
      {found.existing_error && <p className="text-warm">{found.existing_error} It was ignored.</p>}
      {editing ? (
        <>
          {!found.existing && !found.found.length && (
            <p>Omni didn't recognise anything to run here, so fill in the first service yourself.</p>
          )}
          <DefinitionEditor value={draft} onChange={(next) => (setDraft(next), setErrors([]))} errors={errors} interpreters={found.interpreters} />
          <StorageChoice value={mode} onChange={setMode} />
        </>
      ) : (
        <>
          <section>
            <h2 className="mb-3 text-lg">It will run</h2>
            <ul className="divide-y divide-line overflow-hidden rounded-lg border border-line bg-panel [&>li]:px-6">
              {draft.services.map((service) => {
                const item = found.found.find((f) => f.service.name === service.name)
                return (
                  <PlanRow
                    key={service.name}
                    item={item && { ...item, skipped: null }}
                    service={service}
                    action={
                      item?.optional && (
                        <button type="button" className="word text-sm" onClick={() => toggle(item, false)}>
                          Leave it out
                        </button>
                      )
                    }
                  />
                )
              })}
            </ul>
            {draft.url && (
              <p className="mt-3 text-soft">
                Once it's up, Omni opens <span className="code text-foreground">{draft.url}</span>.
              </p>
            )}
          </section>
          {left.length > 0 && (
            <details className="group">
              <summary className="w-fit cursor-pointer list-none">
                <span className="word">
                  Also found, left out ({left.length})
                </span>
              </summary>
              <ul className="mt-3 divide-y divide-line overflow-hidden rounded-lg border border-line bg-panel [&>li]:px-6">
                {left.map((item) => (
                  <PlanRow
                    key={item.service.name}
                    item={item}
                    service={blankService(item.service)}
                    action={
                      <button type="button" className="word text-sm" onClick={() => toggle(item, true)}>
                        Include it
                      </button>
                    }
                  />
                ))}
              </ul>
            </details>
          )}
          {needs.length > 0 && (
            <section>
              <h2 className="mb-3 text-lg">It needs</h2>
              <div className="overflow-hidden rounded-lg border border-line bg-panel p-6">
                <Needs needs={needs} />
              </div>
            </section>
          )}
        </>
      )}
      <div className="sticky bottom-0 z-10 mt-auto grid gap-4 border-t border-line bg-room pt-4 pb-6">
        <div className="flex flex-wrap gap-3">
          <Button type="submit" size="lg" disabled={saving}>
            {setup ? 'Add, install and start' : 'Add and start'}
          </Button>
          <Button type="button" size="lg" variant="outline" disabled={saving} onClick={() => add(false)}>
            {setup ? 'Add and install only' : 'Add only'}
          </Button>
        </div>
        <div className="flex flex-wrap gap-x-6 gap-y-2">
          {!editing && (
            <button type="button" className="word" onClick={() => setEditing(true)}>
              Change details
            </button>
          )}
          <button type="button" className="word" onClick={onBack}>
            Choose another folder
          </button>
        </div>
      </div>
    </form>
  )
}
