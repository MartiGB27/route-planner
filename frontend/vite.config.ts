import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// In development the UI calls /api/...; Vite forwards it to the API, so the
// browser sees one origin (no CORS). In Docker, nginx does the same.
export default defineConfig({
  plugins: [react()],
  build: {
    rollupOptions: {
      output: {
        // Libraries in their own files: they change rarely, so browsers keep them cached.
        manualChunks: { react: ["react", "react-dom", "react-router-dom"], charts: ["recharts"] },
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: process.env.API_URL ?? "http://localhost:8000",
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, ""),
      },
    },
  },
});
