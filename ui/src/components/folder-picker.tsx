import { useQuery } from '@tanstack/react-query'
import { ArrowUp, Folder, HardDrive, Home } from 'lucide-react'
import { useState } from 'react'

import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { api } from '@/lib/api'

interface Listing {
  path: string | null
  parent: string | null
  home: string
  folders: { name: string; path: string }[]
}

export function FolderPicker({
  open,
  onOpenChange,
  start,
  onPick,
}: {
  open: boolean
  onOpenChange: (open: boolean) => void
  start?: string
  onPick: (path: string) => void
}) {
  const [path, setPath] = useState<string | null>(start || localStorage.getItem('omni-last-folder'))
  const { data, error } = useQuery({
    queryKey: ['folders', path],
    queryFn: () => api.get<Listing>('/folders' + (path ? `?path=${encodeURIComponent(path)}` : '')),
    enabled: open,
    retry: false,
  })
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="grid-rows-[auto_auto_1fr_auto] bg-panel sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>Choose a folder</DialogTitle>
          <DialogDescription className="break-all">{data?.path ?? path ?? 'This computer'}</DialogDescription>
        </DialogHeader>
        <div className="flex gap-2">
          <Button size="sm" variant="outline" disabled={!path} onClick={() => setPath(data?.parent ?? null)}>
            <ArrowUp /> Up
          </Button>
          <Button size="sm" variant="outline" onClick={() => setPath(null)}>
            <HardDrive /> Drives
          </Button>
          <Button size="sm" variant="outline" onClick={() => data && setPath(data.home)}>
            <Home /> Home
          </Button>
        </div>
        <ul className="h-72 overflow-y-auto rounded-md bg-room p-1">
          {error && <li className="p-3 text-fault">{error.message}</li>}
          {data?.folders.map((folder) => (
            <li key={folder.path}>
              <button
                type="button"
                onClick={() => setPath(folder.path)}
                className="flex w-full items-center gap-2.5 rounded-sm px-2.5 py-1.5 text-left outline-none hover:bg-raised focus-visible:bg-raised"
              >
                <Folder className="size-4 shrink-0 text-soft" />
                <span className="truncate">{folder.name}</span>
              </button>
            </li>
          ))}
          {data && !data.folders.length && <li className="p-3 text-soft">There are no folders in here.</li>}
        </ul>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            disabled={!data?.path}
            onClick={() => {
              localStorage.setItem('omni-last-folder', data!.parent ?? data!.path!)
              onPick(data!.path!)
              onOpenChange(false)
            }}
          >
            Use this folder
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
