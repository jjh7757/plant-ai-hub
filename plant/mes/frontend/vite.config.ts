import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// 진입점이 둘이다: index.html(관리 화면, 공용 화면 틀)과 pop/index.html(현장 단말 POP).
// 개발 서버는 /api 를 MES 백엔드(8300)로 넘긴다. 운영 빌드 결과(dist)는 백엔드가 / 와 /pop/ 에서 내준다.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5300,
    proxy: { "/api": { target: "http://127.0.0.1:8300", changeOrigin: false } },
  },
  build: {
    outDir: "dist",
    emptyOutDir: true,
    rollupOptions: {
      input: {
        main: "index.html",
        pop: "pop/index.html",
      },
    },
  },
});
