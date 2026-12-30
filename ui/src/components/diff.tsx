import { cn } from 'cn'

import type { DiffLine } from '@/lib/types'

const CONTEXT = 3

type Row = DiffLine | { hidden: number }

/** Keep changed lines with a little context, and fold the rest so a change in a long file is seen at once. */
function fold(lines: DiffLine[]): Row[] {
  const keep = lines.map(() => false)
  lines.forEach((line, i) => {
    if (line.op === ' ') return
    for (let k = Math.max(0, i - CONTEXT); k <= Math.min(lines.length - 1, i + CONTEXT); k++) keep[k] = true
  })
  const rows: Row[] = []
  for (let i = 0; i < lines.length; ) {
    if (keep[i]) {
      rows.push(lines[i++])
      continue
    }
    let end = i
    while (end < lines.length && !keep[end]) end++
    // Folding a single line would save nothing.
    if (end - i === 1) rows.push(lines[i])
    else rows.push({ hidden: end - i })
    i = end
  }
  return rows
}

export function Diff({ lines, empty = 'No differences.' }: { lines: DiffLine[]; empty?: string }) {
  if (!lines.some((l) => l.op !== ' ')) return <p className="text-soft">{empty}</p>
  return (
    <pre className="max-h-96 overflow-auto rounded-md bg-well py-2 font-mono text-[13px] leading-5">
      {fold(lines).map((row, i) =>
        'hidden' in row ? (
          <div key={i} className="px-3 py-0.5 font-sans text-soft">
            {row.hidden} unchanged lines
          </div>
        ) : (
          <div
            key={i}
            className={cn(
              'px-3 whitespace-pre',
              row.op === '+' && 'bg-live/12 text-foreground',
              row.op === '-' && 'bg-fault/10 text-fault',
              row.op === ' ' && 'text-soft',
            )}
          >
            {row.op} {row.text}
          </div>
        ),
      )}
    </pre>
  )
}
