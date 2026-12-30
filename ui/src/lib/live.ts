/**
 * Live state. A snapshot is loaded after every (re)connection and events are
 * applied on top of it; sequence numbers decide which copy is newer.
 * Reconnecting only ever reads, so it can't repeat a start.
 */
import { QueryClient, useQuery } from '@tanstack/react-query'
import { useSyncExternalStore } from 'react'

import { api, getSession, signOut } from './api'
import { assignHues } from './look'
import type { LogLine, Metrics, Project, Snapshot } from './types'

export const queryClient = new QueryClient({
  defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false, staleTime: 5_000 } },
})

export type Connection = 'connecting' | 'live' | 'lost' | 'closed'
export interface LogEvent {
  project_id: string
  run_id: number
  service: string
  lines: LogLine[]
  dropped: number
}
type Listener<T> = (value: T) => void

const SNAPSHOT = ['snapshot']
const logListeners = new Set<Listener<LogEvent | 'reload'>>()
const stateListeners = new Set<() => void>()
export type Sample = Metrics & { t: number }
const history = new Map<string, Sample[]>()
const KEPT = 90 // three minutes, one sample every two seconds
let connection: Connection = 'connecting'
let socket: WebSocket | null = null
let watching: string | null = null
let attempts = 0
let timer = 0

function setConnection(next: Connection) {
  if (next === connection) return
  connection = next
  stateListeners.forEach((f) => f())
}

async function loadSnapshot(): Promise<Snapshot> {
  const fresh = await api.get<Snapshot>('/snapshot')
  assignHues(fresh.projects)
  const held = queryClient.getQueryData<Snapshot>(SNAPSHOT)
  if (held?.epoch !== fresh.epoch) return fresh
  return {
    ...fresh,
    projects: fresh.projects.map((p) => {
      const mine = held.projects.find((h) => h.id === p.id)
      return mine && mine.seq > p.seq ? mine : p
    }),
  }
}

/** What the engine measured before this page opened. An older engine doesn't have it, and the charts just start empty. */
async function loadHistory() {
  const past = await api.get<Record<string, { t: number; services: Record<string, Metrics> }[]>>('/load').catch(() => null)
  for (const [id, samples] of Object.entries(past ?? {})) {
    const byService = new Map<string, Sample[]>()
    for (const { t, services } of samples)
      for (const [name, sample] of Object.entries(services)) byService.set(name, [...(byService.get(name) ?? []), { ...sample, t }])
    for (const [name, earlier] of byService) {
      const key = `${id}/${name}`
      const seen = history.get(key) ?? []
      history.set(key, [...earlier.filter((s) => !seen.length || s.t < seen[0].t), ...seen].slice(-KEPT))
    }
  }
}

export const useSnapshot = () =>
  useQuery({ queryKey: SNAPSHOT, queryFn: loadSnapshot, staleTime: Infinity, enabled: !!getSession() })

export const reload = () => queryClient.invalidateQueries({ queryKey: SNAPSHOT })

export function putProject(project: Project) {
  queryClient.setQueryData<Snapshot>(SNAPSHOT, (held) => {
    if (!held) return held
    const index = held.projects.findIndex((p) => p.id === project.id)
    if (index < 0) {
      assignHues([...held.projects, project])
      return { ...held, projects: [...held.projects, project] }
    }
    if (held.projects[index].seq > project.seq) return held
    return { ...held, projects: held.projects.with(index, project) }
  })
}

