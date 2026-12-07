import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// 开发时 npm run dev，接口代理到本机控制中心；构建产物输出到 server/web/dist 由 FastAPI 托管
export default defineConfig({
  plugins: [react()],
  build: { outDir: "../server/web/dist", emptyOutDir: true, chunkSizeWarningLimit: 2000 },
  server: {
    port: 5173,
    proxy: { "/api": "http://127.0.0.1:9300", "/artifacts": "http://127.0.0.1:9300" },
  },
});
