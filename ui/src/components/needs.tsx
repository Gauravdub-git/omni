import { attempt } from '@/components/actions'
import { api } from '@/lib/api'
import type { Need } from '@/lib/types'

const words = { ready: 'Ready', install: 'Not installed', you: 'Missing' }

/** What a project needs and how much of it is here. */
export function Needs({ needs, projectId }: { needs: Need[]; projectId?: string }) {
  return (
    <ul className="grid gap-4">
      {needs.map((need) => {
        const ready = need.status === 'ready'
        const word = need.kind === 'env' && !ready ? (need.status === 'you' ? 'Not filled in' : 'Not created') : words[need.status]
        return (
          <li key={need.id} className="grid grid-cols-[minmax(0,1fr)_auto] gap-x-5">
            <span className="flex items-center gap-3 break-words">
              <span className="light" data-is={ready ? 'live' : 'warm'} />
              {need.title}
            </span>
            <span className={ready ? 'text-soft' : 'text-warm'}>{word}</span>
            <p className="col-span-2 pl-5 text-sm break-words text-soft">{need.detail}</p>
            {need.kind !== 'env' && need.missing.length > 1 && <Names names={need.missing} />}
            {need.kind === 'env' && projectId && !ready && (
              <button
                type="button"
                className="word mt-1 ml-5 justify-self-start text-sm"
                onClick={() => attempt(api.post(`/projects/${projectId}/open-env`, { need: need.id }))}
              >
                Fill it in with VS Code
              </button>
            )}
          </li>
        )
      })}
    </ul>
  )
}

function Names({ names }: { names: string[] }) {
  return (
    <details className="group col-span-2 pl-5 text-sm text-soft">
      <summary className="word mt-1 w-fit cursor-pointer list-none text-foreground">
        <span className="group-open:hidden">Show the {names.length} missing</span>
        <span className="hidden group-open:inline">Hide them</span>
      </summary>
      <p className="mt-1.5 leading-6 break-words">{names.join(', ')}</p>
    </details>
  )
}
