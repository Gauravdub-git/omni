import './index.css'

import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

import App, { SignedOut } from './App'
import { signIn, whenSignedOut } from './lib/api'
import { connect } from './lib/live'

const root = createRoot(document.getElementById('root')!)
whenSignedOut(() => root.render(<SignedOut reason="This tab's sign-in has ended." />))

// A launch link opened in a tab that already shows Omni changes only the hash, which doesn't reload the page.
window.addEventListener('hashchange', () => location.hash.startsWith('#token=') && location.reload())

// Signing in happens once, before React, because the token only works once.
void signIn().then((problem) => {
  if (problem) return root.render(<SignedOut reason={problem} />)
  connect()
  root.render(
    <StrictMode>
      <App />
    </StrictMode>,
  )
})
