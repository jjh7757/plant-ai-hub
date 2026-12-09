// P03-09 자재식별이 쓰는 POP API 호출과 응답 모양 (03 5.10절, 9.10절 `/api/v1/pop/mt/…`).
// 공용 래퍼(`../api`)는 JSON만 다뤄서 PDF·이미지는 여기서 직접 부른다. 단말·세션 쿠키는 HttpOnly라 헤더가 없고 credentials만 쓴다.
import { PopApiError, popGet, popPost, popQs } from "../api";

export interface IssueRow {
  issue_seq: number;
  out_date: string;
  erp_out_no: string;
  erp_out_serl: number;
  erp_wo_no: string | null;
  item_no: string | null;
  item_name: string | null;
  spec: string | null;
  lot_no: string;
  /** ERP 용해번호. 대조 창에서는 회색으로 보일 뿐 입력 칸에 미리 채우지 않는다(5.10절 규칙 ①) */
  heat_no: string | null;
  qty: string;
  unit_cd: string;
  untagged_qty: string;
  cert_state: "없음" | "대기" | "완료" | "실패";
  file_count: number;
  recv_kind_name: string;
  recv_status_name: string;
  /** 이 작업반에 배분된 작업지시의 출고 */
  mine: boolean;
}

export interface TagRow {
  tag_seq: number;
  tag_no: string;
  item_name: string | null;
  lot_no: string;
  heat_no: string | null;
  qty: string;
  remain_qty: string;
  unit_cd: string;
  status_name: string;
  location: string | null;
  print_count: number;
  /** 성적서 사본을 화면으로 볼 수 있나(가져오기 완료). 아니면 대조 때 종이 성적서 사진이 필요하다 */
  cert_ready: boolean;
  issue_seq?: number;
}

export interface CertInfo {
  attach_group_seq: number | null;
  files: { serl: number; name: string; page_count: number | null; ready: boolean }[];
}

export interface ScanResult {
  kind: "식별표" | "피스" | "생산Lot";
  seq: number;
  no: string;
  detail: Record<string, unknown>;
}

export interface VerifyResult {
  tag_no: string;
  matched: boolean;
  status_name: string;
  verify_result_name: string;
  seq_no: number | null;
}

export const getIssues = () => popGet<{ rows: IssueRow[] }>("/mt/issues").then((r) => r.rows);
export const getTags = () => popGet<{ rows: TagRow[] }>("/mt/tags").then((r) => r.rows);
export const receiveIssue = (issueSeq: number) => popPost<{ recv_status_name: string; warnings: string[] }>(`/mt/issues/${issueSeq}/receive`);
export const issueTags = (issueSeq: number, qtys: string[]) => popPost<{ tags: { tag_seq: number; tag_no: string; qty: string }[] }>("/mt/tags", { issue_seq: issueSeq, qtys });
export const setLocation = (tagSeq: number, location: string) => popPost(`/mt/tags/${tagSeq}/location`, { location });
export const getCert = (issueSeq: number) => popGet<CertInfo>(`/mt/issues/${issueSeq}/cert`);
export const scanCode = (code: string) => popGet<ScanResult>(`/mt/scan${popQs({ code })}`);
export const verifyTag = (tagSeq: number, body: { stamp_heat_no: string; cert_heat_no: string; note?: string; photo?: { name: string; data_b64: string } }) =>
  popPost<VerifyResult>(`/mt/tags/${tagSeq}/verify`, body);

async function toError(res: Response): Promise<PopApiError> {
  let body: { code?: string; message?: string; [k: string]: unknown } = {};
  try { body = await res.json(); } catch { /* JSON이 아닌 본문 */ }
  const { code, message, ...extra } = body;
  return new PopApiError(res.status, code ?? "error", message ?? `요청을 처리하지 못했습니다. (${res.status})`, extra);
}

/** 식별표 라벨 PDF. 서버가 출력 횟수를 올린다. 돌려주는 값은 PDF Blob과 출력 횟수 */
export async function printTagLabel(tagSeq: number): Promise<{ blob: Blob; count: number }> {
  let res: Response;
  try { res = await fetch(`/api/v1/pop/mt/tags/${tagSeq}/print`, { method: "POST", credentials: "include", cache: "no-store", headers: { "Content-Type": "application/json" }, body: "{}" }); }
  catch { throw new PopApiError(0, "network", "서버에 연결하지 못했습니다."); }
  if (!res.ok) throw await toError(res);
  return { blob: await res.blob(), count: Number(res.headers.get("X-Print-Count") ?? "0") };
}

/** 피스 라벨 PDF(P03-10 [라벨 재출력]). 서버가 출력 횟수를 올린다 */
export async function printPieceLabel(pieceSeq: number): Promise<{ blob: Blob; count: number }> {
  let res: Response;
  try { res = await fetch(`/api/v1/pop/mt/pieces/${pieceSeq}/print`, { method: "POST", credentials: "include", cache: "no-store", headers: { "Content-Type": "application/json" }, body: "{}" }); }
  catch { throw new PopApiError(0, "network", "서버에 연결하지 못했습니다."); }
  if (!res.ok) throw await toError(res);
  return { blob: await res.blob(), count: Number(res.headers.get("X-Print-Count") ?? "0") };
}

/** 성적서 사본의 한 쪽 그림(서버가 워터마크를 넣은 PNG). 전체 쪽 수는 `X-Page-Count` */
export async function certPage(group: number, serl: number, page: number): Promise<{ url: string; pages: number }> {
  let res: Response;
  try { res = await fetch(`/api/v1/pop/attach/${group}/${serl}/pages/${page}?ctx=P03-09`, { credentials: "include", cache: "no-store" }); }
  catch { throw new PopApiError(0, "network", "서버에 연결하지 못했습니다."); }
  if (!res.ok) throw await toError(res);
  return { url: URL.createObjectURL(await res.blob()), pages: Number(res.headers.get("X-Page-Count") ?? "1") };
}

/** 라벨 PDF를 숨은 틀에 올려 인쇄 창을 연다(단말의 라벨 프린터가 기본 프린터). 인쇄가 막히면 새 탭으로 연다 */
export function printBlob(blob: Blob): void {
  const url = URL.createObjectURL(blob);
  const frame = document.createElement("iframe");
  frame.style.cssText = "position:fixed;width:0;height:0;border:0;visibility:hidden";
  frame.src = url;
  frame.onload = () => {
    try { frame.contentWindow?.focus(); frame.contentWindow?.print(); }
    catch { window.open(url, "_blank", "noopener,noreferrer"); }
    setTimeout(() => { frame.remove(); URL.revokeObjectURL(url); }, 60_000);
  };
  document.body.appendChild(frame);
}

export const fileToBase64 = (file: File): Promise<string> =>
  new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result).split(",")[1] ?? "");
    r.onerror = () => reject(new Error("사진을 읽지 못했습니다."));
    r.readAsDataURL(file);
  });

export const errMsg = (e: unknown, fallback = "처리하지 못했습니다.") => (e instanceof PopApiError ? e.message : fallback);
