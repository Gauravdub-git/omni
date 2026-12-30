import { cn } from 'cn'
import { Cable, Clock, Layers, LayoutGrid, PanelLeftClose, PanelLeftOpen, Plus, Search, Settings2, type LucideIcon } from 'lucide-react'
import { useState } from 'react'

import { attempt } from '@/components/actions'
import { Confirm } from '@/components/confirm'
import { Mark } from '@/components/cover'
import { Ring } from '@/components/ring'
import { api } from '@/lib/api'
import { lightOf, needsSetup, situation, useNow } from '@/lib/format'
import type { Connection } from '@/lib/live'
import { Link, navigate } from '@/lib/router'
import type { Project, Snapshot } from '@/lib/types'

export const pages: [href: string, label: string, icon: LucideIcon][] = [
  ['/', 'Projects', LayoutGrid],
  ['/ports', 'Ports', Cable],
  ['/workspaces', 'Workspaces', Layers],
  ['/schedules', 'Schedules', Clock],
  ['/settings', 'Settings', Settings2],
]

function ProjectRow({ project, here, onPick }: { project: Project; here: boolean; onPick: () => void }) {
  const now = useNow(false)
  const { up, tone, state } = situation(project, now)
  const port = project.definition.url ? new URL(project.definition.url).port : ''
  const light = lightOf(project, tone)
  return (
    <li>
      <Link
        href={here ? '/' : `/projects/${project.id}`}
        onClick={onPick}
        aria-current={here ? 'page' : undefined}
        title={`${project.name}: ${state}`}
        className={cn(
          'group flex items-center gap-3 rounded-md px-2.5 py-1.5 outline-none focus-visible:ring-2 focus-visible:ring-ring',
          here ? 'bg-raised' : 'hover:bg-raised/60',
        )}
      >
        <Mark id={project.id} name={project.name} />
        <span className={cn('min-w-0 flex-1 truncate', !up && !here && 'text-soft group-hover:text-foreground')}>{project.name}</span>
        {tone ? (
          <span className={cn('shrink-0 text-xs', tone)}>{tone === 'text-fault' ? 'Failed' : needsSetup(project) ? 'Setup' : 'Check'}</span>
        ) : (
          light === 'live' && port && <span className="shrink-0 text-xs text-soft">{port}</span>
        )}
        {light !== 'off' && <span className="light" data-is={light} />}
      </Link>
    </li>
  )
}

function Quit() {
  const [running, setRunning] = useState<{ name: string }[] | null>(null)
  return (
    <>
      <button
        type="button"
        className="rounded-sm text-soft outline-none hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
        onClick={async () => {
          const reply = await attempt(api.get<{ projects: { name: string }[] }>('/engine/active'))
          if (reply) setRunning(reply.projects)
        }}
      >
        Quit Omni
      </button>
      <Confirm
        open={running !== null}
        onOpenChange={(open) => !open && setRunning(null)}
        title="Quit Omni?"
        body={
          running?.length ? (
            <>
              <p>These will be stopped first:</p>
              <ul className="mt-1.5 list-disc pl-5 text-foreground">
                {running.map((p) => (
                  <li key={p.name}>{p.name}</li>
                ))}
              </ul>
            </>
          ) : (
            'Nothing is running. Open Omni again from its shortcut.'
          )
        }
        action="Quit Omni"
        onConfirm={() => attempt(api.post('/engine/quit', { confirm: true }))}
      />
    </>
  )
}

