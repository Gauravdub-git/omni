import { useSyncExternalStore, type AnchorHTMLAttributes } from 'react'

const listeners = new Set<() => void>()
let guard: (() => boolean) | null = null

window.addEventListener('popstate', () => listeners.forEach((f) => f()))

/** Ask before leaving a page with unsaved edits. */
export function setLeaveGuard(check: (() => boolean) | null) {
  guard = check
}

export function navigate(path: string) {
  if (path === location.pathname) return
  if (guard && !guard()) return
  guard = null
  history.pushState(null, '', path)
  listeners.forEach((f) => f())
}

export const usePath = () =>
  useSyncExternalStore(
    (notify) => {
      listeners.add(notify)
      return () => listeners.delete(notify)
    },
    () => location.pathname,
  )

export function Link({ href, onClick, ...rest }: AnchorHTMLAttributes<HTMLAnchorElement> & { href: string }) {
  return (
    <a
      href={href}
      onClick={(event) => {
        onClick?.(event)
        if (event.defaultPrevented || event.button || event.ctrlKey || event.metaKey || event.shiftKey) return
        event.preventDefault()
        navigate(href)
      }}
      {...rest}
    />
  )
}

/** True when it's fine to go: nothing is unsaved, or the person agreed to lose it. */
export const mayLeave = () => !guard || guard()
