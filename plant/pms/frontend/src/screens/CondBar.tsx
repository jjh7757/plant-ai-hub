// custom 화면의 조회조건 줄. 공용 화면 틀의 조건 줄과 같은 입력(FieldEditor·코드도움)을 쓰고 모양도 맞춘다.
// 공용 ScreenView는 조건 줄을 따로 꺼내 쓸 수 없어서 PMS 쪽에 둔다.
import { CodeHelpDialog, FieldEditor, groupRanges, helpFill, searchCodeHelp, visibleForTab, type Field, type Json } from "@plant/ui";
import { useState, type ReactNode } from "react";

interface HelpReq { field: Field; q: string; initial?: Awaited<ReturnType<typeof searchCodeHelp>>; ctx: Json; apply: (p: Json) => void }

const clearPatch = (f: Field): Json => {
  const base = f.name.replace(/_seq$/, "");
  return Object.fromEntries([f.name, `${base}_cd`, `${base}_no`, `${base}_nm`, ...Object.values(f.help_map ?? {})].map((n) => [n, null]));
};

export function CondBar({ fields, cond, onChange, onQuery, programId, readonlyNames, children }: {
  fields: Field[]; cond: Json; onChange: (patch: Json) => void; onQuery: () => void; programId: string;
  /** 고정 조건(메뉴가 정한 값)이라 고칠 수 없는 칸 */
  readonlyNames?: string[];
  children?: ReactNode;
}) {
  const [help, setHelp] = useState<HelpReq | null>(null);

  async function openHelp(f: Field, q: string) {
    if (!f.help) return;
    const ctx: Json = {};
    for (const n of f.help_ctx ?? []) ctx[n] = cond[n];
    if (q === "") { setHelp({ field: f, q, ctx, apply: onChange }); return; }
    try {
      const res = await searchCodeHelp(f.help, q, programId, ctx);
      if (res.rows.length === 1) onChange(helpFill(f, res.rows[0]!));
      else setHelp({ field: f, q, initial: res, ctx, apply: onChange });
    } catch { /* 검색 실패는 입력 칸이 그대로 남는 것으로 충분하다 */ }
  }

  const ro = (n: string) => !!readonlyNames?.includes(n);
  const editor = (f: Field) => (
    <FieldEditor field={f} data={cond} readOnly={ro(f.name)} variant="box" onChange={onChange} onEnterQuery={onQuery}
      onHelp={(q) => void openHelp(f, q)} onClear={() => onChange(clearPatch(f))} />
  );
  const width = (f: Field) => (f.width && f.width > 12 ? f.width : f.type === "help" ? 230 : f.type === "check" ? undefined : 150);

  return (
    <div className="panel shrink-0 p-2">
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
        {groupRanges(visibleForTab(fields, "")).map((g) =>
          g.kind === "single" ? (
            <label key={g.field.name} className="flex items-center gap-1.5">
              <span className={`lbl ${g.field.required ? "req" : ""}`}>{g.field.label}</span>
              <span style={{ width: width(g.field) }}>{editor(g.field)}</span>
            </label>
          ) : (
            <label key={g.from.name} className="flex items-center gap-1.5">
              <span className="lbl">{g.from.label}</span>
              <span style={{ width: 128 }}>{editor(g.from)}</span>
              <span className="text-ink-2">~</span>
              <span style={{ width: 128 }}>{editor(g.to)}</span>
            </label>
          ),
        )}
        {children}
      </div>
      {help && (
        <CodeHelpDialog title={`${help.field.label} 코드도움`} kind={help.field.help ?? ""} programId={programId} ctx={help.ctx}
          initialQ={help.q} initial={help.initial} onPick={(r) => { help.apply(helpFill(help.field, r)); setHelp(null); }} onClose={() => setHelp(null)} />
      )}
    </div>
  );
}

/** 조건 칸의 기본값. 공용 `resolveDefaults`가 `date` 칸의 `this_month`를 YYYYMM으로 만들기 때문에(달력 칸에 못 넣는다)
 *  날짜 칸은 `_from`이면 그 달 1일, `_to`면 그 달 마지막 날로 바꾼다. */
export function monthRangeDefaults(fields: Field[], base: Json, today: string): Json {
  const out: Json = { ...base };
  const [y, m] = today.split("-").map(Number);
  const last = new Date(Date.UTC(y!, m!, 0)).getUTCDate();
  const pad = (n: number) => String(n).padStart(2, "0");
  for (const f of fields) {
    if (f.type === "date" && f.default === "this_month") {
      out[f.name] = f.name.endsWith("_to") ? `${y}-${pad(m!)}-${pad(last)}` : `${y}-${pad(m!)}-01`;
    }
  }
  return out;
}
