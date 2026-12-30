import { QueryClientProvider } from '@tanstack/react-query'
import { Menu, Search } from 'lucide-react'
import { useEffect, useState, type ReactNode } from 'react'
import { Toaster } from 'sonner'

import { CommandPalette } from '@/components/command'
import { Panel } from '@/components/panel'
import { Ring } from '@/components/ring'
import { pages, Sidebar } from '@/components/sidebar'
import { Button } from '@/components/ui/button'
import { queryClient, useConnection, useSnapshot } from '@/lib/live'
import { Link, usePath } from '@/lib/router'
import { AddProject } from '@/pages/add'
import { Schedules, Workspaces } from '@/pages/groups'
import { Home } from '@/pages/home'
import { PortsPage } from '@/pages/ports'
import { ProjectPanel } from '@/pages/project'
import { SettingsPage } from '@/pages/settings'

function FullPage({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className="grid min-h-dvh content-center px-6">
      <div className="mx-auto w-full max-w-lg">
        <h1>{title}</h1>
        <div className="mt-3 text-lg leading-7 text-soft">{children}</div>
      </div>
    </main>
  )
}

export function SignedOut({ reason }: { reason: string }) {
  return (
    <FullPage title="Open Omni from its shortcut">
      <p>{reason === 'none' ? 'The shortcut signs this browser in for you, so there is no password to type.' : reason}</p>
    </FullPage>
  )
}

function Shell() {
  const path = usePath()
  const connection = useConnection()
  const { data: snapshot, error } = useSnapshot()
  const [narrow, setNarrow] = useState(localStorage.getItem('omni-narrow') === '1')
  const [drawer, setDrawer] = useState(false)
  const [jumping, setJumping] = useState(false)
  const id = path.match(/^\/projects\/([^/]+)$/)?.[1]
  const project = snapshot?.projects.find((p) => p.id === id)

  useEffect(() => {
    const page = project?.name ?? pages.find(([href]) => href === path)?.[1] ?? (path === '/add' ? 'Add a project' : 'Omni')
    document.title = `${page}${page === 'Omni' ? '' : ' - Omni'}`
  }, [path, project?.name])

  useEffect(() => {
    const key = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === 'k') {
        event.preventDefault()
        setJumping((open) => !open)
      }
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [])

  if (connection === 'closed')
    return (
      <FullPage title="Omni is closed">
        <p>Everything it was running has been stopped. Open it again from its shortcut. You can close this tab.</p>
      </FullPage>
    )

  const home = path === '/' || !!project
  let page: ReactNode = null
  let panel: ReactNode = null
  if (snapshot) {
    if (project)
      panel = (
        <Panel key="project" label={project.name}>
          <ProjectPanel key={project.id} project={project} />
        </Panel>
      )
    if (home) page = <Home snapshot={snapshot} openId={project?.id} />
    else if (path === '/add') page = <AddProject snapshot={snapshot} />
    else if (path === '/ports') page = <PortsPage />
    else if (path === '/workspaces') page = <Workspaces snapshot={snapshot} />
    else if (path === '/schedules') page = <Schedules snapshot={snapshot} />
    else if (path === '/settings') page = <SettingsPage />
    else
      page = (
        <div className="py-12">
          <h1>{id ? "That project isn't in Omni" : "There's nothing here"}</h1>
          <Link href="/" className="word mt-3 inline-block">
            See your projects
          </Link>
        </div>
      )
  } else if (error) page = <p className="py-12 text-fault">{error.message}</p>

  const sidebar = (
    <Sidebar
      path={path}
      snapshot={snapshot}
      connection={connection}
      narrow={narrow}
      onNarrow={(next) => (localStorage.setItem('omni-narrow', next ? '1' : '0'), setNarrow(next))}
      onJump={() => (setDrawer(false), setJumping(true))}
      onPick={() => setDrawer(false)}
    />
  )

  return (
    <div className="flex h-dvh">
      <div className="hidden shrink-0 border-r border-line lg:block">{sidebar}</div>
      {drawer && (
        <div className="fixed inset-0 z-40 lg:hidden">
          <button type="button" aria-label="Close the menu" className="absolute inset-0 bg-black/60" onClick={() => setDrawer(false)} />
          <div className="relative h-full w-fit shadow-2xl">{sidebar}</div>
        </div>
      )}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex shrink-0 items-center gap-3 border-b border-line px-4 py-3 lg:hidden">
          <Button size="icon" variant="ghost" aria-label="Open the menu" onClick={() => setDrawer(true)}>
            <Menu />
          </Button>
          <Ring projects={snapshot?.projects ?? []} className="size-7" />
          <span className="wide text-xl font-extrabold">Omni</span>
          <Button size="icon" variant="ghost" className="ml-auto" aria-label="Jump to" onClick={() => setJumping(true)}>
            <Search />
          </Button>
        </header>
        {snapshot?.notice && <p className="shrink-0 bg-raised px-5 py-3 text-warm sm:px-10">{snapshot.notice}</p>}
        <div className="relative flex min-h-0 flex-1 overflow-hidden">
          <main className="lg:[&:has(+aside[data-wide=true])]:hidden min-w-0 flex-1 overflow-y-auto px-5 pt-8 pb-16 sm:px-8 2xl:px-12">{page}</main>
          {panel}
        </div>
      </div>
      <CommandPalette open={jumping} onOpenChange={setJumping} snapshot={snapshot} />
    </div>
  )
}

export default function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <Shell />
      <Toaster
        theme="dark"
        position="bottom-right"
        toastOptions={{
          style: { background: 'var(--raised)', color: 'var(--ink)', border: '1px solid var(--line)', borderRadius: '10px', fontFamily: 'inherit', fontSize: '15px' },
        }}
      />
    </QueryClientProvider>
  )
}
