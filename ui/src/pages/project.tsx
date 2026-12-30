import { useQuery } from '@tanstack/react-query'
import { cn } from 'cn'
import { Camera, ExternalLink, FolderOpen, RotateCw } from 'lucide-react'
import { useEffect, useState } from 'react'

import { attempt, MainActions, OpenIn } from '@/components/actions'
import { Confirm } from '@/components/confirm'
import { Cover } from '@/components/cover'
import { DefinitionEditor, StorageChoice, type FieldErrors } from '@/components/definition-editor'
import { Diff } from '@/components/diff'
import { LogView } from '@/components/log-view'
import { Needs } from '@/components/needs'
import { ProjectNotices } from '@/components/notices'
import { Spark } from '@/components/overview'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { api, ApiError } from '@/lib/api'
import { bytes, duration, fullDefinition, installable, layers, moment, needsOf, needsSetup, serviceWords, situation, stackOf, useNow } from '@/lib/format'
import { metricHistory, putProject, reload } from '@/lib/live'
import { mayLeave, navigate, setLeaveGuard } from '@/lib/router'
import type { Definition, DiffLine, Inspection, Mode, Project, RunRecord } from '@/lib/types'
import { StatePill } from '@/pages/home'

const SETUP = '~setup'
const tabs = [
  ['output', 'Output'],
  ['needs', 'Needs'],
  ['runs', 'Past runs'],
  ['versions', 'Versions'],
  ['edit', 'Edit'],
] as const

export function ProjectPanel({ project }: { project: Project }) {
  const names = project.definition.services.map((s) => s.name)
  const [picked, setPicked] = useState<string | null>(null)
  const [tab, setTab] = useState<(typeof tabs)[number][0]>('output')
  const failed = Object.values(project.services).find((s) => s.state === 'failed')?.name
  // Until someone picks a service, show the one that needs attention.
  const selected = picked && names.includes(picked) ? picked : failed && names.includes(failed) ? failed : names.at(-1)!
  const now = useNow(project.state === 'running', 5000)
  const { tone, detail } = situation(project, now)
  const lit = ['running', 'degraded', 'starting', 'stopping'].includes(project.state)
  const setup = project.operation?.kind === 'setup' && project.operation.status !== 'succeeded'
  const needs = needsOf(project)
  const idle = ['stopped', 'failed', 'blocked', 'external'].includes(project.state)
  const known = !!project.needs

  // Ports, programs and files may have changed since this was last worked out.
  useEffect(() => {
    if (known) void api.get(`/projects/${project.id}/needs`).catch(() => {})
  }, [project.id, known])

  return (
    <div className="flex min-h-full flex-col">
      <header>
        <Cover project={project} lit={lit} className="h-44 lg:in-data-[wide=true]:h-80">
          <StatePill project={project} className="absolute bottom-4 left-5 sm:left-7" />
          {project.picture !== undefined && project.definition.url && ['running', 'degraded'].includes(project.state) && (
            <button
              type="button"
              className="absolute right-5 bottom-4 flex items-center gap-2 rounded-full bg-rail/90 px-3 py-1 text-sm text-soft outline-none backdrop-blur-sm hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
              onClick={() => attempt(api.post(`/projects/${project.id}/picture`), 'Taking a new picture')}
            >
              <Camera className="size-3.5" /> New picture
            </button>
          )}
        </Cover>
        <div className="px-5 pt-5 sm:px-7">
          <div className="flex flex-wrap items-baseline justify-between gap-x-5">
            <h1 className="text-[1.7rem] break-words">{project.name}</h1>
            <span className="text-soft">{stackOf(project).join(', ')}</span>
          </div>
          {['stopped', 'external'].includes(project.state) && !tone && <p className="mt-1 text-soft">{detail}</p>}
          <button
            type="button"
            title="Open this folder"
            className="mt-1 flex items-start gap-2 text-left text-sm break-all text-soft outline-none hover:text-foreground focus-visible:underline"
            onClick={() => attempt(api.post(`/projects/${project.id}/open-folder`))}
          >
            <FolderOpen className="mt-0.5 size-3.5 shrink-0" />
            {project.root}
          </button>
          <div className="mt-5 flex flex-wrap items-center justify-between gap-x-3 gap-y-2">
            <div className="flex flex-wrap gap-2 empty:hidden">
              <MainActions project={project} all />
            </div>
            <OpenIn project={project} />
          </div>
        </div>
      </header>

      <nav aria-label={`About ${project.name}`} className="mt-5 flex gap-x-6 overflow-x-auto border-b border-line px-5 sm:px-7">
        {tabs.map(([key, label]) => (
          <button
            key={key}
            type="button"
            aria-current={tab === key}
            className={cn(
              '-mb-px shrink-0 border-b-2 pt-1 pb-2.5 outline-none focus-visible:text-sky',
              tab === key ? 'border-sky font-semibold' : 'border-transparent text-soft hover:text-foreground',
            )}
            onClick={() => (tab === key || mayLeave()) && setTab(key)}
          >
            {label}
          </button>
        ))}
      </nav>

      <div className="flex min-h-0 flex-1 flex-col px-5 pt-5 pb-6 sm:px-7">
        {tab === 'output' && (
          <>
            <ProjectNotices project={project} />
            {needsSetup(project) && !setup && (
              <section className="mb-7">
                <h2 className="mb-3">Before it can run</h2>
                <Needs needs={needs.filter((n) => n.status !== 'ready')} projectId={project.id} />
              </section>
            )}
            {setup ? (
              <div className="flex min-h-80 flex-1 flex-col">
                <LogView key={SETUP} projectId={project.id} service={SETUP} title="the install" />
              </div>
            ) : (
              <>
                <Order project={project} selected={selected} onSelect={setPicked} />
                <div className={cn('flex min-h-80 flex-1 flex-col', needsSetup(project) && !project.last_run && 'hidden')}>
                  <LogView key={selected} projectId={project.id} service={selected} />
                </div>
                <ServiceFacts key={`facts ${selected}`} project={project} name={selected} />
              </>
            )}
          </>
        )}
        {tab === 'needs' && (
          <div className="grid gap-7">
            {needs.length ? (
              <Needs needs={needs} projectId={project.id} />
            ) : (
              <p className="text-soft">Omni found nothing it needs beyond its own files.</p>
            )}
            {installable(needs) && !needsSetup(project) && (
              <div>
                <Button
                  variant="outline"
                  disabled={!idle}
                  onClick={async () => (await attempt(api.post(`/projects/${project.id}/setup`))) && setTab('output')}
                >
                  Install what's missing
                </Button>
                {!idle && <p className="mt-2 text-sm text-soft">Stop the project first.</p>}
              </div>
            )}
          </div>
        )}
        {tab === 'runs' && <Runs project={project} />}
        {tab === 'versions' && <Versions project={project} />}
        {tab === 'edit' && <Edit project={project} onSaved={() => setTab('output')} />}
      </div>
    </div>
  )
}

