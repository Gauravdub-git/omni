import { Download, Play, RotateCw, Square } from 'lucide-react'
import { useState } from 'react'
import { toast } from 'sonner'

import { BrowserIcon, CodeIcon } from '@/components/icons'
import { Button } from '@/components/ui/button'
import { api } from '@/lib/api'
import { installable, needsOf, needsSetup } from '@/lib/format'
import { navigate } from '@/lib/router'
import type { Project } from '@/lib/types'

/** Run a request and surface a failure once, where the person is looking. */
export async function attempt<T>(work: Promise<T>, success?: string): Promise<T | undefined> {
  try {
    const value = await work
    if (success) toast.success(success)
    return value
  } catch (error) {
    toast.error((error as Error).message)
    return undefined
  }
}

/** The one button a project needs right now. In the sidebar, also what else could help. */
export function MainActions({ project, all }: { project: Project; all?: boolean }) {
  const [sending, setSending] = useState(false)
  const send = async (action: string) => {
    setSending(true)
    await attempt(api.post(`/projects/${project.id}/${action}`))
    setSending(false)
  }
  const operating = project.operation?.status === 'running'

  if (project.state === 'starting' || project.state === 'installing')
    return (
      <Button variant="outline" disabled={sending} onClick={() => send('stop')}>
        Cancel
      </Button>
    )
  if (project.state === 'stopping')
    return (
      <Button variant="outline" disabled>
        Stopping
      </Button>
    )
  if (['running', 'degraded'].includes(project.state) || project.stuck)
    return (
      <>
        <Button variant="outline" disabled={sending || operating} onClick={() => send('stop')}>
          <Square className="size-3.5" /> Stop
        </Button>
        {all && !project.stuck && (
          <Button variant="outline" disabled={sending || operating} onClick={() => send('restart')}>
            <RotateCw /> Restart
          </Button>
        )}
      </>
    )
  if (project.review_needed) return all ? null : <Button onClick={() => navigate(`/projects/${project.id}`)}>Review</Button>
  const first = installable(needsOf(project)) && needsSetup(project)
  return (
    <>
      {first && (
        <Button disabled={sending} onClick={() => (navigate(`/projects/${project.id}`), send('setup'))}>
          <Download /> {all ? "Install what's missing" : 'Install'}
        </Button>
      )}
      {(!first || all) && (
        <Button variant={first || project.state === 'external' ? 'outline' : 'default'} disabled={sending} onClick={() => send('start')}>
          <Play className="fill-current" /> {first ? 'Start anyway' : 'Start'}
        </Button>
      )}
    </>
  )
}

const open =
  'inline-flex h-9.5 items-center gap-2 rounded-md px-2 whitespace-nowrap text-soft outline-none hover:bg-raised hover:text-foreground focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:bg-transparent disabled:text-edge'

/** The two places a project opens in: its website and its code. */
export function OpenIn({ project }: { project: Project }) {
  const { url } = project.definition
  const on = ['running', 'degraded', 'external'].includes(project.state)
  const browser = (
    <>
      <BrowserIcon /> Browser
    </>
  )
  return (
    <div className="-mr-2 flex">
      {url && on && (
        <a className={open} href={url} target="_blank" rel="noreferrer" title={`Open ${url}`} aria-label={`Open ${project.name} in the browser`}>
          {browser}
        </a>
      )}
      {url && !on && (
        <button type="button" className={open} disabled title="Start the project first">
          {browser}
        </button>
      )}
      <button
        type="button"
        className={open}
        title="Open in VS Code"
        aria-label={`Open ${project.name} in VS Code`}
        onClick={() => attempt(api.post(`/projects/${project.id}/open-editor`))}
      >
        <CodeIcon /> VS Code
      </button>
    </div>
  )
}
