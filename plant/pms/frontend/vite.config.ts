import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// 개발 서버는 /api 를 PMS 백엔드(8200)로 넘긴다. 운영 빌드 결과(dist)는 백엔드가 / 에서 내준다.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5200,
    proxy: { "/api": { target: "http://127.0.0.1:8200", changeOrigin: false } },
  },
  build: { outDir: "dist", emptyOutDir: true },
});
