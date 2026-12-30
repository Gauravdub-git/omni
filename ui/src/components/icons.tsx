const line = { viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', strokeWidth: 1.5, strokeLinecap: 'round', strokeLinejoin: 'round', 'aria-hidden': true } as const

export const BrowserIcon = () => (
  <svg {...line} className="size-[18px] shrink-0">
    <circle cx="12" cy="12" r="9" />
    <path d="M3 12h18M12 3c2.6 2.6 3.9 5.6 3.9 9s-1.3 6.4-3.9 9c-2.6-2.6-3.9-5.6-3.9-9S9.4 5.6 12 3z" />
  </svg>
)

export const CodeIcon = () => (
  <svg {...line} className="size-[18px] shrink-0">
    <path d="M16 3v18l5-2.5v-13z" />
    <path d="M16 8.2 5 17.5l-2-1.2L16 3" />
    <path d="M16 15.8 5 6.5 3 7.7 16 21" />
  </svg>
)
