import { cn } from 'cn'
import { Plus } from 'lucide-react'
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'

import { attempt } from '@/components/actions'
import { Mark } from '@/components/cover'
import { pages } from '@/components/sidebar'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { api } from '@/lib/api'
import { navigate } from '@/lib/router'
import type { Snapshot } from '@/lib/types'

interface Entry {
  key: string
  label: string
  hint: string
  icon: ReactNode
  run: () => void
}

/** Ctrl+K: type part of a name, press Enter. Projects first, then their start and stop, then pages. */
export function CommandPalette({ open, onOpenChange, snapshot }: { open: boolean; onOpenChange: (open: boolean) => void; snapshot?: Snapshot }) {
  const [query, setQuery] = useState('')
  const [index, setIndex] = useState(0)
  const list = useRef<HTMLUListElement>(null)

  const entries = useMemo<Entry[]>(() => {
    const out: Entry[] = []
    for (const p of snapshot?.projects ?? []) {
      const icon = <Mark id={p.id} name={p.name} />
      const on = ['running', 'degraded', 'starting'].includes(p.state)
      out.push({ key: `open ${p.id}`, label: p.name, hint: 'Open', icon, run: () => navigate(`/projects/${p.id}`) })
      out.push({
        key: `act ${p.id}`,
        label: `${on ? 'Stop' : 'Start'} ${p.name}`,
        hint: on ? 'Stop' : 'Start',
        icon,
        run: () => void attempt(api.post(`/projects/${p.id}/${on ? 'stop' : 'start'}`)),
      })
      if (on && p.definition.url) out.push({ key: `web ${p.id}`, label: `Open ${p.name} in the browser`, hint: 'Browser', icon, run: () => window.open(p.definition.url!, '_blank') })
    }
    out.push({ key: 'add', label: 'Add a project', hint: 'Page', icon: <Plus className="mx-[5px] size-[18px] text-sky" />, run: () => navigate('/add') })
    for (const [href, label, Icon] of pages) out.push({ key: href, label, hint: 'Page', icon: <Icon className="mx-[5px] size-[18px] text-soft" />, run: () => navigate(href) })
    return out
  }, [snapshot])

  const words = query.toLowerCase().split(/\s+/).filter(Boolean)
  const shown = words.length ? entries.filter((e) => words.every((w) => e.label.toLowerCase().includes(w))) : entries.filter((e) => !e.key.startsWith('act ') && !e.key.startsWith('web '))
  const at = Math.min(index, Math.max(0, shown.length - 1))

  useEffect(() => {
    list.current?.querySelector('[aria-selected=true]')?.scrollIntoView({ block: 'nearest' })
  }, [at])

  const choose = (entry?: Entry) => {
    if (!entry) return
    onOpenChange(false)
    entry.run()
  }

  return (
    <Dialog
      open={open}
      onOpenChange={(next) => {
        onOpenChange(next)
        if (!next) {
          setQuery('')
          setIndex(0)
        }
      }}
    >
      <DialogContent showCloseButton={false} className="top-[18%] translate-y-0 gap-0 overflow-hidden rounded-lg border-line bg-panel p-0 sm:max-w-xl">
        <DialogTitle className="sr-only">Jump to</DialogTitle>
        <DialogDescription className="sr-only">Type part of a project or page name, then press Enter.</DialogDescription>
        <input
          autoFocus
          value={query}
          onChange={(e) => {
            setQuery(e.target.value)
            setIndex(0)
          }}
          onKeyDown={(e) => {
            const moves: Record<string, () => void> = {
              ArrowDown: () => setIndex(Math.min(at + 1, shown.length - 1)),
              ArrowUp: () => setIndex(Math.max(at - 1, 0)),
              Enter: () => choose(shown[at]),
            }
            if (!moves[e.key]) return
            e.preventDefault()
            moves[e.key]()
          }}
          placeholder="Project, start, stop or page"
          aria-label="Search"
          role="combobox"
          aria-expanded
          aria-controls="jump-list"
          aria-activedescendant={shown[at] ? `jump-${at}` : undefined}
          className="h-14 w-full border-b border-line bg-transparent px-5 text-lg outline-none placeholder:text-soft"
        />
        <ul id="jump-list" ref={list} role="listbox" className="max-h-[min(24rem,60dvh)] overflow-y-auto py-2">
          {shown.map((entry, i) => (
            <li
              key={entry.key}
              id={`jump-${i}`}
              role="option"
              aria-selected={i === at}
              onMouseMove={() => setIndex(i)}
              onClick={() => choose(entry)}
              className={cn('mx-2 flex cursor-pointer items-center gap-4 rounded-md px-3 py-2', i === at && 'bg-raised')}
            >
              {entry.icon}
              <span className="flex-1 truncate">{entry.label}</span>
              <span className="text-sm text-soft">{entry.hint}</span>
            </li>
          ))}
          {!shown.length && <li className="px-5 py-3 text-soft">Nothing matches “{query}”.</li>}
        </ul>
      </DialogContent>
    </Dialog>
  )
}
