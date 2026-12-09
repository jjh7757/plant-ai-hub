// 로그인 앞 화면(01-01, 01-02)이 같이 쓰는 카드와 칸.
import { useEffect, useState, type ReactNode } from "react";
import { ApiError, get } from "@plant/ui";
import { SYSTEM_NAME } from "../api";

export const errText = (e: unknown) => (e instanceof ApiError ? e.message : e instanceof Error ? e.message : "처리하지 못했습니다.");

/** 로그인 앞이라 세션이 없다. `auth/brand`가 회사 표시 이름을 주면 그것을, 못 받으면 가칭을 쓴다. */
function useBrand(): string {
  const [name, setName] = useState(SYSTEM_NAME);
  useEffect(() => {
    let live = true;
    get<{ company_name?: string }>("auth/brand").then((r) => { if (live && r?.company_name) setName(r.company_name); }).catch(() => {});
    return () => { live = false; };
  }, []);
  return name;
}

export function AuthCard({ title, children, wide }: { title: string; children: ReactNode; wide?: boolean }) {
  const brand = useBrand();
  return (
    <div className="flex min-h-full items-center justify-center bg-ground p-3">
      <div className="panel w-full" style={{ maxWidth: wide ? 420 : 360 }}>
        <div className="border-b border-line bg-head px-4 py-2.5 font-semibold">{brand}</div>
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

/** 비밀번호 규칙 안내. 01-11의 값을 서버가 문장으로 주면 보이고, 못 받으면 안 보인다(위반 사유는 저장 때 서버가 알려 준다). */
export function PasswordRules() {
  const [text, setText] = useState("");
  useEffect(() => {
    let live = true;
    get<{ text?: string }>("auth/password-rules").then((r) => { if (live && r?.text) setText(r.text); }).catch(() => {});
    return () => { live = false; };
  }, []);
  return text ? <p className="mb-3 text-[12px] text-ink-2" style={{ whiteSpace: "pre-line" }}>{text}</p> : null;
}
