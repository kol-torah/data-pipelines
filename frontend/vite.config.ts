import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import tailwindcss from '@tailwindcss/vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    // The admin site opened from another computer: on the home network, or over Tailscale
    // (by its short or full name).
    allowedHosts: ['supertop.local', 'supertop-tailscale', 'supertop-tailscale.tail5ff962.ts.net'],
    proxy: {
      '/api': 'http://localhost:8000',
    },
  },
})
