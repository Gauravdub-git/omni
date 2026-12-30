/** Talking to the engine: the tab's session and JSON requests. */

const KEY = 'omni-session'
let session = sessionStorage.getItem(KEY)
let onSignedOut = () => {}

export class ApiError extends Error {
  status: number
  code: string
  data: Record<string, unknown>
  fields: { path: string; message: string }[]

  constructor(status: number, error: { code?: string; message?: string; fields?: { path: string; message: string }[] }) {
    super(error.message ?? `The engine answered with an error (${status}).`)
    this.status = status
    this.code = error.code ?? 'unknown'
    this.data = error as Record<string, unknown>
    this.fields = error.fields ?? []
  }
}

export const getSession = () => session

export function whenSignedOut(callback: () => void) {
  onSignedOut = callback
}

export function signOut() {
  session = null
  sessionStorage.removeItem(KEY)
  onSignedOut()
}

/** Swap the launcher's one-time token for a session, and drop it from the address bar. */
export async function signIn(): Promise<string | null> {
  const token = new URLSearchParams(location.hash.slice(1)).get('token')
  if (!token) return session ? null : 'none'
  history.replaceState(null, '', location.pathname + location.search)
  try {
    const reply = await request<{ session: string }>('POST', '/session', { token })
    session = reply.session
    sessionStorage.setItem(KEY, session)
    return null
  } catch (error) {
    // A reload of an already signed-in tab may carry a spent token.
    return session ? null : (error as Error).message
  }
}

async function request<T>(method: string, path: string, body?: unknown): Promise<T> {
  let reply: Response
  try {
    reply = await fetch('/api/v1' + path, {
      method,
      headers: {
        ...(body !== undefined && { 'Content-Type': 'application/json' }),
        ...(session && { Authorization: `Bearer ${session}` }),
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    })
  } catch {
    throw new ApiError(0, { code: 'offline', message: "Omni isn't answering. Open it from its shortcut." })
  }
  const data = await reply.json().catch(() => null)
  if (!reply.ok) {
    const error = new ApiError(reply.status, data?.error ?? {})
    if (error.code === 'signed_out') signOut()
    throw error
  }
  return data as T
}

export const api = {
  get: <T>(path: string) => request<T>('GET', path),
  post: <T = unknown>(path: string, body: unknown = {}) => request<T>('POST', path, body),
  put: <T = unknown>(path: string, body: unknown) => request<T>('PUT', path, body),
  remove: <T = unknown>(path: string) => request<T>('DELETE', path),
  async text(path: string) {
    const reply = await fetch('/api/v1' + path, { headers: { Authorization: `Bearer ${session}` } })
    if (!reply.ok) throw new ApiError(reply.status, {})
    return reply.text()
  },
  async blob(path: string) {
    const reply = await fetch('/api/v1' + path, { headers: { Authorization: `Bearer ${session}` } })
    if (!reply.ok) throw new ApiError(reply.status, {})
    return reply.blob()
  },
}
