import { useEffect, useState } from 'react'

import type { Definition, Need, Project, ServiceDef, ServiceStateName } from './types'

export function useNow(active = true, every = 1000) {
  const [now, setNow] = useState(Date.now())
  useEffect(() => {
    if (!active) return
    const id = setInterval(() => setNow(Date.now()), every)
    return () => clearInterval(id)
  }, [active, every])
  return now / 1000
}

export function duration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds))
  if (s < 60) return `${s} s`
  const m = Math.floor(s / 60)
  if (m < 60) return `${m} min`
  const h = Math.floor(m / 60)
  return h < 24 ? `${h} h ${m % 60} min` : `${Math.floor(h / 24)} d ${h % 24} h`
}

export function moment(seconds: number): string {
  const date = new Date(seconds * 1000)
  const today = new Date().toDateString() === date.toDateString()
  return date.toLocaleString(undefined, {
    ...(!today && { day: 'numeric', month: 'short' }),
    hour: 'numeric',
    minute: '2-digit',
  })
}

export function bytes(value: number): string {
  return value < 1024 ** 3 ? `${Math.round(value / 1024 ** 2)} MB` : `${(value / 1024 ** 3).toFixed(1)} GB`
}

export const serviceWords: Record<ServiceStateName, string> = {
  waiting: 'Waiting its turn',
  starting: 'Starting',
  running: 'Running',
  restarting: 'Restarting',
  stopping: 'Stopping',
  stopped: 'Stopped',
  exiting: 'Stopping',
  completed: 'Finished',
  failed: 'Failed',
  interrupted: 'Interrupted',
}

/** Services grouped by when they start: each layer waits for the one before. */
export function layers(services: ServiceDef[]): ServiceDef[][] {
  const depth = new Map<string, number>()
  const of = (name: string, trail: string[] = []): number => {
    if (depth.has(name)) return depth.get(name)!
    const spec = services.find((s) => s.name === name)
    if (!spec || trail.includes(name)) return 0
    const value = Math.max(-1, ...spec.depends_on.map((d) => of(d, [...trail, name]))) + 1
    depth.set(name, value)
    return value
  }
  const out: ServiceDef[][] = []
  services.forEach((s) => (out[of(s.name)] ??= []).push(s))
  return out.filter(Boolean)
}

const both = (names: string[]) => (names.length < 2 ? names.join('') : `${names.slice(0, -1).join(', ')} and ${names.at(-1)}`)

/** "feed, then rules and alerts, then dashboard on port 8806" */
export function sequence({ services, url }: Definition): string {
  const site = url ? Number(new URL(url).port) : null
  const named = (s: ServiceDef) => s.name + (s.port && (services.length === 1 || s.port === site) ? ` on port ${s.port}` : '')
  return layers(services)
    .map((layer) => both(layer.map(named)))
    .join(', then ')
}

export const needsOf = (project: Project): Need[] => project.needs ?? []
export const installable = (needs: Need[]) => needs.some((n) => n.status === 'install')

/** Once a project has run, what looks missing is only a note and not a reason to hold it back. */
export const needsSetup = (project: Project) =>
  project.state === 'stopped' && !project.last_run?.ready_at && needsOf(project).some((n) => n.status !== 'ready')

export function gap(need: Need): string {
  if (need.kind === 'packages' && need.status === 'install') {
    const n = need.missing.length
    return n === 1 ? `${need.missing[0]} isn't installed` : `${n} Python packages aren't installed`
  }
  if (need.kind === 'modules' && need.status === 'install') {
    const n = need.missing.length
    return n === 1 ? `${need.missing[0]} isn't installed` : `${n} npm packages aren't installed`
  }
  return need.status === 'ready' ? need.title : need.detail
}

export interface Situation {
  state: string
  tone: '' | 'text-warm' | 'text-fault'
  detail: string
  /** Share of services that are up, from 0 to 1. */
  up: number
}

