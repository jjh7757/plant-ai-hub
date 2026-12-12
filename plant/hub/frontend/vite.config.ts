import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// 개발 서버는 /api 를 AI 허브 백엔드(8500)로 넘긴다. 운영 빌드 결과(dist)는 백엔드가 / 에서 내준다.
// 화면 주소가 /approvals/A-… 같은 경로 꼴이라 백엔드는 /api·/agent·/if 밖의 모든 경로에 index.html을 돌려준다(hub/main.py).
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5500,
    proxy: { "/api": { target: "http://127.0.0.1:8500", changeOrigin: false } },
  },
  build: { outDir: "dist", emptyOutDir: true },
});
