import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// 개발 서버는 /api 를 그룹웨어 백엔드(8400)로 넘긴다. 운영 빌드 결과(dist)는 백엔드가 / 에서 내준다.
// 화면 주소가 /approval/docs/… 같은 경로 꼴이라(해시 주소가 아니다) 백엔드는 /api·/if 밖의 모든 경로에 index.html을 돌려줘야 한다.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    port: 5400,
    proxy: { "/api": { target: "http://127.0.0.1:8400", changeOrigin: false } },
  },
  build: { outDir: "dist", emptyOutDir: true },
});
