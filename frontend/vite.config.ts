import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    // في التطوير: /api تُحوَّل إلى الخلفية على 8000 (نفس أصل الواجهة في الإنتاج)
    proxy: {
      '/api': 'http://localhost:8000',
    },
  },
})