/** Services in the order they come up. */
function Order({ project, selected, onSelect }: { project: Project; selected: string; onSelect: (name: string) => void }) {
  if (project.definition.services.length === 1) return null
  return (
    <dl className="mb-5 grid grid-cols-[2.75rem_minmax(0,1fr)] items-center gap-y-2">
      {layers(project.definition.services).map((layer, i) => (
        <div key={layer[0].name} className="contents">
          <dt className="text-sm text-soft">{i ? 'Then' : 'First'}</dt>
          <dd className="flex flex-wrap gap-2">
            {layer.map((service) => {
              const state = project.services[service.name]?.state ?? 'stopped'
              const bad = ['failed', 'interrupted'].includes(state)
              const up = ['running', 'completed'].includes(state)
              const moving = !bad && !up && state !== 'stopped'
              const on = service.name === selected
              return (
                <button
                  key={service.name}
                  type="button"
                  aria-pressed={on}
                  title={`${service.name}: ${serviceWords[state]}`}
                  onClick={() => onSelect(service.name)}
                  className={cn(
                    'flex items-center gap-2.5 rounded-md border px-3 py-1.5 text-left outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50',
                    on ? 'border-sky bg-raised' : 'border-line text-soft hover:border-edge hover:text-foreground',
                  )}
                >
                  <span className="light" data-is={bad ? 'fault' : up ? 'live' : moving ? 'moving' : 'off'} />
                  {service.name}
                  {(bad || moving || service.port) && (
                    <span className={cn('text-sm', bad ? 'text-fault' : 'text-soft')}>{bad || moving ? serviceWords[state].toLowerCase() : service.port}</span>
                  )}
                </button>
              )
            })}
          </dd>
        </div>
      ))}
    </dl>
  )
}

function Load({ label, value, values, note }: { label: string; value: string; values: number[]; note?: string }) {
  return (
    <div className="min-w-0 rounded-md bg-well px-4 pt-3 pb-3.5">
      <dt className="text-sm text-soft">{label}</dt>
      <dd>
        <span className="text-xl font-semibold">{value}</span>
        {note && <span className="ml-2 text-sm text-soft">{note}</span>}
        <Spark values={values} label={`${label} over the last three minutes`} className="mt-2 block h-9 w-full" />
      </dd>
    </div>
  )
}

