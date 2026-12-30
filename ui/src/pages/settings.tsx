import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { toast } from 'sonner'

import { attempt } from '@/components/actions'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Switch } from '@/components/ui/switch'
import { api } from '@/lib/api'
import { queryClient } from '@/lib/live'

interface SettingsData {
  port: number
  active_port: number
  editor_path: string | null
  disk_logs: boolean
  share_packages: boolean
  packages_dir: string
  uv: boolean
  /** Added in 1.2. */
  pictures?: boolean
}

export function SettingsPage() {
  const { data } = useQuery({ queryKey: ['settings'], queryFn: () => api.get<SettingsData>('/settings') })
  const diagnostics = useQuery({ queryKey: ['diagnostics'], queryFn: () => api.get<{ rows: [string, string][] }>('/diagnostics'), staleTime: 0 })
  if (!data) return null
  return (
    <div className="grid max-w-3xl gap-6">
      <h1>Settings</h1>
      <SettingsForm key={JSON.stringify(data)} data={data} />
      <section className="overflow-hidden rounded-lg border border-line bg-panel p-6">
        <h2 className="text-lg">About this installation</h2>
        <dl className="mt-3 grid gap-x-6 gap-y-1.5 sm:grid-cols-[10rem_1fr] [&_dd]:break-all [&_dt]:text-soft">
          {diagnostics.data?.rows.map(([label, value]) => (
            <div key={label} className="contents">
              <dt>{label}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
        <div className="mt-4 flex flex-wrap gap-2">
          <Button
            variant="outline"
            onClick={async () => {
              const saved = await attempt(api.post<{ path: string }>('/backup'))
              if (saved) toast.success('Database backed up', { description: saved.path })
            }}
          >
            Back up the database
          </Button>
          <Button
            variant="outline"
            onClick={() =>
              attempt(
                navigator.clipboard.writeText((diagnostics.data?.rows ?? []).map(([l, v]) => `${l}: ${v}`).join('\n')),
                'Details copied',
              )
            }
          >
            Copy these details
          </Button>
        </div>
      </section>
    </div>
  )
}

function SettingsForm({ data }: { data: SettingsData }) {
  const [port, setPort] = useState(String(data.port))
  const [editor, setEditor] = useState(data.editor_path ?? '')
  const [logs, setLogs] = useState(data.disk_logs)
  const [shared, setShared] = useState(data.share_packages)
  const [pictures, setPictures] = useState(data.pictures)
  const dirty = pictures !== data.pictures || port !== String(data.port) || editor !== (data.editor_path ?? '') || logs !== data.disk_logs || shared !== data.share_packages
  return (
    <form
      className="grid gap-7 overflow-hidden rounded-lg border border-line bg-panel p-6"
      onSubmit={async (event) => {
        event.preventDefault()
        const saved = await attempt(
          api.put<SettingsData>('/settings', { port: Number(port) || 0, editor_path: editor, disk_logs: logs, share_packages: shared, ...(pictures !== undefined && { pictures }) }),
          'Settings saved',
        )
        if (saved) queryClient.setQueryData(['settings'], saved)
      }}
    >
      <div className="grid gap-1.5">
        <Label htmlFor="port">Omni's port</Label>
        <Input id="port" inputMode="numeric" className="w-32" value={port} onChange={(e) => setPort(e.target.value)} />
        <p className="text-sm text-soft">
          {data.port !== data.active_port
            ? `Omni is on ${data.active_port} now and moves to ${data.port} the next time it starts.`
            : 'Takes effect the next time Omni starts.'}
        </p>
      </div>
      <div className="grid gap-1.5">
        <Label htmlFor="editor">VS Code location</Label>
        <Input
          id="editor"
          value={editor}
          onChange={(e) => setEditor(e.target.value)}
          placeholder="Found automatically"
        />
        <p className="text-sm text-soft">Only needed if Omni can't find Code.exe by itself.</p>
      </div>
      {pictures !== undefined && (
        <div className="flex items-start gap-3">
          <Switch id="pictures" checked={pictures} onCheckedChange={setPictures} className="mt-0.5" />
          <div>
            <Label htmlFor="pictures">Show a picture of each website</Label>
            <p className="mt-1 max-w-[65ch] text-sm text-soft">
              After a start, Omni opens the page unseen in Edge or Chrome and keeps a picture for the project's card. Pictures stay in Omni's folder, and
              turning this off deletes them.
            </p>
          </div>
        </div>
      )}
      <div className="flex items-start gap-3">
        <Switch id="logs" checked={logs} onCheckedChange={setLogs} className="mt-0.5" />
        <div>
          <Label htmlFor="logs">Save output to disk</Label>
          <p className="mt-1 text-sm text-soft">
            Keeps about 20 MB for each service, so you can see why something failed after it's gone. Applies from the next start.
          </p>
        </div>
      </div>
      <div className="flex items-start gap-3">
        <Switch id="shared" checked={shared} onCheckedChange={setShared} className="mt-0.5" />
        <div>
          <Label htmlFor="shared">Share downloaded packages between projects</Label>
          <p className="mt-1 max-w-[65ch] text-sm text-soft">
            Every package is downloaded once into <span className="code text-foreground">{data.packages_dir}</span>. Each project still gets its own .venv
            and node_modules, so versions never clash, but they're linked from that folder instead of downloaded again.
            {!data.uv && ' Install uv (docs.astral.sh/uv) for the fastest Python installs; without it pip still reuses the downloads.'}
          </p>
        </div>
      </div>
      <Button type="submit" className="justify-self-start" disabled={!dirty}>
        Save settings
      </Button>
    </form>
  )
}
