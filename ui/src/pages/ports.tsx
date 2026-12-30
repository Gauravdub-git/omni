import { useQuery } from '@tanstack/react-query'
import { cn } from 'cn'

import { Mark } from '@/components/cover'
import { Button } from '@/components/ui/button'
import { api } from '@/lib/api'
import { serviceWords } from '@/lib/format'
import { Link } from '@/lib/router'
import type { Owner, PortsReport } from '@/lib/types'

const up = ['running', 'starting', 'restarting']

function who(owner: Owner) {
  return `${owner.name ?? 'Unknown program'}${owner.pid ? `, process ${owner.pid}` : ''}`
}

/** Which port belongs to what. A port two projects share is fine until both run at once. */
export function PortsPage() {
  const { data, refetch, isFetching } = useQuery({
    queryKey: ['ports'],
    queryFn: () => api.get<PortsReport>('/ports'),
    refetchInterval: 5000,
    staleTime: 0,
  })
  const shared = data?.projects.filter((row) => new Set(row.users.map((u) => u.project_id)).size > 1) ?? []

  return (
    <div className="grid max-w-5xl gap-10">
      <div className="flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1>Ports</h1>
          <p className="mt-2 max-w-[65ch] text-soft">
            Each port your projects use, and what's on it now. Omni itself is on <span className="code text-foreground">{data?.omni ?? '…'}</span>.
          </p>
        </div>
        <Button variant="outline" disabled={isFetching} onClick={() => void refetch()}>
          Check again
        </Button>
      </div>

      {shared.length > 0 && (
        <p className="rounded-lg border border-warm/40 bg-warm/10 px-5 py-4">
          {shared.length === 1 ? `Port ${shared[0].port} is` : `Ports ${shared.map((r) => r.port).join(', ')} are`} used by more than one project, so
          those can't run at the same time. Detect again, in a project's Edit tab, moves a service whose port nothing in the code points at. Where the
          project's own files name the port, change it there first.
        </p>
      )}

      <section aria-label="Ports your projects use" className="overflow-hidden rounded-lg border border-line bg-panel">
        {data && !data.projects.length && <p className="p-6 text-soft">None of your projects has a port yet.</p>}
        {!!data?.projects.length && (
          <table className="w-full border-collapse text-left">
            <thead className="text-sm text-soft">
              <tr className="border-b border-line">
                <th className="w-24 py-3 pr-4 pl-6 font-normal">Port</th>
                <th className="py-3 pr-4 font-normal">Used by</th>
                <th className="py-3 pr-6 font-normal">Now</th>
              </tr>
            </thead>
            <tbody>
              {data.projects.map((row) => {
                const clash = new Set(row.users.map((u) => u.project_id)).size > 1
                const mine = row.users.find((u) => up.includes(u.state))
                return (
                  <tr key={row.port} className="border-b border-line last:border-0">
                    <td className={cn('py-3 pr-4 pl-6 text-lg font-semibold', clash && 'text-warm')}>{row.port}</td>
                    <td className="py-3 pr-4">
                      <ul className="grid gap-2">
                        {row.users.map((u) => (
                          <li key={`${u.project_id} ${u.service}`} className="flex items-center gap-3">
                            <Mark id={u.project_id} name={u.project} />
                            <span className="min-w-0 break-words">
                              <Link className="rounded-sm outline-none hover:text-sky focus-visible:ring-2 focus-visible:ring-ring" href={`/projects/${u.project_id}`}>
                                {u.project}
                              </Link>{' '}
                              <span className="text-soft">{u.service}</span>
                            </span>
                          </li>
                        ))}
                      </ul>
                    </td>
                    <td className="py-3 pr-6">
                      {mine ? (
                        <span className="flex items-center gap-3">
                          <span className="light" data-is={mine.state === 'running' ? 'live' : 'moving'} />
                          {row.users.length > 1 ? `${mine.service} of ${mine.project}, ${serviceWords[mine.state].toLowerCase()}` : serviceWords[mine.state]}
                        </span>
                      ) : row.owner ? (
                        <span className="flex items-center gap-3 text-warm" title={row.owner.command ?? undefined}>
                          <span className="light" data-is="warm" />
                          Taken by {who(row.owner)}
                        </span>
                      ) : (
                        <span className="flex items-center gap-3 text-soft">
                          <span className="light" />
                          Free
                        </span>
                      )}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        )}
      </section>

      {!!data?.others.length && (
        <section>
          <h2 className="text-lg">Other programs listening</h2>
          <p className="mt-1 mb-4 max-w-[65ch] text-soft">Omni didn't start these, so it leaves them alone. They are the usual reason a port is taken.</p>
          <ul className="divide-y divide-line overflow-hidden rounded-lg border border-line bg-panel">
            {data.others.map((owner) => (
              <li key={owner.port} className="grid grid-cols-[4.5rem_minmax(0,1fr)] gap-x-4 px-6 py-3">
                <span className="font-semibold">{owner.port}</span>
                <div className="min-w-0">
                  <p>{who(owner)}</p>
                  {owner.cwd && (
                    <p className="code truncate text-sm text-soft" title={owner.cwd}>
                      {owner.cwd}
                    </p>
                  )}
                </div>
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  )
}
