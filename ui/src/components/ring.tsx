import { hueOf } from '@/lib/look'
import type { Project } from '@/lib/types'

/** Omni's O: one piece for each project, lit while that project runs. */
export function Ring({ projects, className }: { projects: Project[]; className?: string }) {
  const pieces = projects.length ? projects.slice(0, 16) : [null]
  const round = 2 * Math.PI * 11
  const each = round / pieces.length
  const gap = pieces.length > 1 ? 2.2 : 0
  return (
    <svg viewBox="0 0 32 32" className={className} aria-hidden>
      {pieces.map((project, i) => (
        <circle
          key={project?.id ?? 'none'}
          cx="16"
          cy="16"
          r="11"
          fill="none"
          strokeWidth="6.5"
          stroke={project ? hueOf(project.id) : 'var(--sky)'}
          opacity={project && !['running', 'degraded', 'starting'].includes(project.state) ? 0.38 : 1}
          strokeDasharray={`${each - gap} ${round - each + gap}`}
          transform={`rotate(${(i / pieces.length) * 360 - 90} 16 16)`}
          style={{ transition: 'opacity 0.5s ease' }}
        />
      ))}
    </svg>
  )
}
