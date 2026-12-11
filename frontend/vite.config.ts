import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

const backendHttpTarget = process.env.VITE_PROXY_TARGET || "http://localhost:8000";
const backendWsTarget = backendHttpTarget.replace(/^http/, "ws");

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: backendHttpTarget,
        changeOrigin: true,
      },
      "/ws": {
        target: backendWsTarget,
        ws: true,
      },
    },
  },
});
