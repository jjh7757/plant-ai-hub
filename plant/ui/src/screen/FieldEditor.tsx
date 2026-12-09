// Field 종류별 입력. 조회조건·머리·시트 칸·입력 창(params)이 모두 이것을 쓴다.
import { forwardRef, useEffect, useRef, useState, type KeyboardEvent, type Ref } from "react";
import { get } from "../api/client";
import type { CodeItem, Field, Json } from "../api/types";
import { joinMulti, parseMulti } from "../logic/fields";
import { formatByType, isNumericType, maxDecimalsOf, monthToYyyymm, parseNumeric, sanitizeTyping, yyyymmToMonth } from "../logic/format";
import { helpCodeKey, helpNameKey } from "../logic/save";

// ---- 사용자정의코드 목록(대분류별로 한 번만 받는다) ----
const codeCache = new Map<string, Promise<CodeItem[]>>();
export function loadCodes(major: string): Promise<CodeItem[]> {
  let p = codeCache.get(major);
  if (!p) {
    p = get<CodeItem[]>(`sy/codes/${major}`)
      .catch((e) => { codeCache.delete(major); throw e; });
    codeCache.set(major, p);
  }
  return p;
}
export const clearCodeCache = () => codeCache.clear();

function useCodes(major: string | undefined): CodeItem[] {
  const [items, setItems] = useState<CodeItem[]>([]);
  useEffect(() => {
    if (!major) return;
    let live = true;
    loadCodes(major).then((r) => live && setItems(r)).catch(() => undefined);
    return () => { live = false; };
  }, [major]);
  return items;
}

const isOff = (u: CodeItem["use_yn"]) => u === false || u === "N";

export interface FieldEditorProps {
  field: Field;
  data: Json;
  readOnly: boolean;
  /** 금액 권한이 없어 서버가 null로 보낸 금액 칸 */
  masked?: boolean;
  error?: string;
  variant: "box" | "cell";
  autoFocus?: boolean;
  onChange: (patch: Json) => void;
  /** help 칸: 입력한 글자로 코드도움을 연다. 글자 없이 열면 q는 빈 글자. */
  onHelp?: (q: string) => void;
  onClear?: () => void;
  onEnterQuery?: () => void;
}

export const isChecked = (v: unknown) => v === true || v === "true" || v === "1" || v === 1;
/** check 값: 문자열로 주고받는 셀(type_from)은 "1"/"0" */
export const checkValue = (field: Field, on: boolean): boolean | string => (field.as_string ? (on ? "1" : "0") : on);

export function displayText(field: Field, data: Json): string {
  const v = data[field.name];
  switch (field.type) {
    case "password": return v ? "••••••" : "";
    case "check": return isChecked(v) ? "Y" : "";
    case "multi": return parseMulti(v).map((x) => field.options?.find((o) => o.value === x)?.label ?? x).join(", ");
    case "help": {
      const cd = data[helpCodeKey(field, data)];
      const nm = data[helpNameKey(field)];
      return [cd, nm].filter((x) => x !== undefined && x !== null && x !== "").join("  ");
    }
    case "code": return String(data[`${field.name}_nm`] ?? v ?? "");
    case "select": return field.options?.find((o) => o.value === v)?.label ?? (v == null ? "" : String(v));
    default: return formatByType(field, v);
  }
}