export function Sidebar({
  path,
  snapshot,
  connection,
  narrow,
  onNarrow,
  onJump,
  onPick,
}: {
  path: string
  snapshot?: Snapshot
  connection: Connection
  narrow: boolean
  onNarrow: (narrow: boolean) => void
  onJump: () => void
  onPick: () => void
}) {
  const projects = snapshot?.projects ?? []
  const openId = path.match(/^\/projects\/([^/]+)$/)?.[1]
  const running = projects.filter((p) => ['running', 'degraded', 'starting'].includes(p.state)).length
  const item = 'flex items-center gap-3 rounded-md px-3 py-2 outline-none focus-visible:ring-2 focus-visible:ring-ring'
  const Toggle = narrow ? PanelLeftOpen : PanelLeftClose

  return (
    <nav aria-label="Omni" className={cn('flex h-full flex-col bg-rail', narrow ? 'w-[4.25rem]' : 'w-[16.5rem]')}>
      <div className={cn('flex items-center pt-5 pb-4', narrow ? 'justify-center' : 'justify-between pr-3 pl-5')}>
        {!narrow && (
          <Link href="/" onClick={onPick} className="wide flex items-center gap-2.5 rounded-sm text-2xl font-extrabold outline-none focus-visible:ring-2 focus-visible:ring-ring">
            <Ring projects={projects} className="size-8" />
            Omni
          </Link>
        )}
        <button
          type="button"
          onClick={() => onNarrow(!narrow)}
          className="hidden size-9 items-center justify-center rounded-sm text-soft outline-none hover:bg-raised hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring lg:inline-flex"
          aria-label={narrow ? 'Widen the sidebar' : 'Narrow the sidebar'}
          title={narrow ? 'Widen the sidebar' : 'Narrow the sidebar'}
        >
          <Toggle className="size-[18px]" />
        </button>
      </div>

      <div className={cn('grid gap-1', narrow ? 'px-2.5' : 'px-3')}>
        <button type="button" onClick={onJump} className={cn(item, 'border border-line bg-well text-soft hover:border-edge hover:text-foreground', narrow && 'justify-center')} title="Jump to a project or page (Ctrl+K)">
          <Search className="size-[18px] shrink-0" />
          {!narrow && (
            <>
              <span className="flex-1 text-left">Jump to</span>
              <kbd className="rounded-[5px] bg-raised px-1.5 py-0.5 font-sans text-xs">Ctrl K</kbd>
            </>
          )}
        </button>
        <button
          type="button"
          onClick={() => (onPick(), navigate('/add'))}
          aria-current={path === '/add' ? 'page' : undefined}
          className={cn(item, 'font-semibold', path === '/add' ? 'bg-raised' : 'hover:bg-raised', narrow && 'justify-center')}
          title="Add a project"
        >
          <Plus className="size-[18px] shrink-0 text-sky" />
          {!narrow && 'Add project'}
        </button>
      </div>

      <ul className={cn('mt-5 grid gap-0.5', narrow ? 'px-2.5' : 'px-3')}>
        {pages.map(([href, label, Icon]) => {
          const here = href === '/' ? path === '/' || !!openId : path === href
          return (
            <li key={href}>
              <Link
                href={href}
                onClick={onPick}
                aria-current={here ? 'page' : undefined}
                title={narrow ? label : undefined}
                className={cn(item, here ? 'bg-raised font-semibold [&_svg]:text-sky' : 'text-soft hover:bg-raised/60 hover:text-foreground', narrow && 'justify-center')}
              >
                <Icon className="size-[18px] shrink-0" />
                {!narrow && <span className="flex-1">{label}</span>}
                {!narrow && href === '/' && projects.length > 0 && (
                  <span className="text-sm text-soft">{running ? `${running} on` : projects.length}</span>
                )}
              </Link>
            </li>
          )
        })}
      </ul>

      {!narrow && (
        <div className="mt-7 flex min-h-0 flex-1 flex-col">
          <h2 className="px-6 pb-2 text-sm font-normal text-soft">Your projects</h2>
          <ul className="min-h-0 flex-1 overflow-y-auto px-3 pb-4">
            {projects.map((project) => (
              <ProjectRow key={project.id} project={project} here={project.id === openId} onPick={onPick} />
            ))}
            {!projects.length && <li className="px-3 text-sm text-soft">None yet.</li>}
          </ul>
        </div>
      )}
      {narrow && <div className="flex-1" />}

      <div className={cn('flex items-center gap-3 border-t border-line py-4 text-sm', narrow ? 'flex-col px-2' : 'px-6')}>
        <span role="status" className={cn('flex items-center gap-2', connection === 'live' ? 'text-soft' : 'text-warm')} title="Connection to the Omni engine">
          <span className={cn('size-2 rounded-full', connection === 'live' ? 'bg-live' : 'animate-pulse bg-warm')} />
          {!narrow && (connection === 'live' ? 'Connected' : 'Reconnecting')}
        </span>
        {!narrow && (
          <span className="ml-auto">
            <Quit />
          </span>
        )}
      </div>
    </nav>
  )
}
