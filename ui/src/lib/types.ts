export type Runner = 'python' | 'node' | 'npm' | 'executable'
export type Mode = 'local' | 'portable'

export interface ServiceDef {
  name: string
  runner: Runner
  target: string
  module: boolean
  package_manager: 'npm' | 'pnpm' | 'yarn'
  args: string[]
  cwd: string
  runtime: string | null
  env_file: string | null
  env: Record<string, string>
  depends_on: string[]
  port: number | null
  color: boolean
  readiness: { type: 'auto' | 'http' | 'tcp' | 'none' | 'exit'; path: string; timeout: number }
  stop: { method: 'auto' | 'ctrl_c' | 'ctrl_break' | 'http' | 'kill'; url: string | null; grace: number }
  restart: { enabled: boolean; max_attempts: number; window_minutes: number }
}

export interface Definition {
  schema_version: 1
  name: string
  url: string | null
  open_browser: boolean
  open_editor: boolean
  services: ServiceDef[]
}

export type ProjectStateName =
  | 'stopped'
  | 'starting'
  | 'running'
  | 'degraded'
  | 'stopping'
  | 'failed'
  | 'external'
  | 'blocked'
  | 'installing'

export type ServiceStateName =
  | 'waiting'
  | 'starting'
  | 'running'
  | 'restarting'
  | 'stopping'
  | 'stopped'
  | 'exiting'
  | 'completed'
  | 'failed'
  | 'interrupted'

export interface Metrics {
  cpu: number
  memory: number
  processes: number
}

export interface ServiceLive {
  name: string
  state: ServiceStateName
  pid: number | null
  exit_code: number | null
  failure: string | null
  verified: boolean
  started_at: number | null
  ready_at: number | null
  ended_at: number | null
  restarts: number
  listening: string[]
  metrics: Metrics | null
}

export interface Owner {
  port: number
  pid: number | null
  name: string | null
  cwd: string | null
  command: string | null
  likely: boolean
}

export interface Issue {
  service: string | null
  level: 'block' | 'warn'
  message: string
  fix: string
  owner?: Owner
  /** Omni can give this service a free port by itself. */
  movable?: boolean
}

/** One thing a project needs. install: Omni can fix it. you: only a person can. */
export interface Need {
  id: string
  kind: 'python' | 'packages' | 'node' | 'modules' | 'env' | 'server' | 'program'
  title: string
  status: 'ready' | 'install' | 'you'
  detail: string
  missing: string[]
  services: string[]
  file?: string
}

export interface Step {
  key: string
  label: string
  status: 'waiting' | 'active' | 'done' | 'warning' | 'failed' | 'cancelled'
  detail: string
}

export interface Operation {
  id: string
  project_id: string
  kind: 'start' | 'stop' | 'restart' | 'restart_service' | 'setup'
  status: 'running' | 'succeeded' | 'failed' | 'cancelled'
  steps: Step[]
  error: string | null
  issues: Issue[]
  run_id: number | null
  created_at: number
}

export interface Project {
  id: string
  name: string
  root: string
  mode: Mode
  created_at: number
  overrides: Record<string, { runtime: string }>
  definition: Definition
  revision: { id: number; created_at: number }
  state: ProjectStateName
  stuck: boolean
  issues: Issue[]
  attention: (Owner & { service: string }) | null
  review_needed: boolean
  commands: Record<string, string>
  services: Record<string, ServiceLive>
  run: {
    id: number
    revision_id: number
    trigger: string
    failure: string | null
    started_at: number
    ready_at: number | null
    ended_at: number | null
  } | null
  /** Added in 1.1, so absent while an older engine is still running. */
  needs?: Need[]
  last_run?: { started_at: number; ready_at: number | null; ended_at: number | null; result: string } | null
  /** Added in 1.2. picture changes whenever the website's picture does. */
  picture?: number | null
  stack?: Record<string, string[]>
  operation: Operation | null
  seq: number
}

export interface Workspace {
  id: string
  name: string
  project_ids: string[]
}

export interface Schedule {
  id: string
  target_type: 'project' | 'workspace'
  target_id: string
  action: 'start' | 'stop'
  time: string
  days: number[]
  enabled: boolean
  last_fired: string | null
  last_result: string | null
}

export interface Snapshot {
  epoch: string
  seq: number
  version: string
  notice: string | null
  home: string
  projects: Project[]
  workspaces: Workspace[]
  schedules: Schedule[]
}

export interface LogLine {
  n: number
  t: number
  s: 'out' | 'err' | 'omni' | 'stop'
  x: string
}

export interface DiffLine {
  op: ' ' | '+' | '-'
  text: string
}

/** One run on the week's timeline. end_known: false when Omni was cut off and can't say when it ended. */
export interface ActivityRun {
  id: number
  project_id: string
  result: string
  failure: string | null
  started_at: number
  ready_at: number | null
  ended_at: number | null
  end_known: boolean
}

export interface RunRecord {
  id: number
  revision_id: number
  trigger: string
  result: string
  failure: string | null
  started_at: number
  ready_at: number | null
  ended_at: number | null
  services: {
    name: string
    state: ServiceStateName
    exit_code: number | null
    failure: string | null
    restarts: number
  }[]
}

/** Something Omni found it could run. skipped: why it's left out of the plan, when it is. */
export interface Found {
  kind: string
  why: string
  website: boolean
  optional?: boolean
  skipped?: string | null
  note?: string | null
  role?: 'website' | 'server' | 'program'
  service: Partial<ServiceDef>
}

export interface PortUser {
  project_id: string
  project: string
  service: string
  state: ServiceStateName
}

export interface PortsReport {
  omni: number
  projects: { port: number; users: PortUser[]; owner: Owner | null }[]
  others: Owner[]
}

export interface ImportResult {
  path: string
  id: string | null
  name: string
  error: string | null
  services: number
  installing: boolean
}

export interface Inspection {
  root: string
  suggestion: Omit<Definition, 'services' | 'schema_version'> & { services: Partial<ServiceDef>[] }
  found: Found[]
  needs?: Need[]
  interpreters: { label: string; path: string }[]
  existing: Definition | null
  existing_error: string | null
  registered: { id: string; name: string } | null
}