export const FieldEditor = forwardRef<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement, FieldEditorProps>(
  function FieldEditor(props, ref) {
    const { field, data, readOnly, masked, error, variant, autoFocus, onChange, onHelp, onClear, onEnterQuery } = props;
    const value = data[field.name];
    const cls = (extra = "") => `inp ${extra} ${readOnly ? "is-ro" : ""} ${error ? "is-err" : ""}`;
    const title = error ?? undefined;

    // 숫자: 입력하는 동안은 쉼표 없는 글자를, 벗어나면 형식을 갖춘 글자를 보인다.
    const [typing, setTyping] = useState<string | null>(null);
    // 코드도움: 입력 중인 글자
    const [draft, setDraft] = useState<string | null>(null);

    if (masked) return <input className={cls("num")} value="***" readOnly tabIndex={-1} aria-label={field.label} />;

    const common = { "aria-label": field.label, title, "aria-invalid": error ? true : undefined } as const;

    if (isNumericType(field.type)) {
      const max = maxDecimalsOf(field.type);
      return (
        <input
          {...common} ref={ref as Ref<HTMLInputElement>} className={cls("num")} inputMode="decimal"
          autoFocus={autoFocus} readOnly={readOnly}
          value={typing ?? formatByType(field, value)}
          onFocus={(e) => { if (!readOnly) { setTyping(value == null ? "" : String(value)); requestAnimationFrame(() => e.target.select?.()); } }}
          onBlur={() => setTyping(null)}
          onChange={(e) => {
            const t = sanitizeTyping(e.target.value, max);
            if (t === null) return;
            setTyping(t);
            const pv = t === "" || t === "-" ? null : parseNumeric(field.type, t);
            onChange({ [field.name]: field.as_string && pv !== null ? String(pv) : pv });
          }}
          onKeyDown={(e) => { if (e.key === "Enter" && !e.defaultPrevented) onEnterQuery?.(); }}
        />
      );
    }

    switch (field.type) {
      case "textarea":
        return (
          <textarea {...common} ref={ref as Ref<HTMLTextAreaElement>} className={cls()} rows={2} readOnly={readOnly}
            autoFocus={autoFocus} value={(value as string) ?? ""} onChange={(e) => onChange({ [field.name]: e.target.value })} />
        );
      case "date":
        return (
          <input {...common} ref={ref as Ref<HTMLInputElement>} type="date" className={cls()} readOnly={readOnly}
            autoFocus={autoFocus} value={(value as string) ?? ""} onChange={(e) => onChange({ [field.name]: e.target.value || null })}
            onKeyDown={(e) => { if (e.key === "Enter") onEnterQuery?.(); }} />
        );
      case "yyyymm":
        return (
          <input {...common} ref={ref as Ref<HTMLInputElement>} type="month" className={cls()} readOnly={readOnly}
            autoFocus={autoFocus} value={yyyymmToMonth(value)} onChange={(e) => onChange({ [field.name]: e.target.value ? monthToYyyymm(e.target.value) : null })}
            onKeyDown={(e) => { if (e.key === "Enter") onEnterQuery?.(); }} />
        );
      case "datetime":
        return <input {...common} ref={ref as Ref<HTMLInputElement>} className={cls()} readOnly tabIndex={readOnly ? -1 : 0} value={formatByType(field, value)} />;
      case "check":
        return (
          <input {...common} ref={ref as Ref<HTMLInputElement>} type="checkbox" autoFocus={autoFocus}
            checked={isChecked(value)} disabled={readOnly}
            onChange={(e) => onChange({ [field.name]: checkValue(field, e.target.checked) })} />
        );
      case "password":
        return (
          <input {...common} ref={ref as Ref<HTMLInputElement>} type="password" className={cls()} readOnly={readOnly} autoFocus={autoFocus} autoComplete="new-password"
            value={(value as string) ?? ""} onChange={(e) => onChange({ [field.name]: e.target.value || null })}
            onKeyDown={(e) => { if (e.key === "Enter") onEnterQuery?.(); }} />
        );
      case "multi":
        return <MultiSelect field={field} value={value} readOnly={readOnly} error={error} onChange={(v) => onChange({ [field.name]: v })} />;
      case "select":
        return (
          <select {...common} ref={ref as Ref<HTMLSelectElement>} className={cls()} disabled={readOnly} autoFocus={autoFocus}
            value={(value as string) ?? ""} onChange={(e) => onChange({ [field.name]: e.target.value || null })}>
            <option value=""></option>
            {field.options?.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
          </select>
        );
      case "code":
        return <CodeSelect {...{ field, data, readOnly, error, onChange, autoFocus }} ref={ref as Ref<HTMLSelectElement>} />;
      case "help": {
        const codeKey = helpCodeKey(field, data);
        const shown = draft ?? String(data[codeKey] ?? "");
        const nm = data[helpNameKey(field)];
        const keyHandler = (e: KeyboardEvent<HTMLInputElement>) => {
          if (readOnly) return;
          if (e.key === "F4" || (e.key === "ArrowDown" && e.altKey)) { e.preventDefault(); e.stopPropagation(); onHelp?.(shown); setDraft(null); return; }
          if (e.key === "Enter" && draft !== null) {
            e.preventDefault(); e.stopPropagation();
            const q = draft.trim(); setDraft(null);
            if (q === "") onClear?.(); else onHelp?.(q);
            return;
          }
          if (e.key === "Enter") onEnterQuery?.();
        };
        const input = (
          <input
            {...common} ref={ref as Ref<HTMLInputElement>} className={cls()} autoFocus={autoFocus} readOnly={readOnly}
            value={shown} placeholder={readOnly ? "" : "더블클릭 · Enter"}
            onChange={(e) => setDraft(e.target.value)}
            onBlur={() => setDraft(null)}
            onDoubleClick={() => { if (!readOnly) { onHelp?.(draft ?? ""); setDraft(null); } }}
            onKeyDown={keyHandler}
          />
        );
        if (variant === "cell") return input;
        return (
          <div className="flex min-w-0 gap-1">
            <div className="w-[46%] min-w-0 shrink-0">{input}</div>
            <input className="inp is-ro" readOnly tabIndex={-1} value={nm == null ? "" : String(nm)} aria-label={`${field.label} 이름`} />
          </div>
        );
      }
      default:
        return (
          <input {...common} ref={ref as Ref<HTMLInputElement>} className={cls()} readOnly={readOnly} autoFocus={autoFocus}
            value={(value as string) ?? ""} onChange={(e) => onChange({ [field.name]: e.target.value })}
            onKeyDown={(e) => { if (e.key === "Enter") onEnterQuery?.(); }} />
        );
    }
  },
);

const CodeSelect = forwardRef<HTMLSelectElement, Pick<FieldEditorProps, "field" | "data" | "readOnly" | "error" | "onChange" | "autoFocus">>(
  function CodeSelect({ field, data, readOnly, error, onChange, autoFocus }, ref) {
    const items = useCodes(field.major);
    const value = (data[field.name] as string | null | undefined) ?? "";
    const list = items.filter((i) => !isOff(i.use_yn) || i.code === value).sort((a, b) => (a.sort_order ?? 0) - (b.sort_order ?? 0));
    return (
      <select ref={ref} aria-label={field.label} title={error} className={`inp ${readOnly ? "is-ro" : ""} ${error ? "is-err" : ""}`}
        disabled={readOnly} autoFocus={autoFocus} value={value}
        onChange={(e) => {
          const code = e.target.value;
          const nm = list.find((i) => i.code === code)?.name;
          onChange({ [field.name]: code || null, [`${field.name}_nm`]: code ? nm ?? null : null });
        }}>
        <option value=""></option>
        {/* 목록이 아직 오지 않았어도 현재 값이 보이게 한다 */}
        {value && !list.some((i) => i.code === value) && <option value={value}>{String(data[`${field.name}_nm`] ?? value)}</option>}
        {list.map((i) => <option key={i.code} value={i.code}>{i.name}</option>)}
      </select>
    );
  },
);

/** 여러 개 고르기. 선택지는 options 또는 major의 코드, 값은 쉼표로 이은 문자열. */
function MultiSelect({ field, value, readOnly, error, onChange }: { field: Field; value: unknown; readOnly: boolean; error?: string; onChange: (v: string | null) => void }) {
  const codes = useCodes(field.options ? undefined : field.major);
  const opts = field.options ?? codes.filter((c) => !isOff(c.use_yn)).map((c) => ({ value: c.code, label: c.name }));
  const picked = parseMulti(value);
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const h = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    window.addEventListener("mousedown", h);
    return () => window.removeEventListener("mousedown", h);
  }, [open]);
  const text = picked.map((x) => opts.find((o) => o.value === x)?.label ?? x).join(", ");
  return (
    <div ref={box} className="relative min-w-0" onKeyDown={(e) => { if (e.key === "Escape") setOpen(false); }}>
      <button type="button" aria-label={field.label} aria-haspopup="listbox" aria-expanded={open} disabled={readOnly} title={error ?? text}
        className={`inp text-left ${readOnly ? "is-ro" : ""} ${error ? "is-err" : ""}`} style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}
        onClick={() => setOpen((o) => !o)}>{text || " "}</button>
      {open && (
        <div role="listbox" aria-multiselectable className="absolute left-0 top-[25px] z-30 max-h-[220px] min-w-full overflow-auto border border-line bg-panel p-1" style={{ width: "max-content" }}>
          {opts.map((o) => (
            <label key={o.value} className="flex items-center gap-1.5 whitespace-nowrap px-1 py-[2px] hover:bg-head">
              <input type="checkbox" checked={picked.includes(o.value)}
                onChange={(e) => { const n = new Set(picked); if (e.target.checked) n.add(o.value); else n.delete(o.value); onChange(joinMulti(n, opts.map((x) => x.value))); }} />
              {o.label}
            </label>
          ))}
          {opts.length === 0 && <div className="px-1 text-ink-2">선택지가 없습니다.</div>}
        </div>
      )}
    </div>
  );
}
