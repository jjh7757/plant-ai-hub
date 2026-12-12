// 로그인 앞 화면(H01)이 같이 쓰는 카드와 칸.
import { ApiError } from "@plant/ui";
import type { ReactNode } from "react";
import { SYSTEM_NAME } from "../api";

export const errText = (e: unknown) => (e instanceof ApiError ? e.message : e instanceof Error ? e.message : "처리하지 못했습니다.");

export function AuthCard({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="flex min-h-full items-center justify-center bg-ground p-3">
      <div className="panel w-full" style={{ maxWidth: 380 }}>
        <div className="border-b border-line bg-head px-4 py-2.5 font-semibold">{SYSTEM_NAME}</div>
        <div className="p-4">
          <h1 className="mb-3 text-[14px] font-semibold">{title}</h1>
          {children}
        </div>
      </div>
    </div>
  );
}

export function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="mb-2 grid grid-cols-1 items-center gap-1 sm:grid-cols-[108px_1fr] sm:gap-2">
      <span className="lbl">{label}</span>{children}
    </label>
  );
}
