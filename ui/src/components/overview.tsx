import { useQuery } from '@tanstack/react-query'
import { cn } from 'cn'
import { useMemo, useState, type ReactNode } from 'react'

import { api, ApiError } from '@/lib/api'
import { bytes, duration, loadOf, moment, useNow } from '@/lib/format'
import { totalLoad } from '@/lib/live'
import { hueOf, useHue } from '@/lib/look'
import { Link } from '@/lib/router'
import type { ActivityRun, Project, RunRecord } from '@/lib/types'

export function Tip({ x, children }: { x: number; children: ReactNode }) {
  return (
    <div
      className="pointer-events-none absolute bottom-full z-30 mb-2 w-max max-w-72 rounded-md border border-line bg-raised px-3 py-2 text-sm shadow-lg"
      style={{ left: `${x * 100}%`, transform: `translateX(${-Math.min(Math.max(x, 0.08), 0.92) * 100}%)` }}
    >
      {children}
    </div>
  )
}

const steps = [1, 2, 5, 10, 20, 50, 100]

/** Processor use of everything Omni runs, over the last three minutes. */
function Processor({ projects }: { projects: Project[] }) {
  const now = useNow(true, 2000)
  const [at, setAt] = useState<number | null>(null)
  const samples = totalLoad(projects, now)
  const start = now - 178
  const top = steps.find((s) => s >= Math.max(...samples.map((s) => s.cpu)) * 1.15) ?? 100
  const x = (t: number) => (t - start) / 178
  const points = samples.map((s) => `${x(s.t) * 100},${100 - (s.cpu / top) * 100}`)
  const near = at === null ? undefined : samples.reduce<(typeof samples)[number] | undefined>((best, s) => (!best || Math.abs(x(s.t) - at) < Math.abs(x(best.t) - at) ? s : best), undefined)
  const last = samples.at(-1)
  return (
    <figure className="grid grid-cols-[1fr_2.6rem] gap-x-2">
      <div
        className="relative h-32"
        onPointerMove={(e) => {
          const box = e.currentTarget.getBoundingClientRect()
          setAt((e.clientX - box.left) / box.width)
        }}
        onPointerLeave={() => setAt(null)}
      >
        <svg viewBox="0 0 100 100" preserveAspectRatio="none" className="absolute inset-0 size-full overflow-visible" role="img" aria-label={`Processor use over the last three minutes, now ${last?.cpu.toFixed(1) ?? 0}%`}>
          {[0, 50, 100].map((y) => (
            <line key={y} x1="0" x2="100" y1={y} y2={y} stroke="var(--line)" vectorEffect="non-scaling-stroke" />
          ))}
          {points.length > 1 && (
            <>
              <polygon points={`${x(samples[0].t) * 100},100 ${points.join(' ')} ${x(last!.t) * 100},100`} fill="var(--sky)" opacity="0.12" />
              <polyline points={points.join(' ')} fill="none" stroke="var(--sky)" strokeWidth="2" strokeLinejoin="round" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
            </>
          )}
        </svg>
        {(near ?? last) && (
          <span
            className="absolute size-2.5 -translate-1/2 rounded-full bg-sky ring-2 ring-panel"
            style={{ left: `${x((near ?? last)!.t) * 100}%`, top: `${100 - ((near ?? last)!.cpu / top) * 100}%` }}
          />
        )}
        {near && (
          <>
            <span className="absolute inset-y-0 w-px bg-edge" style={{ left: `${x(near.t) * 100}%` }} />
            <Tip x={x(near.t)}>
              <strong className="font-semibold">{near.cpu.toFixed(1)}% processor</strong>
              <span className="block text-soft">
                {bytes(near.memory)}, {now - near.t < 3 ? 'now' : `${duration(now - near.t)} ago`}
              </span>
            </Tip>
          </>
        )}
      </div>
      <div className="relative text-xs text-soft" aria-hidden>
        <span className="absolute top-0 -translate-y-1/2">{top}%</span>
        <span className="absolute top-1/2 -translate-y-1/2">{top / 2}%</span>
        <span className="absolute bottom-0 translate-y-1/2">0</span>
      </div>
      <figcaption className="mt-2.5 flex justify-between text-xs text-soft">
        <span>3 minutes ago</span>
        <span>Now</span>
      </figcaption>
    </figure>
  )
}