function ServiceFacts({ project, name }: { project: Project; name: string }) {
  const live = project.services[name]
  const history = metricHistory(project.id, name)
  const metrics = live?.pid && ['running', 'starting'].includes(live.state) ? live.metrics : null
  const canRestart = ['running', 'degraded'].includes(project.state) && project.operation?.status !== 'running'
  const ports = [...new Set((live?.listening ?? []).map((a) => a.slice(a.lastIndexOf(':') + 1)))]
  return (
    <section aria-label={`About ${name}`} className="mt-5 border-t border-line pt-5">
      <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
        <h2>
          {name} <span className="font-normal text-soft">{serviceWords[live?.state ?? 'stopped'].toLowerCase()}</span>
          {live?.state === 'running' && <span className="font-normal text-soft">{live.verified ? ', health checked' : ', no health check'}</span>}
        </h2>
        {canRestart && live && (
          <Button size="sm" variant="outline" onClick={() => attempt(api.post(`/projects/${project.id}/services/${encodeURIComponent(name)}/restart`))}>
            <RotateCw className="size-3.5" /> Restart only {name}
          </Button>
        )}
      </div>
      {live?.failure && <p className="mb-3 break-words text-fault">{live.failure}</p>}
      {metrics && (
        <dl className="mb-4 grid grid-cols-2 gap-3">
          <Load label="Processor" value={`${metrics.cpu.toFixed(1)}%`} values={history.map((m) => m.cpu)} />
          <Load
            label="Memory"
            value={bytes(metrics.memory)}
            note={`${metrics.processes} ${metrics.processes === 1 ? 'process' : 'processes'}`}
            values={history.map((m) => m.memory / 1024 ** 2)}
          />
        </dl>
      )}
      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-6 gap-y-2 [&_dd]:break-words [&_dt]:text-soft">
        <dt>Command</dt>
        <dd className="code">{project.commands[name]}</dd>
        {ports.length > 0 && (
          <>
            <dt>Listening on</dt>
            <dd className="flex flex-wrap gap-x-4">
              {ports.map((port) => (
                <a key={port} className="inline-flex items-center gap-1.5 text-sky underline-offset-4 hover:underline" href={`http://localhost:${port}`} target="_blank" rel="noreferrer">
                  localhost:{port} <ExternalLink className="size-3.5" />
                </a>
              ))}
            </dd>
          </>
        )}
        {!!live?.restarts && (
          <>
            <dt>Automatic restarts</dt>
            <dd>{live.restarts}</dd>
          </>
        )}
        {live?.exit_code != null && live.state !== 'running' && (
          <>
            <dt>Exit code</dt>
            <dd>{live.exit_code}</dd>
          </>
        )}
      </dl>
    </section>
  )
}

const resultWords: Record<string, [string, string]> = {
  starting: ['Starting', 'text-warm'],
  running: ['Running', ''],
  stopped: ['Stopped by you', 'text-soft'],
  completed: ['Finished', ''],
  cancelled: ['Cancelled', 'text-soft'],
  failed: ['Failed', 'text-fault'],
  interrupted: ['Interrupted', 'text-warm'],
}
const triggerWords: Record<string, string> = { schedule: 'by schedule', workspace: 'with its workspace', restart: 'by restarting' }

function Runs({ project }: { project: Project }) {
  const { data } = useQuery({ queryKey: ['runs', project.id], queryFn: () => api.get<RunRecord[]>(`/projects/${project.id}/runs`) })
  const [open, setOpen] = useState<{ run: number; service: string } | null>(null)
  if (!data) return null
  if (!data.length) return <p className="text-soft">Nothing yet. Every start is recorded here, with its output.</p>
  return (
    <ul className="@container divide-y divide-line">
      {data.map((run) => {
        const [word, ink] = resultWords[run.result] ?? [run.result, '']
        const shown = open?.run === run.id ? open.service : null
        return (
          <li key={run.id} className="py-3.5">
            <div className="grid grid-cols-[1fr_auto] gap-x-6 gap-y-1 @3xl:grid-cols-[11rem_9rem_1fr_auto] @3xl:items-baseline">
              <span className="tabular-nums">{moment(run.started_at)}</span>
              <span className={ink}>{word}</span>
              <span className="col-span-2 min-w-0 break-words text-soft @3xl:col-span-1">
                {run.failure ?? [triggerWords[run.trigger] && `Started ${triggerWords[run.trigger]}`, run.ended_at && `ran for ${duration(run.ended_at - run.started_at)}`].filter(Boolean).join(', ')}
              </span>
              <span className="col-span-2 -ml-3 flex flex-wrap gap-1 @3xl:col-span-1">
                {run.services.map((s) => (
                  <Button
                    key={s.name}
                    size="sm"
                    variant={shown === s.name ? 'secondary' : 'ghost'}
                    aria-expanded={shown === s.name}
                    className={cn('h-7', s.state === 'failed' && 'text-fault')}
                    onClick={() => setOpen(shown === s.name ? null : { run: run.id, service: s.name })}
                  >
                    {s.name} output
                  </Button>
                ))}
              </span>
            </div>
            {shown && (
              <div className="mt-3 flex h-96 flex-col">
                <LogView key={`${run.id}/${shown}`} projectId={project.id} service={shown} run={run.id} />
              </div>
            )}
          </li>
        )
      })}
    </ul>
  )
}

