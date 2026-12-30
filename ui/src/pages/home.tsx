import { cn } from 'cn'
import { FolderPlus, Plus, Square } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

import { attempt, MainActions, OpenIn } from '@/components/actions'
import { Cover } from '@/components/cover'
import { Overview, Spark } from '@/components/overview'
import { Button } from '@/components/ui/button'
import { api } from '@/lib/api'
import { bytes, lightOf, loadOf, needsSetup, situation, stackOf, useNow } from '@/lib/format'
import { totalLoad } from '@/lib/live'
import { Link, navigate } from '@/lib/router'
import type { Project, Snapshot } from '@/lib/types'

/** The state in words, with its light, readable over any picture. */
export function StatePill({ project, className }: { project: Project; className?: string }) {
  const now = useNow(project.state === 'running', 5000)
  const { state, tone } = situation(project, now)
  return (
    <span className={cn('flex w-fit items-center gap-2.5 rounded-full bg-rail/90 py-1 pr-3.5 pl-3 text-sm backdrop-blur-sm', tone, className)}>
      <span className="light" data-is={lightOf(project, tone)} />
      {state}
    </span>
  )
}

const on = ['running', 'starting', 'degraded', 'stopping']

function Card({ project, open }: { project: Project; open: boolean }) {
  const now = useNow(project.state === 'running', 5000)
  const { tone, detail } = situation(project, now)
  const load = loadOf(project)
  const card = useRef<HTMLLIElement>(null)
  useEffect(() => {
    if (open) card.current?.scrollIntoView({ block: 'nearest' })
  }, [open])
  return (
    <li
      ref={card}
      className={cn(
        'card group relative flex scroll-my-6 flex-col overflow-hidden rounded-lg border bg-panel transition-colors',
        'has-[h3_a:focus-visible]:outline-2 has-[h3_a:focus-visible]:outline-offset-2 has-[h3_a:focus-visible]:outline-ring',
        open ? 'border-sky' : 'border-line hover:border-edge',
      )}
    >
      <Cover project={project} lit={on.includes(project.state)} className="aspect-[2/1]">
        <StatePill project={project} className="absolute bottom-3 left-4" />
      </Cover>
      <div className="flex flex-1 flex-col px-5 pt-4 pb-3">
        <div className="flex items-baseline justify-between gap-4">
          <h3 className="wide min-w-0 truncate text-xl font-bold">
            <Link href={open ? '/' : `/projects/${project.id}`} aria-expanded={open} title={project.name} className="outline-none after:absolute after:inset-0">
              {project.name}
            </Link>
          </h3>
          <span className="shrink-0 text-sm text-soft">{stackOf(project).slice(0, 3).join(', ')}</span>
        </div>
        {load ? (
          <div className="mt-2 flex h-10 items-center gap-4 text-sm text-soft">
            <span className="shrink-0">
              <span className="text-foreground">{load.cpu.toFixed(1)}%</span> processor, <span className="text-foreground">{bytes(load.memory)}</span>
            </span>
            <Spark values={totalLoad([project], now).map((s) => s.cpu)} label={`Processor use of ${project.name} over the last three minutes`} className="h-6 min-w-0 flex-1" />
          </div>
        ) : (
          <p className={cn('mt-2 line-clamp-2 min-h-10 text-sm leading-5 break-words', tone ? 'text-foreground' : 'text-soft')} title={detail}>
            {detail}
          </p>
        )}
        <ul className="mt-3 flex flex-wrap gap-1.5 text-sm" aria-label="Services">
          {project.definition.services.map((service) => {
            const live = project.services[service.name]?.state
            const ok = live === 'running' || live === 'completed'
            const moving = live === 'starting' || live === 'restarting' || live === 'stopping'
            return (
              <li key={service.name} className={cn('flex items-center gap-2 rounded-sm bg-well px-2.5 py-1', !ok && 'text-soft', live === 'failed' && 'text-fault')}>
                <span className="light size-1.5" style={{ width: 6, height: 6, boxShadow: 'none' }} data-is={ok ? 'live' : live === 'failed' ? 'fault' : moving ? 'moving' : 'off'} />
                {service.name}
                {service.port && <span className="text-soft">{service.port}</span>}
              </li>
            )
          })}
        </ul>
        <div className="pointer-events-none relative mt-auto flex flex-wrap items-center text-sm justify-between gap-x-1 gap-y-2 pt-4 [&_a]:pointer-events-auto [&_button]:pointer-events-auto">
          <div className="flex gap-2">
            <MainActions project={project} />
          </div>
          <OpenIn project={project} />
        </div>
      </div>
    </li>
  )
}

