import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    // ICA_API overrides the backend origin (e.g. a second server on another port)
    proxy: {
      "/api": process.env.ICA_API || "http://127.0.0.1:8000",
      "/files": process.env.ICA_API || "http://127.0.0.1:8000",
    },
  },
});
