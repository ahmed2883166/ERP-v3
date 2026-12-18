import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  server: {
    // في التطوير: /api تُحوَّل إلى الخلفية على 8000 (نفس أصل الواجهة في الإنتاج).
    // changeOrigin: false مقصود — يبقى Host وOrigin كما يراها المتصفح (5173)،
    // فيمرّ فحص CSRF في Django على الأصل نفسه، وتبقى الواجهة والـAPI على أصل
    // واحد فلا حاجة إلى CORS ولا إلى كوكي SameSite=None (التي تحتاج HTTPS
    // فيرفضها المتصفح على HTTP فيفشل الدخول).
    proxy: {
      '/api': { target: 'http://localhost:8000', changeOrigin: false },
    },
  },
})