/** Memory, split by who is using it. */
function Memory({ projects }: { projects: Project[] }) {
  const parts = projects.flatMap((p) => {
    const load = loadOf(p)
    return load?.memory ? [{ project: p, memory: load.memory }] : []
  })
  parts.sort((a, b) => b.memory - a.memory)
  const total = parts.reduce((sum, p) => sum + p.memory, 0)
  if (!total) return null
  return (
    <div>
      <div className="flex h-2 gap-0.5 overflow-hidden rounded-full" role="img" aria-label={`Memory: ${parts.map((p) => `${p.project.name} ${bytes(p.memory)}`).join(', ')}`}>
        {parts.map(({ project, memory }) => (
          <span key={project.id} title={`${project.name}: ${bytes(memory)}`} style={{ width: `${(memory / total) * 100}%`, background: hueOf(project.id) }} />
        ))}
      </div>
      <ul className="mt-3 flex flex-wrap gap-x-5 gap-y-1 text-sm">
        {parts.map(({ project, memory }) => (
          <li key={project.id} className="flex items-center gap-2">
            <span className="size-2.5 rounded-[3px]" style={{ background: hueOf(project.id) }} />
            {project.name} <span className="text-soft">{bytes(memory)}</span>
          </li>
        ))}
      </ul>
    </div>
  )
}

function Now({ projects }: { projects: Project[] }) {
  const loads = projects.flatMap((p) => loadOf(p) ?? [])
  const cpu = loads.reduce((sum, l) => sum + l.cpu, 0)
  const memory = loads.reduce((sum, l) => sum + l.memory, 0)
  const idle = !projects.some((p) => ['running', 'starting', 'degraded', 'stopping'].includes(p.state))
  return (
    <section aria-label="Right now" className="flex flex-col rounded-lg border border-line bg-panel p-6">
      <div className="mb-6 flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1">
        <h2 className="text-lg">Right now</h2>
        {!idle && (
          <p className="text-soft">
            <span className="text-foreground">{cpu.toFixed(1)}%</span> processor and <span className="text-foreground">{bytes(memory)}</span> of memory
          </p>
        )}
      </div>
      {idle ? (
        <p className="my-auto max-w-[42ch] pb-4 text-soft">Nothing is running. Start a project and its processor and memory use show up here, live.</p>
      ) : (
        <div className="grid flex-1 content-between gap-6">
          <Processor projects={projects} />
          <Memory projects={projects} />
        </div>
      )}
    </section>
  )
}

const DAY = 86_400

/** An engine from before 1.2 has no list across projects, so ask for each project's own. */
async function activity(projects: Project[]): Promise<ActivityRun[]> {
  try {
    return (await api.get<{ runs: ActivityRun[] }>('/activity?days=7')).runs
  } catch (error) {
    if (!(error instanceof ApiError) || error.status !== 404) throw error
    const lists = await Promise.all(projects.map(async (p) => (await api.get<RunRecord[]>(`/projects/${p.id}/runs`)).map((r) => ({ ...r, project_id: p.id }))))
    return lists.flat().map((r) => ({ ...r, end_known: r.result !== 'interrupted' }))
  }
}

function Row({ project, runs, start, now }: { project: Project; runs: ActivityRun[]; start: number; now: number }) {
  const hue = useHue(project.id)
  const [shown, setShown] = useState<ActivityRun | null>(null)
  const span = 7 * DAY
  const x = (t: number) => Math.min(Math.max((t - start) / span, 0), 1)
  const end = (r: ActivityRun) => (!r.end_known ? r.started_at : (r.ended_at ?? now))
  const total = runs.reduce((sum, r) => sum + Math.max(0, end(r) - Math.max(r.started_at, start)), 0)
  const failed = runs.filter((r) => r.result === 'failed').length
  const words = `${runs.length} ${runs.length === 1 ? 'run' : 'runs'}, ${duration(total)} in all${failed ? `, ${failed} failed` : ''}`
  return (
    <li className="contents">
      <Link href={`/projects/${project.id}`} className="truncate rounded-sm pr-3 text-sm outline-none hover:text-sky focus-visible:ring-2 focus-visible:ring-ring" aria-label={`${project.name}: ${words}`}>
        {project.name}
      </Link>
      <div className="relative h-7">
        {runs.map((run) => {
          const bad = run.result === 'failed'
          return (
            <span
              key={run.id}
              onPointerEnter={() => setShown(run)}
              onPointerLeave={() => setShown(null)}
              className="absolute inset-y-0 flex min-w-1.5 items-center"
              style={{ left: `${x(run.started_at) * 100}%`, width: `${(x(end(run)) - x(run.started_at)) * 100}%` }}
            >
              <span
                className={cn('w-full rounded-[3px]', bad ? 'h-4 max-w-1.5 bg-fault' : 'h-3', shown === run && 'brightness-125')}
                style={bad ? undefined : { background: hue, opacity: run.end_known ? 1 : 0.55 }}
              />
            </span>
          )
        })}
        {shown && (
          <Tip x={(x(shown.started_at) + x(end(shown))) / 2}>
            <strong className="font-semibold">{shown.result === 'failed' ? "Didn't start or failed" : shown.ended_at ? (shown.end_known ? `Ran for ${duration(shown.ended_at - shown.started_at)}` : 'Cut off when Omni closed') : `Running for ${duration(now - shown.started_at)}`}</strong>
            <span className="block text-soft">Started {moment(shown.started_at)}</span>
            {shown.failure && shown.end_known && <span className="line-clamp-3 block break-words text-soft">{shown.failure}</span>}
          </Tip>
        )}
      </div>
      <span className="pl-3 text-right text-sm text-soft">{duration(total)}</span>
    </li>
  )
}

