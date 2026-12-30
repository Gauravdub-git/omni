import { cn } from 'cn'
import { ChevronDown, Plus, Trash2 } from 'lucide-react'
import { AnimatePresence, motion } from 'motion/react'
import { useId, useState, type ReactNode } from 'react'

import { Button } from '@/components/ui/button'
import { Checkbox } from '@/components/ui/checkbox'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select'
import { Switch } from '@/components/ui/switch'
import { Textarea } from '@/components/ui/textarea'
import { blankService, formatEnv, joinArgs, parseEnv, splitArgs } from '@/lib/format'
import type { Definition, Inspection, Runner, ServiceDef } from '@/lib/types'

export type FieldErrors = { path: string; message: string }[]

function Field({
  label,
  hint,
  error,
  className,
  children,
}: {
  label: string
  hint?: ReactNode
  error?: string
  className?: string
  children: (props: { id: string; 'aria-invalid'?: boolean; 'aria-describedby'?: string }) => ReactNode
}) {
  const id = useId()
  const note = error ?? hint
  return (
    <div className={cn('grid content-start gap-1.5', className)}>
      <Label htmlFor={id}>{label}</Label>
      {children({ id, 'aria-invalid': !!error || undefined, 'aria-describedby': note ? `${id}-note` : undefined })}
      {note && (
        <p id={`${id}-note`} className={cn('text-sm', error ? 'text-fault' : 'text-soft')}>
          {note}
        </p>
      )}
    </div>
  )
}

function Toggle({ label, hint, checked, onChange }: { label: string; hint?: string; checked: boolean; onChange: (v: boolean) => void }) {
  const id = useId()
  return (
    <div className="flex items-start gap-3">
      <Switch id={id} checked={checked} onCheckedChange={onChange} className="mt-0.5" />
      <div>
        <Label htmlFor={id}>{label}</Label>
        {hint && <p className="mt-1 text-sm text-soft">{hint}</p>}
      </div>
    </div>
  )
}

