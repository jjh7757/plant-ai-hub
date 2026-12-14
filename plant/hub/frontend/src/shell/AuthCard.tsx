// 로그인 앞 화면(H01)이 같이 쓰는 상자와 칸.
import { ApiError } from "@plant/ui";
import type { ReactNode } from "react";
import { SYSTEM_NAME } from "../api";

export const errText = (e: unknown) => (e instanceof ApiError ? e.message : e instanceof Error ? e.message : "처리하지 못했습니다.");

export function AuthCard({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div className="flex min-h-full items-center justify-center bg-ground p-3">
      <div className="w-full rounded-[10px] bg-panel px-8 pt-7 pb-8" style={{ maxWidth: 400 }}>
        <div className="text-ink-2">{SYSTEM_NAME}</div>
        <h1 className="m-0 mb-5 text-[24px] leading-[32px] font-normal">{title}</h1>
        {children}
      </div>
    </div>
  );
}

export function Row({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="fld mb-4"><span>{label}</span>{children}</label>
  );
}