function AddCard() {
  return (
    <li className="flex min-h-72 flex-col items-center justify-center gap-5 rounded-lg border border-dashed border-edge/60 p-8 text-center">
      <span className="grid size-14 place-items-center rounded-full bg-raised">
        <Plus className="size-6 text-sky" />
      </span>
      <div>
        <h3 className="wide text-xl font-bold">Add another project</h3>
        <p className="mx-auto mt-1.5 max-w-[34ch] text-soft">Omni reads the folder and works out how to run it.</p>
      </div>
      <div className="flex flex-wrap justify-center gap-2">
        <Button variant="outline" onClick={() => navigate('/add')}>
          Choose a folder
        </Button>
        <Button variant="ghost" onClick={() => navigate('/add?many')}>
          <FolderPlus /> Add several
        </Button>
      </div>
    </li>
  )
}

function Cards({ projects, openId, adding }: { projects: Project[]; openId?: string; adding?: boolean }) {
  return (
    <ul className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,20.5rem),1fr))] gap-5">
      {projects.map((project) => (
        <Card key={project.id} project={project} open={project.id === openId} />
      ))}
      {adding && <AddCard />}
    </ul>
  )
}

const filters = {
  all: { label: 'All', test: () => true },
  on: { label: 'Running', test: (p: Project) => on.includes(p.state) },
  off: { label: 'Stopped', test: (p: Project) => ['stopped', 'external'].includes(p.state) && !needsSetup(p) },
  attention: { label: 'Needs you', test: (p: Project) => ['failed', 'blocked', 'degraded'].includes(p.state) || p.stuck || needsSetup(p) },
} as const
type Filter = keyof typeof filters