function Choice<T extends string>({
  id,
  value,
  options,
  onChange,
}: {
  id?: string
  value: T
  options: [T, string][]
  onChange: (v: T) => void
}) {
  return (
    <Select value={value} onValueChange={(v) => onChange(v as T)}>
      <SelectTrigger id={id} className="w-full">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        {options.map(([key, text]) => (
          <SelectItem key={key} value={key}>
            {text}
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  )
}

/** Keeps exactly what was typed while the parsed value goes to the parent. */
function ParsedText<T>({
  value,
  format,
  parse,
  onChange,
  area,
  ...rest
}: {
  value: T
  format: (v: T) => string
  parse: (t: string) => T
  onChange: (v: T) => void
  area?: boolean
  id?: string
  placeholder?: string
}) {
  const [text, setText] = useState(() => format(value))
  const props = {
    ...rest,
    value: text,
    onChange: (e: { target: { value: string } }) => {
      setText(e.target.value)
      onChange(parse(e.target.value))
    },
  }
  return area ? <Textarea rows={3} className="font-mono text-[13px]" {...props} /> : <Input {...props} />
}

const numeric = (text: string) => (/^\d+$/.test(text.trim()) ? Number(text) : null)

const runners: [Runner, string][] = [
  ['npm', 'package.json script'],
  ['python', 'Python'],
  ['node', 'Node script'],
  ['executable', 'Program or batch file'],
]

function ServiceEditor({
  service,
  index,
  others,
  errors,
  interpreters,
  onChange,
  onRemove,
  startOpen,
}: {
  service: ServiceDef
  index: number
  others: string[]
  errors: FieldErrors
  interpreters: Inspection['interpreters']
  onChange: (patch: Partial<ServiceDef>) => void
  onRemove?: () => void
  startOpen: boolean
}) {
  const [more, setMore] = useState(startOpen)
  const listId = useId()
  const error = (field: string) => errors.find((e) => e.path === `services.${index}.${field}`)?.message
  const own = errors.find((e) => e.path === `services.${index}`)?.message
  const set = onChange
  const probing = service.readiness.type
  return (
    <fieldset className="rounded-lg border border-line bg-panel">
      <legend className="sr-only">{service.name || `Service ${index + 1}`}</legend>
      <div className="grid grid-flow-dense gap-x-5 gap-y-4 p-4 @sm:grid-cols-2 @4xl:grid-cols-6">
        <Field label="Service name" error={error('name')} className="@4xl:col-span-2">
          {(p) => <Input {...p} value={service.name} onChange={(e) => set({ name: e.target.value })} placeholder="web" />}
        </Field>
        <Field label="Runs" className="@4xl:col-span-2">
          {(p) => (
            <Choice
              id={p.id}
              value={service.runner}
              options={runners}
              onChange={(runner) => set({ runner, module: false, runtime: runner === 'python' ? '.venv' : null })}
            />
          )}
        </Field>
        <Field
          label={{ npm: 'Script', python: service.module ? 'Module' : 'Script file', node: 'Script file', executable: 'Program' }[service.runner]}
          error={error('target')}
          className="@4xl:col-span-2"
        >
          {(p) => (
            <Input
              {...p}
              value={service.target}
              onChange={(e) => set({ target: e.target.value })}
              placeholder={{ npm: 'dev', python: service.module ? 'uvicorn' : 'main.py', node: 'server.js', executable: 'start.bat' }[service.runner]}
            />
          )}
        </Field>
        {service.runner === 'python' && (
          <>
            <Field
              label="Python"
              error={error('runtime')}
              hint="A virtual environment in the project, or a full path to python.exe."
              className="@sm:col-span-2 @4xl:col-span-4"
            >
              {(p) => (
                <>
                  <Input {...p} list={listId} value={service.runtime ?? ''} onChange={(e) => set({ runtime: e.target.value || null })} placeholder=".venv" />
                  <datalist id={listId}>
                    {interpreters.map((i) => (
                      <option key={i.path} value={i.path}>
                        {i.label}
                      </option>
                    ))}
                  </datalist>
                  {!service.runtime && interpreters.length > 0 && (
                    <div className="flex flex-wrap gap-1.5">
                      {interpreters.map((i) => (
                        <Button key={i.path} type="button" size="xs" variant="outline" title={i.path} onClick={() => set({ runtime: i.path })}>
                          {i.label}
                        </Button>
                      ))}
                    </div>
                  )}
                </>
              )}
            </Field>
            <div className="flex items-center @4xl:col-span-2">
              <Toggle label="Run as a module" hint="Like python -m uvicorn" checked={service.module} onChange={(module) => set({ module })} />
            </div>
          </>
        )}
        {service.runner === 'npm' && (
          <Field label="Package manager" className="@4xl:col-span-2">
            {(p) => (
              <Choice
                id={p.id}
                value={service.package_manager}
                options={[
                  ['npm', 'npm'],
                  ['pnpm', 'pnpm'],
                  ['yarn', 'Yarn'],
                ]}
                onChange={(package_manager) => set({ package_manager })}
              />
            )}
          </Field>
        )}
        <Field label="Arguments" error={error('args')} className={service.runner === 'npm' ? '@sm:col-span-2 @4xl:col-span-4' : '@sm:col-span-2 @4xl:col-span-6'}>
          {(p) => (
            <ParsedText id={p.id} value={service.args} format={joinArgs} parse={splitArgs} onChange={(args) => set({ args })} placeholder={service.module ? 'main:app --port 8000' : ''} />
          )}
        </Field>
        <Field label="Folder" hint="Inside the project. A dot means the project folder itself." error={error('cwd')} className="@sm:col-span-2 @4xl:col-span-4">
          {(p) => <Input {...p} value={service.cwd} onChange={(e) => set({ cwd: e.target.value })} />}
        </Field>
        <Field label="Port" hint="Leave empty if it has none." error={error('port')} className="@4xl:col-span-2">
          {(p) => (
            <Input
              {...p}
              inputMode="numeric"
              value={service.port ?? ''}
              onChange={(e) => set({ port: numeric(e.target.value) })}
            />
          )}
        </Field>
        {others.length > 0 && (
          <div className="grid gap-2 @sm:col-span-2 @4xl:col-span-6">
            <span className="text-sm font-medium">Starts after</span>
            <div className="flex flex-wrap gap-x-5 gap-y-2">
              {others.map((name) => (
                <label key={name} className="flex items-center gap-2">
                  <Checkbox
                    checked={service.depends_on.includes(name)}
                    onCheckedChange={(on) =>
                      set({ depends_on: on ? [...service.depends_on, name] : service.depends_on.filter((d) => d !== name) })
                    }
                  />
                  {name}
                </label>
              ))}
            </div>
          </div>
        )}
      </div>
      {own && <p className="px-4 pb-3 text-fault">{own}</p>}
      <AnimatePresence initial={false}>
        {more && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: 'auto', opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.18 }}
            className="overflow-hidden"
          >
            <div className="grid grid-flow-dense gap-x-5 gap-y-4 border-t p-4 @sm:grid-cols-2 @4xl:grid-cols-6">
              <Field label="Ready when" className="@4xl:col-span-2">
                {(p) => (
                  <Choice
                    id={p.id}
                    value={probing}
                    options={[
                      ['auto', 'Automatic'],
                      ['http', 'It answers web requests'],
                      ['tcp', 'Its port is open'],
                      ['none', 'It keeps running'],
                      ['exit', 'It finishes (one-off task)'],
                    ]}
                    onChange={(type) => set({ readiness: { ...service.readiness, type } })}
                  />
                )}
              </Field>
              <Field
                label="Health address"
                hint="Optional, such as /health"
                error={error('readiness.path')}
                className="@4xl:col-span-2"
              >
                {(p) => (
                  <Input
                    {...p}
                    disabled={!['auto', 'http'].includes(probing)}
                    value={service.readiness.path}
                    onChange={(e) => set({ readiness: { ...service.readiness, path: e.target.value } })}
                  />
                )}
              </Field>
              <Field label="Give up after (seconds)" error={error('readiness.timeout')} className="@4xl:col-span-2">
                {(p) => (
                  <Input
                    {...p}
                    inputMode="numeric"
                    value={service.readiness.timeout || ''}
                    onChange={(e) => set({ readiness: { ...service.readiness, timeout: numeric(e.target.value) ?? 0 } })}
                  />
                )}
              </Field>
              <Field label="Stop by" className="@4xl:col-span-2">
                {(p) => (
                  <Choice
                    id={p.id}
                    value={service.stop.method}
                    options={[
                      ['auto', 'Automatic'],
                      ['ctrl_c', 'Ctrl+C'],
                      ['ctrl_break', 'Ctrl+Break'],
                      ['http', 'Calling an address'],
                      ['kill', 'Ending it at once'],
                    ]}
                    onChange={(method) => set({ stop: { ...service.stop, method } })}
                  />
                )}
              </Field>
              <Field label="Shutdown address" error={error('stop.url') ?? error('stop')} className="@4xl:col-span-2">
                {(p) => (
                  <Input
                    {...p}
                    disabled={service.stop.method !== 'http'}
                    value={service.stop.url ?? ''}
                    onChange={(e) => set({ stop: { ...service.stop, url: e.target.value || null } })}
                  />
                )}
              </Field>
              <Field label="Force after (seconds)" error={error('stop.grace')} className="@4xl:col-span-2">
                {(p) => (
                  <Input
                    {...p}
                    inputMode="numeric"
                    value={service.stop.grace}
                    onChange={(e) => set({ stop: { ...service.stop, grace: numeric(e.target.value) ?? 0 } })}
                  />
                )}
              </Field>
              <Field
                label="Environment file"
                hint="Read at each start. Keep passwords and keys here."
                error={error('env_file')}
                className="@4xl:col-span-2"
              >
                {(p) => <Input {...p} value={service.env_file ?? ''} onChange={(e) => set({ env_file: e.target.value || null })} placeholder=".env" />}
              </Field>
              <Field label="Extra variables" hint="One NAME=value per line. Not for secrets." error={error('env')} className="@sm:col-span-2 @4xl:col-span-4">
                {(p) => <ParsedText area id={p.id} value={service.env} format={formatEnv} parse={parseEnv} onChange={(env) => set({ env })} />}
              </Field>
              <div className="grid gap-4 @sm:col-span-2 @sm:grid-cols-2 @sm:col-span-2 @4xl:col-span-6">
                <div className="grid content-start gap-3">
                  <Toggle
                    label="Restart if it crashes"
                    hint="Stops trying once it reaches the limit."
                    checked={service.restart.enabled}
                    onChange={(enabled) => set({ restart: { ...service.restart, enabled } })}
                  />
                  {service.restart.enabled && (
                    <div className="flex flex-wrap items-center gap-2 pl-11">
                      At most
                      <Input
                        aria-label="Restart limit"
                        className="h-8 w-16"
                        inputMode="numeric"
                        value={service.restart.max_attempts || ''}
                        onChange={(e) => set({ restart: { ...service.restart, max_attempts: numeric(e.target.value) ?? 0 } })}
                      />
                      times in
                      <Input
                        aria-label="Restart window in minutes"
                        className="h-8 w-16"
                        inputMode="numeric"
                        value={service.restart.window_minutes || ''}
                        onChange={(e) => set({ restart: { ...service.restart, window_minutes: numeric(e.target.value) ?? 0 } })}
                      />
                      minutes
                    </div>
                  )}
                </div>
                <Toggle label="Coloured output" hint="Asks the program to keep its colours." checked={service.color} onChange={(color) => set({ color })} />
              </div>
            </div>
          </motion.div>
        )}
      </AnimatePresence>
      <div className="flex justify-between border-t px-2 py-1.5">
        <Button type="button" size="sm" variant="ghost" aria-expanded={more} onClick={() => setMore(!more)}>
          <ChevronDown className={cn('transition-transform', more && 'rotate-180')} />
          {more ? 'Fewer settings' : 'Health, stopping and environment'}
        </Button>
        {onRemove && (
          <Button type="button" size="sm" variant="ghost" className="text-soft" onClick={onRemove}>
            <Trash2 /> Remove service
          </Button>
        )}
      </div>
    </fieldset>
  )
}

