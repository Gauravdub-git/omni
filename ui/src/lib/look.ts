/** Each project keeps one colour for good, whatever else is added or removed. */
import { useQuery } from '@tanstack/react-query'
import { useSyncExternalStore } from 'react'

import { api } from './api'
import type { Project } from './types'

// Checked for contrast on the panels and for colour blindness, in this order.
export const HUES = ['#338ced', '#e76624', '#00a888', '#d28e05', '#e24d8b', '#0aac23', '#9887ef', '#eb6263']

const KEY = 'omni-colours'
let slots: Record<string, number> = JSON.parse(localStorage.getItem(KEY) || '{}')
const listeners = new Set<() => void>()

/** Gives new projects the least used colour. Called whenever the list of projects arrives. */
export function assignHues(projects: Project[]) {
  const missing = projects.filter((p) => !(p.id in slots)).sort((a, b) => a.created_at - b.created_at)
  if (!missing.length) return
  const next = Object.fromEntries(Object.entries(slots).filter(([id]) => projects.some((p) => p.id === id)))
  for (const project of missing) {
    const used = HUES.map((_, i) => Object.values(next).filter((n) => n === i).length)
    next[project.id] = used.indexOf(Math.min(...used))
  }
  slots = next
  localStorage.setItem(KEY, JSON.stringify(slots))
  listeners.forEach((f) => f())
}

export const hueOf = (id: string) => HUES[slots[id] ?? 0]

export function useHue(id: string) {
  useSyncExternalStore(
    (notify) => (listeners.add(notify), () => listeners.delete(notify)),
    () => slots,
  )
  return hueOf(id)
}

/** The picture needs the session header, so it's fetched rather than linked. */
export function usePicture(project: Project) {
  const { data } = useQuery({
    queryKey: ['picture', project.id, project.picture],
    queryFn: async () => URL.createObjectURL(await api.blob(`/projects/${project.id}/picture`)),
    enabled: !!project.picture,
    staleTime: Infinity,
    gcTime: Infinity,
    retry: false,
  })
  return project.picture ? data : undefined
}

/** Small, repeatable randomness, so a project's artwork is the same every time. */
export function dice(seed: string) {
  let h = 2166136261
  for (const c of seed) h = Math.imul(h ^ c.charCodeAt(0), 16777619)
  return () => {
    h = Math.imul(h ^ (h >>> 15), 2246822507)
    h = Math.imul(h ^ (h >>> 13), 3266489909)
    h ^= h >>> 16
    return (h >>> 0) / 4294967296
  }
}
