import { cn } from 'cn'
import { useMemo, type CSSProperties, type ReactNode } from 'react'

import { dice, useHue, usePicture } from '@/lib/look'
import type { Project } from '@/lib/types'

/** Four tones of the project's own colour, plus one from the next hue along. */
const tones = (hue: string) =>
  ({
    '--t0': `color-mix(in oklab, ${hue} 20%, #0f131d)`,
    '--t1': `color-mix(in oklab, ${hue} 42%, #0f131d)`,
    '--t2': hue,
    '--t3': `color-mix(in oklab, ${hue} 58%, white)`,
    '--t4': `oklch(from ${hue} calc(l - 0.08) c calc(h + 48))`,
  }) as CSSProperties

const S = 50 // one tile
type Shape = (fill: string) => ReactNode
const shapes: Record<string, Shape> = {
  quarter: (fill) => <path d={`M0 0H${S}A${S} ${S} 0 0 1 0 ${S}Z`} fill={fill} />,
  leaf: (fill) => <path d={`M0 0H${S / 2}A${S / 2} ${S / 2} 0 0 1 ${S} ${S / 2}V${S}H${S / 2}A${S / 2} ${S / 2} 0 0 1 0 ${S / 2}Z`} fill={fill} />,
  half: (fill) => <path d={`M0 0V${S}A${S / 2} ${S / 2} 0 0 0 0 0Z`} fill={fill} />,
  disc: (fill) => <circle cx={S / 2} cy={S / 2} r={S / 2} fill={fill} />,
  ring: (fill) => <circle cx={S / 2} cy={S / 2} r={S / 2 - 6} fill="none" stroke={fill} strokeWidth={12} />,
  corner: (fill) => <path d={`M0 0H${S}L0 ${S}Z`} fill={fill} />,
  bars: (fill) => <path d={`M0 0H${S}V10H0ZM0 20H${S}V30H0ZM0 40H${S}V50H0Z`} fill={fill} />,
  block: (fill) => <rect width={S} height={S} fill={fill} />,
}
const families = [
  ['quarter', 'quarter', 'disc'],
  ['leaf', 'leaf', 'block'],
  ['half', 'bars', 'disc'],
  ['corner', 'corner', 'quarter'],
  ['ring', 'quarter', 'bars'],
  ['half', 'half', 'ring'],
]

/** Artwork for a project that has no picture yet: tiles laid out from its name, so it's always the same. */
function Art({ name }: { name: string }) {
  const tiles = useMemo(() => {
    const roll = dice(name)
    const family = families[Math.floor(roll() * families.length)]
    const out: ReactNode[] = []
    for (let y = 0; y < 5; y++)
      for (let x = 0; x < 8; x++) {
        // Fuller towards the top right, calm where the eye starts reading.
        const fullness = (x + (4 - y) * 0.8) / 10.2
        const [present, pick, turn, tone, ground] = [roll(), roll(), roll(), roll(), roll()]
        const fill = tone < 0.42 - fullness * 0.25 ? 'var(--t1)' : tone < 0.78 ? 'var(--t2)' : tone < 0.9 ? 'var(--t4)' : 'var(--t3)'
        out.push(
          <g key={`${x} ${y}`} transform={`translate(${x * S} ${y * S})`}>
            {ground < fullness * 0.5 && <rect width={S} height={S} fill="var(--t1)" />}
            {present < 0.25 + fullness * 0.75 && (
              <g transform={`rotate(${Math.floor(turn * 4) * 90} ${S / 2} ${S / 2})`}>{shapes[family[Math.floor(pick * 3)]](fill)}</g>
            )}
          </g>,
        )
      }
    return out
  }, [name])
  return (
    <svg viewBox="0 0 400 250" preserveAspectRatio="xMaxYMin slice" className="absolute inset-0 size-full" aria-hidden shapeRendering="geometricPrecision">
      {tiles}
    </svg>
  )
}

/** The front of a project: its website as it looked last time, or its own artwork until there is one. */
export function Cover({ project, lit, className, children }: { project: Project; lit: boolean; className?: string; children?: ReactNode }) {
  const hue = useHue(project.id)
  const picture = usePicture(project)
  return (
    <div className={cn('relative overflow-hidden', className)}>
      <div className="cover absolute inset-0" data-lit={lit} style={{ ...tones(hue), background: 'var(--t0)' }}>
        {picture ? (
          <img src={picture} alt={`The website of ${project.name}`} className="absolute inset-0 size-full object-cover object-top" />
        ) : (
          <Art name={project.name} />
        )}
      </div>
      {children}
    </div>
  )
}

/** The project's colour and initial, for lists. */
export function Mark({ id, name, className }: { id: string; name: string; className?: string }) {
  const hue = useHue(id)
  return (
    <span
      aria-hidden
      className={cn('wide grid size-7 shrink-0 place-items-center rounded-sm text-sm font-bold', className)}
      style={{ background: `color-mix(in oklab, ${hue} 30%, #0f131d)`, color: `color-mix(in oklab, ${hue} 55%, white)` }}
    >
      {name.trim()[0]?.toUpperCase()}
    </span>
  )
}