/** When each project ran over the last seven days. */
function Week({ projects }: { projects: Project[] }) {
  const now = useNow(true, 30_000)
  const signature = projects.map((p) => `${p.run?.id ?? ''}${p.run?.ended_at ? 'x' : ''}`).join()
  const { data } = useQuery({
    queryKey: ['activity', projects.length, signature],
    queryFn: () => activity(projects),
    placeholderData: (previous) => previous,
  })
  const start = new Date().setHours(0, 0, 0, 0) / 1000 - 6 * DAY
  const rows = useMemo(() => {
    const recent = (data ?? []).filter((r) => (r.ended_at ?? Infinity) >= start)
    return projects.flatMap((project) => {
      const runs = recent.filter((r) => r.project_id === project.id)
      return runs.length ? [{ project, runs }] : []
    })
  }, [data, projects, start])
  const days = Array.from({ length: 7 }, (_, i) => new Date((start + (i + 0.5) * DAY) * 1000))
  const failed = rows.some((r) => r.runs.some((run) => run.result === 'failed'))
  return (
    <section aria-label="This week" className="flex flex-col rounded-lg border border-line bg-panel p-6">
      <div className="mb-5 flex flex-wrap items-baseline justify-between gap-x-6 gap-y-1">
        <h2 className="text-lg">The last seven days</h2>
        {failed && (
          <p className="flex items-center gap-2 text-sm text-soft">
            <span className="h-3.5 w-1.5 rounded-[3px] bg-fault" /> Failed
          </p>
        )}
      </div>
      {data && !rows.length ? (
        <p className="my-auto max-w-[42ch] pb-4 text-soft">No project ran this week. Every run from now on is drawn here, so you can see what you've been working on.</p>
      ) : (
        <div className="relative grid flex-1 grid-cols-[minmax(4rem,8.5rem)_1fr_auto] content-start items-center" style={{ gridTemplateRows: `repeat(${Math.max(rows.length, 1)}, minmax(1.75rem, 2.5rem)) auto` }}>
          <div className="pointer-events-none col-start-2 row-span-full row-start-1 grid h-full grid-cols-7 self-stretch" style={{ gridRowEnd: rows.length + 1 }} aria-hidden>
            {days.map((_, i) => (
              <span key={i} className={cn('border-l border-line', i === 6 && 'bg-raised/35')} />
            ))}
          </div>
          <ul className="col-span-3 col-start-1 row-start-1 grid grid-cols-subgrid grid-rows-subgrid items-center self-stretch" style={{ gridRowEnd: rows.length + 1 }}>
            {rows.map(({ project, runs }) => (
              <Row key={project.id} project={project} runs={runs} start={start} now={now} />
            ))}
          </ul>
          <div className="col-start-2 grid grid-cols-7 pt-2 text-xs text-soft" style={{ gridRowStart: rows.length + 1 }} aria-hidden>
            {days.map((d, i) => (
              <span key={i} className={cn('text-center', i === 6 && 'text-foreground')}>
                {i === 6 ? 'Today' : d.toLocaleDateString(undefined, { weekday: 'short' })}
              </span>
            ))}
          </div>
        </div>
      )}
    </section>
  )
}

export function Overview({ projects }: { projects: Project[] }) {
  return (
    <div className="grid gap-5 @4xl:grid-cols-[minmax(0,5fr)_minmax(0,6fr)]">
      <Now projects={projects} />
      <Week projects={projects} />
    </div>
  )
}

/** A small line of recent load, for cards and service tiles. */
export function Spark({ values, label, className }: { values: number[]; label: string; className?: string }) {
  if (values.length < 2) return <span className={className} />
  const top = Math.max(...values, 1)
  const points = values.map((v, i) => `${((90 - values.length + i) / 89) * 100},${96 - (v / top) * 88}`)
  return (
    <svg viewBox="0 0 100 100" preserveAspectRatio="none" className={cn('overflow-visible', className)} role="img" aria-label={label}>
      <polygon points={`${points[0].split(',')[0]},100 ${points.join(' ')} 100,100`} fill="var(--sky)" opacity="0.12" />
      <polyline points={points.join(' ')} fill="none" stroke="var(--sky)" strokeWidth="1.75" strokeLinejoin="round" vectorEffect="non-scaling-stroke" />
    </svg>
  )
}
