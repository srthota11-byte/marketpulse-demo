import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { PublicDemo } from './public-demo'
import '@fontsource-variable/host-grotesk'
import '@fontsource-variable/atkinson-hyperlegible-mono'
import './styles.css'

createRoot(document.getElementById('root')!).render(
  <StrictMode><PublicDemo /></StrictMode>,
)