type FilePreview = { changes: DiffLine[]; file: { path: string; exists: boolean; token: string; diff: DiffLine[] } | null }

/** Save a definition, showing the exact omni.yaml change first when there is one. */
function useSave(project: Project, onSaved: () => void) {
  const [errors, setErrors] = useState<FieldErrors>([])
  const [preview, setPreview] = useState<(FilePreview & { definition: Definition; mode: Mode }) | null>(null)
  const [saving, setSaving] = useState(false)

  const run = async (work: () => Promise<void>) => {
    setSaving(true)
    setErrors([])
    try {
      await work()
    } catch (error) {
      setPreview(null)
      if (error instanceof ApiError && error.fields.length) setErrors(error.fields)
      void attempt(Promise.reject(error))
    } finally {
      setSaving(false)
    }
  }
  const put = async (definition: Definition, mode: Mode, token: string | null) => {
    const saved = await api.put<Project>(`/projects/${project.id}`, { definition, mode, file_token: token })
    setLeaveGuard(null)
    putProject(saved)
    setPreview(null)
    onSaved()
  }
  const save = (definition: Definition, mode: Mode) =>
    run(async () => {
      if (mode === 'local') return put(definition, mode, null)
      const seen = await api.post<FilePreview>(`/projects/${project.id}/preview`, { definition, mode })
      if (!seen.file!.diff.some((l) => l.op !== ' ')) return put(definition, mode, seen.file!.token)
      setPreview({ ...seen, definition, mode })
    })

  const dialog = (
    <Dialog open={!!preview} onOpenChange={(open) => !open && setPreview(null)}>
      <DialogContent className="bg-panel sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{preview?.file?.exists ? 'Update omni.yaml?' : 'Create omni.yaml?'}</DialogTitle>
          <DialogDescription className="break-all">{preview?.file?.path}</DialogDescription>
        </DialogHeader>
        {preview?.file && <Diff lines={preview.file.diff} />}
        <DialogFooter>
          <Button variant="outline" onClick={() => setPreview(null)}>
            Cancel
          </Button>
          <Button disabled={saving} onClick={() => run(() => put(preview!.definition, preview!.mode, preview!.file!.token))}>
            Save changes
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
  return { save, saving, errors, clearErrors: () => setErrors([]), dialog }
}

function Edit({ project, onSaved }: { project: Project; onSaved: () => void }) {
  const original = fullDefinition(project.definition)
  // In portable mode machine-specific runtimes live in Omni; show the real path.
  for (const service of original.services)
    if (service.runtime === 'local' && project.overrides[service.name]) service.runtime = project.overrides[service.name].runtime
  const [draft, setDraft] = useState(original)
  const [mode, setMode] = useState<Mode>(project.mode)
  const [redetected, setRedetected] = useState(false)
  const { save, saving, errors, clearErrors, dialog } = useSave(project, onSaved)
  const { data: found } = useQuery({
    queryKey: ['inspect', project.id],
    queryFn: () => api.get<Inspection>(`/projects/${project.id}/inspect`),
    staleTime: 60_000,
    retry: false,
  })
  const dirty = mode !== project.mode || JSON.stringify(draft) !== JSON.stringify(original)

  useEffect(() => {
    setLeaveGuard(dirty ? () => window.confirm('Leave without saving your changes?') : null)
    const warn = (event: BeforeUnloadEvent) => dirty && event.preventDefault()
    window.addEventListener('beforeunload', warn)
    return () => {
      setLeaveGuard(null)
      window.removeEventListener('beforeunload', warn)
    }
  }, [dirty])

  if (project.review_needed) return <p className="text-soft">Review the outside changes above first, then edit.</p>
  return (
    <form
      className="grid gap-7"
      onSubmit={(event) => {
        event.preventDefault()
        void save(draft, mode)
      }}
    >
      {found && found.suggestion.services.length > 0 && !found.existing && (
        <div className="grid gap-2 border-b border-line pb-6">
          <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
            <Button
              type="button"
              variant="outline"
              onClick={() => {
                setDraft(fullDefinition({ ...found.suggestion, name: draft.name }))
                setRedetected(true)
              }}
            >
              Detect again
            </Button>
            <span className="text-sm text-soft">
              {redetected
                ? 'Omni read the folder again. Check the services below, then save.'
                : 'Read the folder again: picks what to run and gives each service a port no other project uses.'}
            </span>
          </div>
          {redetected &&
            found.found
              .filter((f) => f.note && !f.optional)
              .map((f) => (
                <p key={f.service.name} className="text-sm text-warm">
                  {f.service.name}: {f.note}
                </p>
              ))}
        </div>
      )}
      <DefinitionEditor value={draft} onChange={(next) => (setDraft(next), clearErrors())} errors={errors} interpreters={found?.interpreters ?? []} />
      <StorageChoice value={mode} onChange={setMode} />
      <div className="sticky bottom-0 z-10 flex flex-wrap items-center gap-3 bg-panel py-4">
        <Button type="submit" disabled={!dirty || saving}>
          Save changes
        </Button>
        <span className="text-soft">{dirty ? 'You have unsaved changes.' : 'No changes to save.'}</span>
      </div>
      {dialog}
      <Remove project={project} />
    </form>
  )
}

function Remove({ project }: { project: Project }) {
  const [asking, setAsking] = useState(false)
  const busy = !['stopped', 'failed', 'blocked', 'external'].includes(project.state) || project.stuck
  return (
    <div className="border-t border-line pt-5">
      <button type="button" className="word" disabled={busy} onClick={() => setAsking(true)}>
        Remove from Omni
      </button>
      <p className="mt-1.5 text-sm text-soft">{busy ? 'Stop the project first.' : "The project's own files stay exactly as they are."}</p>
      <Confirm
        open={asking}
        onOpenChange={setAsking}
        title={`Remove ${project.name} from Omni?`}
        body="Its settings, history and saved logs in Omni are deleted. The project's own files stay exactly as they are."
        action="Remove"
        destructive
        onConfirm={async () => {
          if (await attempt(api.remove(`/projects/${project.id}`), `${project.name} removed`)) {
            setLeaveGuard(null)
            navigate('/')
            void reload()
          }
        }}
      />
    </div>
  )
}

function Versions({ project }: { project: Project }) {
  const { data } = useQuery({
    queryKey: ['revisions', project.id, project.revision.id],
    queryFn: () => api.get<{ id: number; note: string; created_at: number }[]>(`/projects/${project.id}/revisions`),
  })
  const [shown, setShown] = useState<{ id: number; definition: Definition; changes: DiffLine[] } | null>(null)
  const { save, saving, dialog } = useSave(project, () => setShown(null))
  if (!data) return null
  return (
    <>
      <p className="mb-3 max-w-[70ch] text-soft">
        Each saved version of this project's settings. Restoring one brings back the settings, not the project's code.
      </p>
      <ul className="@container divide-y divide-line">
        {data.map((version) => (
          <li key={version.id} className="py-3.5">
            <div className="flex flex-wrap items-center gap-x-6">
              <span className="w-36">{moment(version.created_at)}</span>
              <span className="flex-1">{version.note}</span>
              {version.id === project.revision.id ? (
                <span className="text-soft">In use</span>
              ) : (
                <Button
                  size="sm"
                  variant="ghost"
                  aria-expanded={shown?.id === version.id}
                  onClick={async () => {
                    if (shown?.id === version.id) return setShown(null)
                    const old = await attempt(api.get<{ definition: Definition }>(`/projects/${project.id}/revisions/${version.id}`))
                    if (!old) return
                    const seen = await attempt(
                      api.post<FilePreview>(`/projects/${project.id}/preview`, { definition: old.definition, mode: project.mode }),
                    )
                    if (seen) setShown({ id: version.id, definition: old.definition, changes: seen.changes })
                  }}
                >
                  Compare
                </Button>
              )}
            </div>
            {shown?.id === version.id && (
              <div className="mt-3 grid gap-3">
                <Diff lines={shown.changes} empty="The same as the version in use." />
                <Button
                  className="justify-self-start"
                  disabled={saving || project.review_needed}
                  onClick={() => save(shown.definition, project.mode)}
                >
                  Restore this version
                </Button>
              </div>
            )}
          </li>
        ))}
      </ul>
      {dialog}
    </>
  )
}
