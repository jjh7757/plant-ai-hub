// 화면별 기능 버튼(actions)이 값을 먼저 물어야 할 때 띄우는 작은 입력 창.
// run이 실패 정보(422의 params 오류)를 돌려주면 창을 열어 둔 채 그 칸에 표시하고, null이면 닫는다.
import { useState } from "react";
import type { Field, Json } from "../api/types";
import { resolveDefaults } from "../logic/save";
import { Modal } from "../shell/Dialogs";
import { FieldEditor } from "./FieldEditor";

export function ParamsDialog({ title, fields, run, onClose }: {
  title: string; fields: Field[]; run: (values: Json) => Promise<{ errors: Record<string, string>; message: string } | null>; onClose: () => void;
}) {
  const [data, setData] = useState<Json>(() => resolveDefaults(fields, null));
  const [errs, setErrs] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit() {
    const e: Record<string, string> = {};
    for (const f of fields) {
      const v = data[f.name];
      if (f.required && (v === undefined || v === null || v === "")) e[f.name] = `${f.label}은(는) 필수 항목입니다.`;
    }
    setErrs(e); setMsg(Object.values(e)[0] ?? "");
    if (Object.keys(e).length) return;
    setBusy(true);
    const fail = await run(data);
    setBusy(false);
    if (!fail) { onClose(); return; }
    setErrs(fail.errors); setMsg(fail.message);
  }

  return (
    <Modal title={title} onClose={onClose} width={420}
      footer={<><button className="btn" onClick={onClose}>취소</button><button className="btn btn-primary" disabled={busy} onClick={() => void submit()}>확인</button></>}>
      <div className="flex flex-col gap-1.5" onKeyDown={(e) => { if (e.key === "Enter" && !(e.target instanceof HTMLTextAreaElement)) void submit(); }}>
        {fields.filter((f) => !f.hidden).map((f, i) => (
          <label key={f.name} className="grid grid-cols-[96px_1fr] items-center gap-1.5">
            <span className={`lbl ${f.required ? "req" : ""}`}>{f.label}</span>
            <FieldEditor field={f} data={data} readOnly={false} variant="box" autoFocus={i === 0} error={errs[f.name]}
              onChange={(patch) => { setData((d) => ({ ...d, ...patch })); setErrs((x) => { const n = { ...x }; for (const k of Object.keys(patch)) delete n[k]; return n; }); }} />
          </label>
        ))}
        {msg && <div className="text-danger" role="alert">{msg}</div>}
      </div>
    </Modal>
  );
}
