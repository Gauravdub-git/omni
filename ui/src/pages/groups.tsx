import { Pencil, Plus, Trash2 } from 'lucide-react'
import { useState } from 'react'

import { attempt } from '@/components/actions'
import { Mark } from '@/components/cover'
import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectGroup, SelectItem, SelectLabel, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { api } from '@/lib/api'
import { reload } from '@/lib/live'
import type { Schedule, Snapshot, Workspace } from '@/lib/types'

export function Workspaces({ snapshot }: { snapshot: Snapshot }) {
  const [editing, setEditing] = useState<Partial<Workspace> | null>(null)
  const members = (w: Workspace) => snapshot.projects.filter((p) => w.project_ids.includes(p.id))
  return (
    <div className="grid max-w-3xl gap-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1>Workspaces</h1>
          <p className="mt-2 text-soft">Projects you use together, started or stopped with one button on the Projects page.</p>
        </div>
        <Button disabled={!snapshot.projects.length} onClick={() => setEditing({ name: '', project_ids: [] })}>
          <Plus /> New workspace
        </Button>
      </div>
      {snapshot.workspaces.length > 0 && (
        <ul className="divide-y divide-line overflow-hidden rounded-lg border border-line bg-panel">
          {snapshot.workspaces.map((w) => (
            <li key={w.id} className="flex items-center gap-4 px-6 py-4">
              <div className="min-w-0 flex-1">
                <p className="text-lg font-semibold">{w.name}</p>
                <ul className="mt-2 flex flex-wrap gap-x-5 gap-y-2 text-sm">
                  {members(w).map((p) => (
                    <li key={p.id} className="flex items-center gap-2.5">
                      <Mark id={p.id} name={p.name} className="size-6 text-xs" />
                      {p.name}
                    </li>
                  ))}
                  {!members(w).length && <li className="text-soft">No projects yet</li>}
                </ul>
              </div>
              <Button size="icon-sm" variant="ghost" aria-label={`Edit ${w.name}`} onClick={() => setEditing(w)}>
                <Pencil />
              </Button>
              <Button
                size="icon-sm"
                variant="ghost"
                aria-label={`Delete ${w.name}`}
                onClick={() => attempt(api.remove(`/workspaces/${w.id}`).then(reload), `${w.name} deleted`)}
              >
                <Trash2 />
              </Button>
            </li>
          ))}
        </ul>
      )}
      {!snapshot.projects.length && <p className="text-soft">Add a project first, then group it here.</p>}
      {snapshot.projects.length > 0 && !snapshot.workspaces.length && (
        <p className="rounded-lg border border-dashed border-edge/60 px-6 py-10 text-center text-soft">
          No workspaces yet. Group a website with the services it needs, and start them all at once.
        </p>
      )}
      <Dialog open={!!editing} onOpenChange={(open) => !open && setEditing(null)}>
        <DialogContent className="bg-panel" aria-describedby={undefined}>
          <DialogHeader>
            <DialogTitle>{editing?.id ? 'Edit workspace' : 'New workspace'}</DialogTitle>
          </DialogHeader>
          {editing && (
            <form
              className="grid gap-5"
              onSubmit={async (event) => {
                event.preventDefault()
                const body = { name: editing.name!.trim(), project_ids: editing.project_ids }
                const done = await attempt(editing.id ? api.put(`/workspaces/${editing.id}`, body) : api.post('/workspaces', body))
                if (done) {
                  setEditing(null)
                  void reload()
                }
              }}
            >
              <div className="grid gap-1.5">
                <Label htmlFor="workspace-name">Name</Label>
                <Input
                  id="workspace-name"
                  value={editing.name}
                  onChange={(e) => setEditing({ ...editing, name: e.target.value })}
                  placeholder="Development"
                />
              </div>
              <fieldset className="grid gap-2">
                <legend className="mb-2 text-sm font-medium">Projects</legend>
                {snapshot.projects.map((p) => (
                  <label key={p.id} className="flex items-center gap-2.5">
                    <Checkbox
                      checked={editing.project_ids!.includes(p.id)}
                      onCheckedChange={(on) =>
                        setEditing({
                          ...editing,
                          project_ids: on ? [...editing.project_ids!, p.id] : editing.project_ids!.filter((id) => id !== p.id),
                        })
                      }
                    />
                    {p.name}
                  </label>
                ))}
              </fieldset>
              <DialogFooter>
                <Button type="submit" disabled={!editing.name?.trim() || !editing.project_ids?.length}>
                  Save workspace
                </Button>
              </DialogFooter>
            </form>
          )}
        </DialogContent>
      </Dialog>
    </div>
  )
}

const dayNames = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun']

function daysText(days: number[]) {
  if (days.length === 7) return 'every day'
  if (days.join() === '0,1,2,3,4') return 'on weekdays'
  if (days.join() === '5,6') return 'at weekends'
  return 'on ' + days.map((d) => dayNames[d]).join(', ')
}

const clock = (time: string) =>
  new Date(`2000-01-01T${time}`).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' })

