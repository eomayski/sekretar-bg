import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// API-то (uvicorn sekretar.api:app --port 8000) се достъпва през /api.
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': {
        target: process.env.SEKRETAR_API ?? 'http://127.0.0.1:8000',
        rewrite: (path) => path.replace(/^\/api/, ''),
      },
    },
  },
})
