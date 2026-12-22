import { defineConfig } from 'vitest/config'
import react from '@vitejs/plugin-react'
import { readFileSync } from 'node:fs'

const policy = "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'none'; base-uri 'none'; form-action 'none'"

const operationalPolicy = "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src 'self'; frame-src 'self' https://www.tradingview-widget.com; base-uri 'none'; form-action 'none'"

export default defineConfig(({ mode }) => mode === 'operational' ? {
  base: './',
  publicDir: false,
  build: { outDir: 'dist-operational' },
  plugins: [react(), {
    name: 'marketpulse-operational-profile',
    transformIndexHtml: {
      order: 'pre',
      handler(html) {
        return html.replace('/src/main.tsx', '/src/operational-main.tsx')
          .replace('Local market anomaly research terminal', 'Market charts and SEC disclosure monitoring')
          .replace('<head>', `<head><meta http-equiv="Content-Security-Policy" content="${operationalPolicy}"><meta name="referrer" content="no-referrer">`)
      },
    },
    generateBundle() {
      for (const fileName of ['widget.html', 'widget.js', 'widget.css']) {
        this.emitFile({ type: 'asset', fileName, source: readFileSync(new URL(`./operational/${fileName}`, import.meta.url)) })
      }
      this.emitFile({ type: 'asset', fileName: 'THIRD_PARTY_NOTICES.txt',
        source: readFileSync(new URL('./public/THIRD_PARTY_NOTICES.txt', import.meta.url)) })
      this.emitFile({ type: 'asset', fileName: '.nojekyll', source: '' })
    },
  }],
} : mode === 'public-demo' ? {
  base: './',
  build: { outDir: 'dist-public' },
  plugins: [react(), {
    name: 'marketpulse-public-profile',
    transformIndexHtml: {
      order: 'pre',
      handler(html) {
        return html.replace('/src/main.tsx', '/src/public-main.tsx')
          .replace('Local market anomaly research terminal', 'Synthetic market anomaly and quantitative research demo')
          .replace('<head>', `<head><meta http-equiv="Content-Security-Policy" content="${policy}">`)
      },
    },
    generateBundle() {
      this.emitFile({type: 'asset', fileName: 'PUBLIC-FIXTURE.sha256',
        source: readFileSync(new URL('./fixtures/public-demo.sha256', import.meta.url))})
      this.emitFile({type: 'asset', fileName: 'public-demo.json',
        source: readFileSync(new URL('./fixtures/public-demo.json', import.meta.url))})
      this.emitFile({type: 'asset', fileName: '_headers', source:
        `/*
  Content-Security-Policy: ${policy}; frame-ancestors 'none'
  X-Content-Type-Options: nosniff
  Referrer-Policy: no-referrer
  Permissions-Policy: camera=(), microphone=(), geolocation=()
`})
    },
  }],
} : {
  plugins: [react()],
  server: {
    host: '127.0.0.1',
    proxy: { '/api': { target: 'http://127.0.0.1:8765', changeOrigin: false } },
  },
  test: { environment: 'jsdom' },
})