/** The two lines on a card: how the project is, and the one thing worth knowing about it. */
export function situation(project: Project, now: number): Situation {
  const specs = project.definition.services
  const live = (name: string) => project.services[name]?.state
  const ready = specs.filter((s) => ['running', 'completed'].includes(live(s.name) ?? ''))
  const active = !['stopped', 'failed', 'blocked', 'external', 'installing'].includes(project.state)
  const up = project.state === 'running' ? 1 : active ? ready.length / specs.length : 0
  const say = (state: string, detail: string, tone: Situation['tone'] = ''): Situation => ({ state, tone, detail, up })
  const step = project.operation?.status === 'running' ? project.operation.steps.findLast((s) => s.status === 'active') : undefined

  switch (project.state) {
    case 'running': {
      const since = project.run?.ready_at ? ` for ${duration(now - project.run.ready_at)}` : ''
      return say(`Running${since}`, sequence(project.definition))
    }
    case 'starting': {
      const coming = specs.filter((s) => live(s.name) === 'starting').map((s) => s.name)
      const parts = [
        ready.length && `${both(ready.map((s) => s.name))} ${ready.length === 1 ? 'is' : 'are'} ready`,
        coming.length && `${both(coming)} ${coming.length === 1 ? 'is' : 'are'} coming up`,
      ].filter(Boolean)
      return say('Starting', parts.join(', ') || (step?.label ?? ''))
    }
    case 'stopping':
      return say('Stopping', step?.label ?? '')
    case 'installing':
      return say('Installing', step?.label ?? '')
    case 'external':
      return say('Running outside Omni', "Omni didn't start it, so it leaves it alone")
    case 'blocked':
      if (project.review_needed) return say('Changed outside Omni', 'Check the new launch instructions before it starts', 'text-warm')
      return say(
        'Needs attention',
        project.issues[0]?.message ?? (project.attention ? `Port ${project.attention.port} is taken by ${project.attention.name ?? 'another program'}` : ''),
        'text-warm',
      )
    case 'failed':
    case 'degraded': {
      const failed = Object.values(project.services).find((s) => s.state === 'failed')
      return say(project.state === 'failed' ? 'Failed' : 'Partly down', failed ? `${failed.name}: ${failed.failure}` : (project.run?.failure ?? ''), 'text-fault')
    }
  }
  if (project.operation?.kind === 'setup' && project.operation.status === 'failed')
    return say("Installing didn't finish", project.operation.error ?? '', 'text-fault')
  if (needsSetup(project)) {
    const missing = needsOf(project).filter((n) => n.status !== 'ready')
    return say('Stopped, needs setup', gap(missing.find((n) => n.status === 'install') ?? missing[0]), 'text-warm')
  }
  if (project.last_run === undefined) return say('Stopped', sequence(project.definition))
  return say('Stopped', project.last_run ? `Last ran ${ago(project.last_run.started_at)}` : 'Not run yet')
}

export type Light = 'live' | 'moving' | 'warm' | 'fault' | 'off'

/** The small light beside a project's name. Its meaning is always written next to it as well. */
export function lightOf(project: Project, tone: Situation['tone']): Light {
  if (tone) return tone === 'text-fault' ? 'fault' : 'warm'
  if (project.state === 'running') return 'live'
  return ['starting', 'stopping', 'installing'].includes(project.state) ? 'moving' : 'off'
}

/** What the project uses right now, all its services together. */
export function loadOf(project: Project) {
  const live = Object.values(project.services).flatMap((s) => (s.metrics ? [s.metrics] : []))
  return live.length ? { cpu: live.reduce((sum, m) => sum + m.cpu, 0), memory: live.reduce((sum, m) => sum + m.memory, 0) } : null
}

const runners = { npm: 'Node.js', node: 'Node.js', python: 'Python', executable: 'Program' }

/** What it's built with. An older engine doesn't say, so then it's just the language. */
export const stackOf = (project: Project) => [
  ...new Set(project.definition.services.flatMap((s) => project.stack?.[s.name] ?? [runners[s.runner]])),
]

/** Today at 9:14 am, yesterday, 3 Dec. */
function ago(seconds: number): string {
  const date = new Date(seconds * 1000)
  const days = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(date).setHours(0, 0, 0, 0)) / 86_400_000)
  const time = date.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' })
  if (days === 0) return `today at ${time}`
  if (days === 1) return `yesterday at ${time}`
  return `on ${date.toLocaleDateString(undefined, { day: 'numeric', month: 'short', ...(days > 300 && { year: 'numeric' }) })}`
}

/** Split a command line the way people type it: spaces separate, quotes group. */
export function splitArgs(text: string): string[] {
  const out: string[] = []
  let current = ''
  let open = false
  let started = false
  for (const c of text) {
    if (c === '"') {
      open = !open
      started = true
    } else if (/\s/.test(c) && !open) {
      if (started) out.push(current)
      current = ''
      started = false
    } else {
      current += c
      started = true
    }
  }
  if (started) out.push(current)
  return out
}

export const joinArgs = (args: string[]) => args.map((a) => (a === '' || /\s/.test(a) ? `"${a}"` : a)).join(' ')

export function parseEnv(text: string): Record<string, string> {
  const out: Record<string, string> = {}
  for (const line of text.split('\n')) {
    const at = line.indexOf('=')
    const key = (at < 0 ? line : line.slice(0, at)).trim()
    if (key && !key.startsWith('#')) out[key] = at < 0 ? '' : line.slice(at + 1).trim()
  }
  return out
}

export const formatEnv = (env: Record<string, string>) =>
  Object.entries(env)
    .map(([k, v]) => `${k}=${v}`)
    .join('\n')

export const blankService = (partial: Partial<ServiceDef> = {}): ServiceDef => ({
  name: '',
  runner: 'npm',
  target: '',
  module: false,
  package_manager: 'npm',
  args: [],
  cwd: '.',
  runtime: null,
  env_file: null,
  env: {},
  depends_on: [],
  port: null,
  color: true,
  readiness: { type: 'auto', path: '', timeout: 60 },
  stop: { method: 'auto', url: null, grace: 10 },
  restart: { enabled: false, max_attempts: 3, window_minutes: 10 },
  ...partial,
})

export const fullDefinition = (d: Omit<Definition, 'services' | 'schema_version'> & { services: Partial<ServiceDef>[] }): Definition => ({
  ...d,
  schema_version: 1,
  services: d.services.map(blankService),
})