function receive(event: { seq: number; epoch: string; type: string; data: never }) {
  const held = queryClient.getQueryData<Snapshot>(SNAPSHOT)
  switch (event.type) {
    case 'hello':
      attempts = 0
      setConnection('live')
      if (watching) socket?.send(JSON.stringify({ watch: watching }))
      void reload()
      void loadHistory()
      logListeners.forEach((f) => f('reload'))
      return
    case 'resync':
      void reload()
      logListeners.forEach((f) => f('reload'))
      return
    case 'project': {
      const project = event.data as Project
      if (held && held.epoch !== event.epoch) return void reload()
      putProject({ ...project, seq: event.seq })
      void queryClient.invalidateQueries({ queryKey: ['runs', project.id] })
      return
    }
    case 'project_removed': {
      const { id } = event.data as { id: string }
      queryClient.setQueryData<Snapshot>(SNAPSHOT, (s) => s && { ...s, projects: s.projects.filter((p) => p.id !== id) })
      void reload()
      return
    }
    case 'metrics': {
      const { project_id, t, services } = event.data as { project_id: string; t: number; services: Record<string, Metrics> }
      for (const [name, sample] of Object.entries(services)) {
        const key = `${project_id}/${name}`
        history.set(key, [...(history.get(key) ?? []).slice(1 - KEPT), { ...sample, t }])
      }
      queryClient.setQueryData<Snapshot>(
        SNAPSHOT,
        (s) =>
          s && {
            ...s,
            projects: s.projects.map((p) =>
              p.id !== project_id
                ? p
                : {
                    ...p,
                    services: Object.fromEntries(
                      Object.entries(p.services).map(([name, live]) => [
                        name,
                        services[name] && live.pid ? { ...live, metrics: services[name] } : live,
                      ]),
                    ),
                  },
            ),
          },
      )
      return
    }
    case 'logs':
      logListeners.forEach((f) => f(event.data as LogEvent))
      return
    case 'logs_cleared':
      logListeners.forEach((f) => f('reload'))
      return
    case 'workspaces':
    case 'schedules':
      void reload()
      return
    case 'closing':
      setConnection('closed')
      return
  }
}

export function connect() {
  const session = getSession()
  if (!session || connection === 'closed') return
  clearTimeout(timer)
  const current = new WebSocket(`ws://${location.host}/api/v1/events`)
  socket = current
  current.onopen = () => current.send(JSON.stringify({ session }))
  current.onmessage = (message) => receive(JSON.parse(message.data))
  current.onclose = (event) => {
    if (socket !== current) return
    if (event.code === 4401) return signOut()
    if (connection === 'closed') return
    setConnection('lost')
    attempts += 1
    timer = window.setTimeout(connect, Math.min(500 * 2 ** Math.min(attempts, 5), 10_000))
  }
}

export const useConnection = () =>
  useSyncExternalStore(
    (notify) => {
      stateListeners.add(notify)
      return () => stateListeners.delete(notify)
    },
    () => connection,
  )

/** Ask the engine for one project's output; only dashboards showing it receive it. */
export function watchLogs(projectId: string, listener: Listener<LogEvent | 'reload'>) {
  logListeners.add(listener)
  watching = projectId
  if (socket?.readyState === WebSocket.OPEN && connection === 'live') socket.send(JSON.stringify({ watch: projectId }))
  return () => {
    logListeners.delete(listener)
  }
}

export const metricHistory = (projectId: string, service: string) => history.get(`${projectId}/${service}`) ?? []

/** Everything's load added up, on an even two-second scale ending now. null before anything was measured. */
export function totalLoad(projects: Project[], now: number): (Metrics & { t: number })[] {
  const lists = projects.flatMap((p) => p.definition.services.map((s) => metricHistory(p.id, s.name))).filter((l) => l.length)
  const first = Math.min(...lists.map((l) => l[0].t))
  const out: Sample[] = []
  for (let i = KEPT - 1; i >= 0; i--) {
    const t = now - i * 2
    if (t < first) continue
    const sum = { t, cpu: 0, memory: 0, processes: 0 }
    for (const list of lists) {
      const near = list.findLast((s) => s.t <= t + 1)
      if (!near || t - near.t > 6) continue // it had stopped by then
      sum.cpu += near.cpu
      sum.memory += near.memory
      sum.processes += near.processes
    }
    out.push(sum)
  }
  return out
}
