import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import { defineConfig, type Plugin } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// Where the proxy points: the backend of a development run on 8712 (data in `data-dev/`). NEXTRANS_API changes it.
const apiTarget = process.env.NEXTRANS_API || 'http://127.0.0.1:8712'

/** The tab's icon with its checksum in the address: a browser keeps a tab icon per address and does not ask again. */
function iconWithChecksum(): Plugin {
  return {
    name: 'icon-with-checksum',
    transformIndexHtml(html) {
      const sum = createHash('sha256').update(readFileSync(new URL('./public/favicon.svg', import.meta.url))).digest('hex').slice(0, 12)
      return html.replace(/href="\/favicon\.svg\?v=\d+"/, `href="/favicon.svg?v=${sum}"`)
    },
  }
}

export default defineConfig({
  plugins: [react(), tailwindcss(), iconWithChecksum()],
  build: {
    rollupOptions: {
      output: {
        // Libraries change rarely. In their own file, they stay cached in the browser after an update.
        manualChunks(id) {
          if (id.includes('node_modules')) return 'vendor'
          return undefined
        },
      },
    },
  },
  test: {
    environment: 'jsdom',
    globals: true,
    css: false,
    exclude: ['node_modules/**', 'dist/**'],
    maxWorkers: 2,
    // Times in the tests are written in the time zone of the person who wrote them; pin it so CI (UTC) agrees.
    env: { TZ: 'Europe/Berlin' },
  },
  server: {
    // Fixed port: if it is taken, Vite aborts instead of silently falling back to another one.
    port: 5710,
    strictPort: true,
    proxy: { '/api': { target: apiTarget, changeOrigin: false } },
  },
  preview: { port: 5710, strictPort: true },
})
