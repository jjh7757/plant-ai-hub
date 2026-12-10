// 첨부 목록(파일명, 크기, 등급, `내려받기` 또는 `화면 보기`). 문서 보기·댓글·작성 화면이 쓴다.
// 대외비 이상은 내려받을 수 없고 쪽 이미지로만 본다(03 5.4절, 01 7.11절). 첨부는 문서 주소로만 나간다.
import { Modal } from "@plant/ui";
import { useEffect, useState } from "react";
import { API_BASE } from "../api";
import { errMsg } from "../lib/format";
import { Badge } from "../parts/Badge";
import { sendBlob } from "./http";
import type { Attach } from "./types";

export const fileSize = (n: number) => (n >= 1048576 ? `${(n / 1048576).toFixed(1)}MB` : n >= 1024 ? `${Math.ceil(n / 1024)}KB` : `${n}B`);
const SCREEN_ONLY = new Set(["대외비", "통제기술"]);

/** 쪽을 넘기며 보는 창. 쪽 이미지는 서버가 워터마크를 넣어 준다. */
export function PageViewer({ docId, file, group, onClose }: { docId: string; file: Attach; group?: number; onClose: () => void }) {
  const [page, setPage] = useState(1);
  const [count, setCount] = useState(1);
  const [src, setSrc] = useState<string | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => {
    let url: string | null = null;
    let live = true;
    setErr("");
    sendBlob("GET", `ap/docs/${encodeURIComponent(docId)}/files/${file.serl}?page=${page}${group ? `&group=${group}` : ""}`)
      .then(({ blob, headers }) => {
        if (!live) return;
        url = URL.createObjectURL(blob);
        setSrc(url);
        setCount(Number(headers.get("X-Page-Count")) || 1);
      })
      .catch((e) => { if (live) { setErr(errMsg(e)); setSrc(null); } });
    return () => { live = false; if (url) URL.revokeObjectURL(url); };
  }, [docId, file.serl, group, page]);
  return (
    <Modal title={`화면 보기 · ${file.file_name}`} onClose={onClose} width={800}
      footer={<>
        <button className="btn" disabled={page <= 1} onClick={() => setPage(page - 1)}>이전 쪽</button>
        <span className="self-center text-ink-2">{page} / {count}쪽</span>
        <button className="btn" disabled={page >= count} onClick={() => setPage(page + 1)}>다음 쪽</button>
        <button className="btn" onClick={onClose}>닫기</button>
      </>}>
      {err ? <div className="text-danger" role="alert">{err}</div> : src ? <img src={src} alt={`${file.file_name} ${page}쪽`} className="mx-auto max-w-full" draggable={false} /> : <div className="text-ink-2">불러오는 중입니다.</div>}
    </Modal>
  );
}

export function AttachList({ docId, items, group, onDelete, empty = "첨부 파일이 없습니다." }: {
  /** 결재 문서 ID. 임시저장에는 없다(그때는 내려받기·화면 보기를 두지 않는다). */
  docId?: string;
  items: Attach[];
  group?: number;
  /** 있으면 줄마다 지우기 단추를 둔다. ERP 사본은 지울 수 없다 */
  onDelete?: (a: Attach) => void;
  empty?: string;
}) {
  const [view, setView] = useState<Attach | null>(null);
  if (items.length === 0) return <div className="text-ink-2">{empty}</div>;
  return (
    <>
      <ul className="border border-line bg-panel">
        {items.map((a) => {
          const screenOnly = SCREEN_ONLY.has(a.sec_grade_name ?? "");
          const pending = a.fetch_status === "대기" || a.fetch_status === "받는 중";
          return (
            <li key={a.serl} className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-line-soft px-2 py-1 last:border-b-0">
              <span className="min-w-0 break-all font-semibold">{a.file_name}</span>
              <span className="text-[12px] text-ink-2">{fileSize(a.file_size)}</span>
              {a.sec_grade_name && <Badge tone={SCREEN_ONLY.has(a.sec_grade_name) ? "warn" : "neutral"}>{a.sec_grade_name}</Badge>}
              {a.src_kind_name === "ERP사본" && <Badge tone="info">ERP 사본</Badge>}
              {a.fetch_status && a.fetch_status !== "완료" && a.fetch_status !== "정상" && <Badge tone={a.fetch_status === "실패" ? "danger" : "warn"}>{a.fetch_status}</Badge>}
              <span className="ml-auto flex items-center gap-2">
                {docId && !pending && (screenOnly
                  ? <button className="btn" onClick={() => setView(a)}>화면 보기</button>
                  : <a className="btn inline-flex items-center" href={`${API_BASE}/ap/docs/${encodeURIComponent(docId)}/files/${a.serl}${group ? `?group=${group}` : ""}`} download>내려받기</a>)}
                {onDelete && a.src_kind_name !== "ERP사본" && <button className="btn btn-danger" onClick={() => onDelete(a)}>지우기</button>}
              </span>
            </li>
          );
        })}
      </ul>
      {view && docId && <PageViewer docId={docId} file={view} group={group} onClose={() => setView(null)} />}
    </>
  );
}
