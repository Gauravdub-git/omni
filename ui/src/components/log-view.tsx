import '@xterm/xterm/css/xterm.css'

import { FitAddon } from '@xterm/addon-fit'
import { SearchAddon } from '@xterm/addon-search'
import { Terminal } from '@xterm/xterm'
import { Clock, Download, Eraser, Search } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'

import { attempt } from '@/components/actions'
import { Confirm } from '@/components/confirm'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { api } from '@/lib/api'
import { watchLogs } from '@/lib/live'
import type { LogLine } from '@/lib/types'

const KEEP = 5000
const DIM = '\x1b[38;2;164;173;200m'
const NOTE = '\x1b[38;2;164;173;200m'
const RESET = '\x1b[0m'

function render(line: LogLine, stamps: boolean): string {
  const time = stamps ? `${DIM}${new Date(line.t * 1000).toLocaleTimeString(undefined, { hour12: false })}${RESET} ` : ''
  // What a program prints while it's being stopped, such as a KeyboardInterrupt, is shown quietly.
  const text =
    line.s === 'omni' ? `${NOTE}Omni: ${line.x}` : line.s === 'stop' ? `${DIM}${line.x.replace(/\x1b\[[0-9;]*m/g, '')}` : line.x
  return `${time}${text}${RESET}\r\n`
}

