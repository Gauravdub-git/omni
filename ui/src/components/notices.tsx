import { useQuery } from '@tanstack/react-query'
import { cn } from 'cn'
import { Check, CircleDashed, Loader2, Minus, TriangleAlert, X } from 'lucide-react'
import { AnimatePresence, motion } from 'motion/react'
import type { ReactNode } from 'react'
import { toast } from 'sonner'

import { attempt } from '@/components/actions'
import { Diff } from '@/components/diff'
import { Button } from '@/components/ui/button'
import { api } from '@/lib/api'
import { putProject } from '@/lib/live'
import type { DiffLine, Operation, Project, Step } from '@/lib/types'

export function Notice({ tone, title, children }: { tone: 'fault' | 'warm' | 'plain'; title: string; children?: ReactNode }) {
  const ink = { fault: 'text-fault', warm: 'text-warm', plain: '' }[tone]
  return (
    <section>
      <h2 className={cn('break-words', ink)}>{title}</h2>
      {children && <div className="mt-1 max-w-[75ch] space-y-2 text-foreground">{children}</div>}
    </section>
  )
}

const icons: Record<Step['status'], ReactNode> = {
  waiting: <CircleDashed className="text-input" />,
  active: <Loader2 className="animate-spin" />,
  done: <Check className="text-foreground" />,
  warning: <TriangleAlert className="text-warm" />,
  failed: <X className="text-fault" />,
  cancelled: <Minus className="text-input" />,
}

/** What Omni is doing right now, or where the last attempt broke. */
export function Progress({ operation }: { operation: Operation }) {
  const heading = {
    start: { running: 'Starting', failed: "It didn't start" },
    restart: { running: 'Restarting', failed: "It didn't restart" },
    restart_service: { running: 'Restarting a service', failed: "The service didn't restart" },
    stop: { running: 'Stopping', failed: "It didn't stop cleanly" },
    setup: { running: 'Installing', failed: "It couldn't install everything" },
  }[operation.kind]
  const failed = operation.status === 'failed'
  return (
    <motion.section
      initial={{ opacity: 0, height: 0 }}
      animate={{ opacity: 1, height: 'auto' }}
      exit={{ opacity: 0, height: 0 }}
      transition={{ duration: 0.2 }}
      className="overflow-hidden"
      aria-live="polite"
    >
      <div>
        <h2 className={cn(failed && 'text-fault')}>{failed ? heading.failed : heading.running}</h2>
        {failed && operation.error && <p className="mt-0.5 max-w-[80ch] break-words">{operation.error}</p>}
        <ol className="mt-2.5 grid gap-1.5">
          <AnimatePresence initial={false}>
            {operation.steps.map((step) => (
              <motion.li
                key={step.key}
                initial={{ opacity: 0 }}
                animate={{ opacity: 1 }}
                className="flex items-start gap-2.5 [&_svg]:mt-[3px] [&_svg]:size-[18px] [&_svg]:shrink-0"
              >
                {icons[step.status]}
                <span className={cn(step.status === 'waiting' && 'text-soft')}>
                  {step.label}
                  {step.detail && !operation.error?.endsWith(step.detail) && <span className="block text-sm text-soft">{step.detail}</span>}
                </span>
              </motion.li>
            ))}
          </AnimatePresence>
        </ol>
      </div>
    </motion.section>
  )
}

/** Something outside Omni changed how this project launches. */
export function Review({ project }: { project: Project }) {
  const { data } = useQuery({
    queryKey: ['review', project.id, project.seq],
    queryFn: () =>
      api.get<{ needed: boolean; error: string | null; token: string; changes: { title: string; diff: DiffLine[] }[] }>(
        `/projects/${project.id}/review`,
      ),
    placeholderData: (previous) => previous,
  })
  if (!data?.needed) return null
  if (data.error)
    return (
      <Notice tone="fault" title={data.error}>
        <p>Fix the file in your editor and Omni will pick it up by itself.</p>
      </Notice>
    )
  return (
    <Notice tone="warm" title="The launch instructions changed outside Omni">
      <p>Check that this is what you want to run from now on.</p>
      {data.changes.map((change) => (
        <div key={change.title}>
          <p className="mb-1 font-medium">{change.title}</p>
          <Diff lines={change.diff} />
        </div>
      ))}
      <Button
        onClick={async () => {
          const saved = await attempt(api.post<Project>(`/projects/${project.id}/approve`, { token: data.token }), 'Changes approved')
          if (saved) putProject(saved)
        }}
      >
        Approve changes
      </Button>
    </Notice>
  )
}

function MovePort({ project, service }: { project: Project; service: string }) {
  return (
    <Button
      onClick={async () => {
        const moved = await attempt(
          api.post<{ port: number; project: Project }>(`/projects/${project.id}/services/${encodeURIComponent(service)}/move-port`, {}),
        )
        if (!moved) return
        putProject(moved.project)
        toast.success(`Moved ${service} to port ${moved.port}`)
        await attempt(api.post(`/projects/${project.id}/start`, {}))
      }}
    >
      Move to a free port and start
    </Button>
  )
}

export function ProjectNotices({ project }: { project: Project }) {
  const { attention, issues, operation } = project
  // A blocked start already explains itself through the issue list below.
  const showProgress = operation && (operation.status === 'running' || (operation.status === 'failed' && !issues.length && !project.review_needed))
  const changed = project.run && !project.run.ended_at && project.run.revision_id !== project.revision.id
  return (
    <div className="mb-7 grid gap-5 empty:hidden">
      <AnimatePresence>{showProgress && (project.state !== 'stopped' || operation?.kind === 'setup') && <Progress key={operation.id} operation={operation} />}</AnimatePresence>
      {project.review_needed && <Review project={project} />}
      {issues.map((issue, i) => (
        <Notice key={i} tone="fault" title={issue.service ? `${issue.service}: ${issue.message}` : issue.message}>
          {issue.fix && <p>{issue.fix}</p>}
          {issue.owner && <OwnerDetails owner={issue.owner} />}
          {issue.movable && issue.service && <MovePort project={project} service={issue.service} />}
        </Notice>
      ))}
      {!issues.length && attention && ['external', 'blocked'].includes(project.state) && (
        <Notice
          tone={attention.likely ? 'plain' : 'warm'}
          title={
            attention.likely
              ? `${attention.service} looks like it's already running outside Omni`
              : `Port ${attention.port} for ${attention.service} is taken by another program`
          }
        >
          <p>
            {attention.likely
              ? 'Close it where you started it if you want Omni to run it instead. Omni only stops what it started.'
              : "Close that program, or give the service another port. Omni won't close it for you."}
          </p>
          <OwnerDetails owner={attention} />
        </Notice>
      )}
      {changed && (
        <Notice tone="warm" title="Your edits apply the next time this starts">
          <p>It's still running with the settings it started with. Restart to use the new ones.</p>
        </Notice>
      )}
    </div>
  )
}

function OwnerDetails({ owner }: { owner: { name: string | null; pid: number | null; cwd: string | null; command: string | null } }) {
  return (
    <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-0.5 text-sm [&_dd]:break-all [&_dt]:text-soft">
      <dt>Program</dt>
      <dd>
        {owner.name ?? 'Unknown'}
        {owner.pid ? ` (process ${owner.pid})` : ''}
      </dd>
      {owner.cwd && (
        <>
          <dt>Folder</dt>
          <dd>{owner.cwd}</dd>
        </>
      )}
      {owner.command && (
        <>
          <dt>Command</dt>
          <dd>{owner.command}</dd>
        </>
      )}
    </dl>
  )
}