export function Home({ snapshot, openId }: { snapshot: Snapshot; openId?: string }) {
  const { projects, workspaces } = snapshot
  const [filter, setFilter] = useState<Filter>(() => {
    const kept = localStorage.getItem('omni-filter') as Filter
    return kept in filters ? kept : 'all'
  })
  if (!projects.length)
    return (
      <section className="max-w-2xl py-10">
        <h1 className="text-5xl leading-[1.05]">Point Omni at a project folder.</h1>
        <p className="mt-5 max-w-[58ch] text-lg leading-7 text-soft">
          It reads the files, works out which services to run and on which ports, installs what's missing into the project, and gives it a card here with
          a Start button. Got a folder full of projects? Add them all in one go.
        </p>
        <div className="mt-8 flex flex-wrap gap-3">
          <Button size="lg" onClick={() => navigate('/add')}>
            Add a project
          </Button>
          <Button size="lg" variant="outline" onClick={() => navigate('/add?many')}>
            Add a folder of projects
          </Button>
        </div>
      </section>
    )
  const shown = projects.filter(filters[filter].test)
  const loose = shown.filter((p) => !workspaces.some((w) => w.project_ids.includes(p.id)))
  const running = projects.filter((p) => ['running', 'degraded', 'starting'].includes(p.state))
  const attention = projects.filter(filters.attention.test).length
  const services = projects.flatMap((p) => Object.values(p.services)).filter((s) => s.state === 'running').length
  const headline =
    running.length === 0
      ? 'Nothing is running'
      : running.length < projects.length
        ? `${running.length} of ${projects.length} projects running`
        : projects.length === 1
          ? `${projects[0].name} is running`
          : 'Everything is running'
  return (
    <div className="@container grid gap-8">
      <div className="flex flex-wrap items-end justify-between gap-x-8 gap-y-4">
        <div>
          <h1>{headline}</h1>
          <p className="mt-1.5 text-lg text-soft">
            {[
              running.length ? (services ? `${services} ${services === 1 ? 'service' : 'services'} up` : 'Starting up') : `${projects.length} ${projects.length === 1 ? 'project' : 'projects'} ready when you are`,
              attention && `${attention} ${attention === 1 ? 'needs' : 'need'} you`,
            ]
              .filter(Boolean)
              .join(', ')}
          </p>
        </div>
        <div className="flex gap-2.5">
          {running.length > 0 && (
            <Button variant="outline" onClick={() => running.forEach((p) => void attempt(api.post(`/projects/${p.id}/stop`)))}>
              <Square className="size-3.5" /> {running.length === 1 ? `Stop ${running[0].name}` : `Stop all ${running.length}`}
            </Button>
          )}
          {!openId && (
            <Button className="lg:hidden" onClick={() => navigate('/add')}>
              <Plus /> Add project
            </Button>
          )}
        </div>
      </div>

      {!openId && <Overview projects={projects} />}

      <section aria-label="Projects" className="grid gap-5">
        <div className="flex flex-wrap items-center justify-between gap-x-8 gap-y-3">
          <h2 className="wide text-2xl">Projects</h2>
          <div role="radiogroup" aria-label="Show" className="flex flex-wrap gap-1 rounded-md bg-rail p-1">
            {(Object.keys(filters) as Filter[]).map((key) => (
              <button
                key={key}
                type="button"
                role="radio"
                aria-checked={filter === key}
                onClick={() => (localStorage.setItem('omni-filter', key), setFilter(key))}
                className={cn(
                  'flex items-center gap-2 rounded-sm px-3 py-1.5 text-sm outline-none focus-visible:ring-2 focus-visible:ring-ring',
                  filter === key ? 'bg-raised font-semibold' : 'text-soft hover:text-foreground',
                )}
              >
                {filters[key].label} <span className="font-normal text-soft">{projects.filter(filters[key].test).length}</span>
              </button>
            ))}
          </div>
        </div>
        {!shown.length && (
          <p className="text-soft">
            {filter === 'attention' ? 'No project needs you right now.' : `No project is ${filters[filter].label.toLowerCase()} right now.`}{' '}
            <button type="button" className="word text-foreground" onClick={() => setFilter('all')}>
              Show all
            </button>
          </p>
        )}
        {workspaces.map((workspace) => {
          const members = shown.filter((p) => workspace.project_ids.includes(p.id))
          if (!members.length) return null
          const send = async (action: 'start' | 'stop') => {
            const reply = await attempt(api.post<{ results: { project_id: string; error: string | null }[] }>(`/workspaces/${workspace.id}/${action}`))
            const failed = reply?.results.find((r) => r.error)
            if (failed) void attempt(Promise.reject(new Error(failed.error!)))
          }
          return (
            <section key={workspace.id} aria-label={workspace.name} className="mb-4">
              <div className="mb-3 flex flex-wrap items-center gap-x-2">
                <h3 className="mr-2 text-lg font-semibold">{workspace.name}</h3>
                <Button size="sm" variant="ghost" disabled={members.every((p) => on.includes(p.state))} onClick={() => send('start')}>
                  Start all
                </Button>
                <Button size="sm" variant="ghost" disabled={!members.some((p) => on.includes(p.state))} onClick={() => send('stop')}>
                  Stop all
                </Button>
              </div>
              <Cards projects={members} openId={openId} />
            </section>
          )
        })}
        {(loose.length > 0 || filter === 'all') && <Cards projects={loose} openId={openId} adding={filter === 'all' && !openId} />}
      </section>
    </div>
  )
}