export function DefinitionEditor({
  value,
  onChange,
  errors,
  interpreters,
}: {
  value: Definition
  onChange: (next: Definition) => void
  errors: FieldErrors
  interpreters: Inspection['interpreters']
}) {
  // Stable keys, so removing a service doesn't shuffle half-typed text between rows.
  const [keys, setKeys] = useState(() => value.services.map(() => crypto.randomUUID()))
  const error = (path: string) => errors.find((e) => e.path === path)?.message

  const change = (index: number, patch: Partial<ServiceDef>) => {
    const before = value.services[index].name
    const services = value.services.map((s, i) => {
      if (i === index) return { ...s, ...patch }
      // Renaming a service keeps the links that point at it.
      return patch.name !== undefined && before
        ? { ...s, depends_on: s.depends_on.map((d) => (d === before ? patch.name! : d)) }
        : s
    })
    onChange({ ...value, services })
  }

  return (
    <div className="@container grid gap-7">
      <section className="grid grid-flow-dense gap-x-5 gap-y-4 @sm:grid-cols-2">
        <Field label="Project name" error={error('name')}>
          {(p) => <Input {...p} value={value.name} onChange={(e) => onChange({ ...value, name: e.target.value })} />}
        </Field>
        <Field label="Website" hint="An address on this computer. Leave empty if there isn't one." error={error('url')}>
          {(p) => (
            <Input {...p} value={value.url ?? ''} onChange={(e) => onChange({ ...value, url: e.target.value || null })} placeholder="http://localhost:5173" />
          )}
        </Field>
        <Toggle label="Open the website when it's ready" checked={value.open_browser} onChange={(open_browser) => onChange({ ...value, open_browser })} />
        <Toggle label="Open VS Code on start" checked={value.open_editor} onChange={(open_editor) => onChange({ ...value, open_editor })} />
      </section>
      <section className="grid gap-3">
        <h2 className="text-lg">Services</h2>
        {error('') && <p className="text-fault">{error('')}</p>}
        {error('services') && <p className="text-fault">{error('services')}</p>}
        {value.services.map((service, index) => (
          <ServiceEditor
            key={keys[index]}
            service={service}
            index={index}
            errors={errors}
            interpreters={interpreters}
            startOpen={errors.some((e) => new RegExp(`^services\\.${index}\\.(readiness|stop|env|restart)`).test(e.path))}
            others={value.services.filter((_, i) => i !== index).map((s) => s.name).filter(Boolean)}
            onChange={(patch) => change(index, patch)}
            onRemove={
              value.services.length > 1
                ? () => {
                    setKeys(keys.filter((_, i) => i !== index))
                    onChange({
                      ...value,
                      services: value.services
                        .filter((_, i) => i !== index)
                        .map((s) => ({ ...s, depends_on: s.depends_on.filter((d) => d !== service.name) })),
                    })
                  }
                : undefined
            }
          />
        ))}
        <Button
          type="button"
          variant="outline"
          className="justify-self-start"
          onClick={() => {
            setKeys([...keys, crypto.randomUUID()])
            onChange({ ...value, services: [...value.services, blankService()] })
          }}
        >
          <Plus /> Add service
        </Button>
      </section>
    </div>
  )
}

export function StorageChoice({ value, onChange }: { value: 'local' | 'portable'; onChange: (v: 'local' | 'portable') => void }) {
  const options = [
    ['local', 'In Omni', "The project folder isn't touched."],
    ['portable', 'In omni.yaml', 'A readable file in the project folder that you can share or version.'],
  ] as const
  return (
    <fieldset className="grid gap-2">
      <legend className="mb-2 text-sm font-medium">Keep these settings</legend>
      {options.map(([key, label, hint]) => (
        <label key={key} className="flex items-start gap-2.5">
          <input type="radio" name="storage" className="mt-1.5 accent-primary" checked={value === key} onChange={() => onChange(key)} />
          <span>
            {label}
            <span className="block text-sm text-soft">{hint}</span>
          </span>
        </label>
      ))}
    </fieldset>
  )
}
