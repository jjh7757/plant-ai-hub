/// <reference types="vite/client" />
interface ImportMetaEnv {
  /** "1"이면 가짜 서버로 돈다(개발 서버 전용). */
  readonly VITE_MOCK?: string;
}
