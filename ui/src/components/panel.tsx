import { cn } from 'cn'
import { Maximize2, Minimize2, X } from 'lucide-react'
import { motion } from 'motion/react'
import { useEffect, useState, type ReactNode } from 'react'

import { Button } from '@/components/ui/button'
import { navigate } from '@/lib/router'

/** The sidebar beside the cards. It can take the whole window when there's a lot to read. */
export function Panel({ label, children }: { label: string; children: ReactNode }) {
  const [wide, setWide] = useState(localStorage.getItem('omni-wide') === '1')
  useEffect(() => {
    const close = (event: KeyboardEvent) => {
      const busy = (event.target as HTMLElement).closest?.('input, textarea, [role=dialog], [role=alertdialog], [role=listbox]')
      if (event.key === 'Escape' && !event.defaultPrevented && !busy) navigate('/')
    }
    window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [])
  const size = wide ? 'Make the sidebar smaller' : 'Fill the window'
  return (
    <motion.aside
      aria-label={label}
      data-wide={wide}
      initial={{ x: 40, opacity: 0 }}
      animate={{ x: 0, opacity: 1 }}
      transition={{ duration: 0.18, ease: 'easeOut' }}
      className={cn('absolute inset-0 z-20 flex flex-col border-line bg-panel lg:static lg:shrink-0 lg:border-l', wide ? 'lg:w-full' : 'lg:w-[32rem] 2xl:w-[38rem]')}
    >
      <div className="absolute top-4 right-5 z-20 flex rounded-md bg-rail/90 backdrop-blur-sm">
        <Button
          size="icon"
          variant="ghost"
          className="hidden lg:inline-flex"
          aria-label={size}
          title={size}
          onClick={() => {
            localStorage.setItem('omni-wide', wide ? '0' : '1')
            setWide(!wide)
          }}
        >
          {wide ? <Minimize2 /> : <Maximize2 />}
        </Button>
        <Button size="icon" variant="ghost" aria-label="Close" title="Close" onClick={() => navigate('/')}>
          <X />
        </Button>
      </div>
      <div className="min-h-0 flex-1 overflow-y-auto">{children}</div>
    </motion.aside>
  )
}