/** One service's output, in colour. Pass a run to read saved output instead of live. */
export function LogView({ projectId, service, run, title }: { projectId: string; service: string; run?: number; title?: string }) {
  const host = useRef<HTMLDivElement>(null)
  const term = useRef<Terminal>(null)
  const finder = useRef<SearchAddon>(null)
  const lines = useRef<LogLine[]>([])
  const stamps = useRef(localStorage.getItem('omni-stamps') === '1')
  const [showStamps, setShowStamps] = useState(stamps.current)
  const [empty, setEmpty] = useState(true)
  const [query, setQuery] = useState('')
  const wanted = useRef('')
  const [clearing, setClearing] = useState(false)

  const repaint = useCallback(() => {
    term.current?.reset()
    term.current?.write(lines.current.map((l) => render(l, stamps.current)).join(''), () => {
      if (wanted.current) finder.current?.findNext(wanted.current) // redrawing drops the highlight
    })
    setEmpty(!lines.current.length)
  }, [])

  useEffect(() => {
    const terminal = new Terminal({
      disableStdin: true,
      scrollback: KEEP,
      fontFamily: 'Consolas, "Cascadia Mono", monospace',
      fontSize: 13,
      lineHeight: 1.45,
      cursorStyle: 'bar',
      cursorInactiveStyle: 'none',
      allowProposedApi: true,
      theme: {
        background: '#11151f',
        foreground: '#eef1fa',
        cursor: '#11151f',
        selectionBackground: '#3d4a70',
        black: '#4a5575',
        red: '#ff8a7a',
        green: '#9fd8a8',
        yellow: '#e8b650',
        blue: '#9dbdf0',
        magenta: '#d5aee0',
        cyan: '#8fd0d4',
        white: '#eef1fa',
        brightBlack: '#a4adc8',
        brightRed: '#ffa797',
        brightGreen: '#b9e6c0',
        brightYellow: '#f3cd80',
        brightBlue: '#bdd3f6',
        brightMagenta: '#e4c8ec',
        brightCyan: '#b2e2e5',
        brightWhite: '#ffffff',
      },
    })
    const fit = new FitAddon()
    const search = new SearchAddon()
    terminal.loadAddon(fit)
    terminal.loadAddon(search)
    terminal.open(host.current!)
    terminal.attachCustomKeyEventHandler((event) => {
      if (event.type === 'keydown' && event.ctrlKey && event.key.toLowerCase() === 'c' && terminal.hasSelection()) {
        void navigator.clipboard.writeText(terminal.getSelection())
        return false
      }
      return event.key !== 'Tab' // let the keyboard leave the panel
    })
    term.current = terminal
    finder.current = search
    const observer = new ResizeObserver(() => {
      if (host.current?.offsetWidth) fit.fit()
    })
    observer.observe(host.current!)
    return () => {
      observer.disconnect()
      terminal.dispose()
      term.current = null
    }
  }, [])

  useEffect(() => {
    let current = 0 // run whose lines are shown
    let disposed = false
    let request = 0
    const path = `/projects/${projectId}/logs/${encodeURIComponent(service)}`

    const load = async () => {
      const mine = ++request
      const reply = await api
        .get<{ run_id: number | null; lines: LogLine[] }>(run ? `${path}?run=${run}` : path)
        .catch(() => null)
      if (disposed || mine !== request || !reply) return
      current = reply.run_id ?? 0
      lines.current = reply.lines
      repaint()
    }
    void load()
    if (run) {
      return () => {
        disposed = true
      }
    }

    const stop = watchLogs(projectId, (event) => {
      if (event === 'reload') return void load()
      if (event.project_id !== projectId || event.service !== service || event.run_id < current) return
      if (event.run_id > current) return void load() // a new run began
      const last = lines.current.at(-1)?.n ?? 0
      const fresh = event.lines.filter((l) => l.n > last)
      if (!fresh.length) return
      lines.current = [...lines.current, ...fresh].slice(-KEEP)
      setEmpty(false)
      const skipped = event.dropped ? `${DIM}${event.dropped} lines skipped here; the saved log has more.${RESET}\r\n` : ''
      term.current?.write(skipped + fresh.map((l) => render(l, stamps.current)).join(''))
    })
    return () => {
      disposed = true
      stop()
    }
  }, [projectId, service, run, repaint])

  const find = (back?: boolean) => {
    if (back) finder.current?.findPrevious(query)
    else finder.current?.findNext(query)
  }

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 pb-3">
        <form
          className="relative min-w-36 flex-1"
          onSubmit={(e) => {
            e.preventDefault()
            find()
          }}
        >
          <Search className="pointer-events-none absolute top-2 left-2.5 size-4 text-soft" />
          <Input
            value={query}
            onChange={(e) => {
              setQuery(e.target.value)
              wanted.current = e.target.value
              if (e.target.value) finder.current?.findNext(e.target.value, { incremental: true })
              else term.current?.clearSelection()
            }}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && e.shiftKey) {
                e.preventDefault()
                find(true)
              }
            }}
            placeholder="Find in output"
            aria-label="Find in output"
            className="h-8 pl-8"
          />
        </form>
        <div className="-mr-2.5 ml-auto flex items-center">
          <Button
            size="sm"
            variant="ghost"
            aria-pressed={showStamps}
            className="aria-pressed:bg-raised"
            onClick={() => {
              stamps.current = !stamps.current
              localStorage.setItem('omni-stamps', stamps.current ? '1' : '0')
              setShowStamps(stamps.current)
              repaint()
            }}
          >
            <Clock /> Times
          </Button>
          {!title && (
          <Button
            size="sm"
            variant="ghost"
            onClick={async () => {
              const text = await attempt(api.text(`/projects/${projectId}/logs/${encodeURIComponent(service)}/download`))
              if (text === undefined) return
              const link = document.createElement('a')
              link.href = URL.createObjectURL(new Blob([text], { type: 'text/plain' }))
              link.download = `${service}.log`
              link.click()
              setTimeout(() => URL.revokeObjectURL(link.href), 10_000)
            }}
          >
            <Download /> Save
          </Button>
          )}
          {!run && !title && (
            <Button size="sm" variant="ghost" onClick={() => setClearing(true)}>
              <Eraser /> Clear
            </Button>
          )}
        </div>
      </div>
      <div className="relative min-h-0 flex-1 overflow-hidden rounded-md bg-well">
        <div ref={host} role="log" aria-label={`Output of ${title ?? service}`} className="absolute inset-x-4 inset-y-3" />
        {empty && (
          <p className="pointer-events-none absolute inset-x-4 inset-y-3 text-soft">
            {run ? 'No output was saved for this run.' : title ? `Output of ${title} appears here.` : 'Output appears here once it starts.'}
          </p>
        )}
      </div>
      <Confirm
        open={clearing}
        onOpenChange={setClearing}
        title="Clear this project's logs?"
        body="Saved output for every service in this project is deleted, including earlier runs."
        action="Clear logs"
        destructive
        onConfirm={() => attempt(api.remove(`/projects/${projectId}/logs`), 'Logs cleared')}
      />
    </div>
  )
}
