import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { OperationalApp } from './operational'
import '@fontsource-variable/host-grotesk'
import '@fontsource-variable/atkinson-hyperlegible-mono'
import './tokens.css'
import './base.css'
import './operational.css'

createRoot(document.getElementById('root')!).render(<StrictMode><OperationalApp /></StrictMode>)
