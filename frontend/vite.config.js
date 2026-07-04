import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// Proxy API calls to the FastAPI backend so the browser talks to the same
// origin in dev (no CORS surprises). Override the target with VITE_API_TARGET.
const target = process.env.VITE_API_TARGET || 'http://127.0.0.1:8000'

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      '/query': { target, changeOrigin: true },
      '/ingest': { target, changeOrigin: true },
      '/graph': { target, changeOrigin: true },
      '/health': { target, changeOrigin: true },
    },
  },
})
