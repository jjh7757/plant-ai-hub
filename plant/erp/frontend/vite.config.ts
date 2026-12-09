import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// 개발 서버는 /api 를 ERP 백엔드(8100)로 넘긴다. 운영 빌드 결과(dist)는 백엔드가 / 에서 내준다.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5100,
    proxy: { "/api": { target: "http://127.0.0.1:8100", changeOrigin: false } },
  },
  build: { outDir: "dist", emptyOutDir: true },
});
