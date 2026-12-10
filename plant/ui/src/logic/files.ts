// 액션 입력 창의 파일 고르기와 액션 응답의 파일 내려받기에 쓰는 순수 계산.
import type { Field, Json } from "../api/types";

/** 입력 창에 `file_name`과 (`file_data` 또는 `content_b64`) 칸이 함께 있으면 파일 고르기 대상이다. 내용 칸 이름을 돌려준다. */
export function filePickTarget(fields: Field[]): { nameField: string; dataField: string } | null {
  const names = new Set(fields.map((f) => f.name));
  if (!names.has("file_name")) return null;
  const data = ["file_data", "content_b64"].find((n) => names.has(n) && fields.find((f) => f.name === n)?.type === "textarea");
  return data ? { nameField: "file_name", dataField: data } : null;
}

/** `data:...;base64,XXXX` → `XXXX` */
export const stripDataUrl = (s: string): string => s.replace(/^data:[^,]*,/, "");

/** 액션 응답의 `result`가 내려받을 파일이면 이름과 내용(base64), 아니면 null. */
export function resultFile(result: Json | undefined): { name: string; b64: string; type?: string } | null {
  if (!result) return null;
  const b64 = result.data_b64, name = result.file_name;
  if (typeof b64 !== "string" || !b64 || typeof name !== "string" || !name) return null;
  return { name, b64, type: typeof result.content_type === "string" ? result.content_type : undefined };
}

/** base64 글 → 바이트 */
export function bytesFromBase64(b64: string): Uint8Array {
  const bin = atob(b64);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}
