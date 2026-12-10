import { defineConfig } from "vitest/config";

// 화면 앱의 순수 계산(src/logic)만 시험한다. DOM이 필요 없다.
export default defineConfig({ test: { include: ["src/**/*.test.ts"] } });