export function Schedules({ snapshot }: { snapshot: Snapshot }) {
  const [editing, setEditing] = useState<(Omit<Schedule, 'id' | 'last_fired' | 'last_result'> & { id?: string }) | null>(null)
  const { projects, workspaces, schedules } = snapshot
  const nameOf = (s: { target_type: string; target_id: string }) =>
    (s.target_type === 'project' ? projects : workspaces).find((t) => t.id === s.target_id)?.name ?? 'Something removed'
  const body = (s: NonNullable<typeof editing>) => ({
    target_type: s.target_type,
    target_id: s.target_id,
    action: s.action,
    time: s.time,
    days: s.days,
    enabled: s.enabled,
  })
  return (
    <div className="grid max-w-3xl gap-6">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1>Schedules</h1>
          <p className="mt-2 max-w-[60ch] text-soft">
            Start or stop things at set times. Schedules only run while Omni is open, and a missed time isn't made up later.
          </p>
        </div>
        <Button
          disabled={!projects.length}
          onClick={() =>
            setEditing({ target_type: 'project', target_id: projects[0].id, action: 'start', time: '09:00', days: [0, 1, 2, 3, 4], enabled: true })
          }
        >
          <Plus /> New schedule
        </Button>
      </div>
      {schedules.length > 0 && (
        <ul className="divide-y divide-line overflow-hidden rounded-lg border border-line bg-panel">
          {schedules.map((s) => (
            <li key={s.id} className="flex items-center gap-4 px-6 py-4">
              <Switch
                checked={s.enabled}
                aria-label={`${s.enabled ? 'Turn off' : 'Turn on'} this schedule`}
                onCheckedChange={(enabled) => attempt(api.put(`/schedules/${s.id}`, body({ ...s, enabled })).then(reload))}
              />
              <div className="min-w-0 flex-1">
                <p className={s.enabled ? 'text-lg' : 'text-lg text-soft'}>
                  {s.action === 'start' ? 'Start' : 'Stop'} <span className="font-semibold">{nameOf(s)}</span> at{' '}
                  <span className="tabular-nums">{clock(s.time)}</span> {daysText(s.days)}
                </p>
                {s.last_fired && (
                  <p className="text-sm text-soft">
                    Last ran {s.last_fired}. {s.last_result}
                  </p>
                )}
              </div>
              <Button size="icon-sm" variant="ghost" aria-label="Edit schedule" onClick={() => setEditing(s)}>
                <Pencil />
              </Button>
              <Button
                size="icon-sm"
                variant="ghost"
                aria-label="Delete schedule"
                onClick={() => attempt(api.remove(`/schedules/${s.id}`).then(reload), 'Schedule deleted')}
              >
                <Trash2 />
              </Button>
            </li>
          ))}
        </ul>
      )}
      {!projects.length && <p className="text-soft">Add a project first, then schedule it here.</p>}
      {projects.length > 0 && !schedules.length && (
        <p className="rounded-lg border border-dashed border-edge/60 px-6 py-10 text-center text-soft">
          No schedules yet. Have a project running before you sit down, or stopped when you're done for the day.
        </p>
      )}
      <Dialog open={!!editing} onOpenChange={(open) => !open && setEditing(null)}>
        <DialogContent className="bg-panel" aria-describedby={undefined}>
          <DialogHeader>
            <DialogTitle>{editing?.id ? 'Edit schedule' : 'New schedule'}</DialogTitle>
          </DialogHeader>
          {editing && (
            <form
              className="grid gap-5"
              onSubmit={async (event) => {
                event.preventDefault()
                const done = await attempt(
                  editing.id ? api.put(`/schedules/${editing.id}`, body(editing)) : api.post('/schedules', body(editing)),
                )
                if (done) {
                  setEditing(null)
                  void reload()
                }
              }}
            >
              <div className="grid grid-cols-[7rem_1fr] gap-3">
                <div className="grid gap-1.5">
                  <Label htmlFor="schedule-action">Do</Label>
                  <Select value={editing.action} onValueChange={(v) => setEditing({ ...editing, action: v as 'start' | 'stop' })}>
                    <SelectTrigger id="schedule-action" className="w-full">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="start">Start</SelectItem>
                      <SelectItem value="stop">Stop</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div className="grid gap-1.5">
                  <Label htmlFor="schedule-target">What</Label>
                  <Select
                    value={`${editing.target_type}:${editing.target_id}`}
                    onValueChange={(v) => {
                      const [target_type, target_id] = v.split(':')
                      setEditing({ ...editing, target_type: target_type as 'project' | 'workspace', target_id })
                    }}
                  >
                    <SelectTrigger id="schedule-target" className="w-full">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectGroup>
                        <SelectLabel>Projects</SelectLabel>
                        {projects.map((p) => (
                          <SelectItem key={p.id} value={`project:${p.id}`}>
                            {p.name}
                          </SelectItem>
                        ))}
                      </SelectGroup>
                      {workspaces.length > 0 && (
                        <SelectGroup>
                          <SelectLabel>Workspaces</SelectLabel>
                          {workspaces.map((w) => (
                            <SelectItem key={w.id} value={`workspace:${w.id}`}>
                              {w.name}
                            </SelectItem>
                          ))}
                        </SelectGroup>
                      )}
                    </SelectContent>
                  </Select>
                </div>
              </div>
              <div className="grid gap-1.5">
                <Label htmlFor="schedule-time">Time</Label>
                <Input
                  id="schedule-time"
                  type="time"
                  className="w-36"
                  value={editing.time}
                  onChange={(e) => setEditing({ ...editing, time: e.target.value })}
                />
              </div>
              <fieldset>
                <legend className="mb-2 text-sm font-medium">Days</legend>
                <div className="flex flex-wrap gap-1.5">
                  {dayNames.map((name, day) => {
                    const on = editing.days.includes(day)
                    return (
                      <Button
                        key={name}
                        type="button"
                        size="sm"
                        variant={on ? 'default' : 'outline'}
                        aria-pressed={on}
                        onClick={() =>
                          setEditing({ ...editing, days: on ? editing.days.filter((d) => d !== day) : [...editing.days, day].sort() })
                        }
                      >
                        {name}
                      </Button>
                    )
                  })}
                </div>
              </fieldset>
              <DialogFooter>
                <Button type="submit" disabled={!editing.days.length || !editing.time}>
                  Save schedule
                </Button>
              </DialogFooter>
            </form>
          )}
        </DialogContent>
      </Dialog>
    </div>
  )
}
