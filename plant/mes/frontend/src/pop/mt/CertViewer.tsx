// 성적서 사본 보기(5.10절 [성적서 보기], 대조 창의 성적서 그림). 서버가 워터마크를 넣은 쪽 그림(PNG)만 받는다.
// 원본 파일 주소를 모르고, 인쇄·내려받기 버튼이 없다(01 7.10절 POP 쪽 보기).
import { useEffect, useState } from "react";
import { BigButton } from "../BigButton";
import { certPage, errMsg, getCert, type CertInfo } from "./mtApi";

export function CertViewer({ issueSeq, compact = false }: { issueSeq: number; compact?: boolean }) {
  const [info, setInfo] = useState<CertInfo | null>(null);
  const [fileIdx, setFileIdx] = useState(0);
  const [page, setPage] = useState(1);
  const [pages, setPages] = useState(1);
  const [src, setSrc] = useState("");
  const [err, setErr] = useState("");

  useEffect(() => {
    let alive = true;
    getCert(issueSeq).then((r) => { if (alive) setInfo(r); }).catch((e) => { if (alive) setErr(errMsg(e, "성적서 목록을 받지 못했습니다.")); });
    return () => { alive = false; };
  }, [issueSeq]);

  const file = info?.files[fileIdx];
  useEffect(() => {
    if (!info?.attach_group_seq || !file?.ready) { setSrc(""); return; }
    let alive = true;
    let made = "";
    certPage(info.attach_group_seq, file.serl, page)
      .then((r) => { if (alive) { made = r.url; setSrc(r.url); setPages(r.pages); setErr(""); } else URL.revokeObjectURL(r.url); })
      .catch((e) => { if (alive) { setSrc(""); setErr(errMsg(e, "성적서 그림을 받지 못했습니다.")); } });
    return () => { alive = false; if (made) URL.revokeObjectURL(made); };
  }, [info, file?.serl, file?.ready, page]);

  if (err && !info) return <div role="alert" className="text-red-700">{err}</div>;
  if (!info) return <div className="text-slate-500">성적서를 불러오는 중입니다.</div>;
  if (info.files.length === 0) return <div className="text-slate-500">ERP에서 받은 성적서 사본이 없습니다. 종이 성적서를 촬영해 첨부하십시오.</div>;
  return (
    <div className="flex min-h-0 flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2 text-base">
        {info.files.map((f, i) => (
          <BigButton key={f.serl} tone={i === fileIdx ? "primary" : "neutral"} className="min-h-12 px-3 text-base" onClick={() => { setFileIdx(i); setPage(1); }}>
            {f.name}{f.ready ? "" : " (가져오는 중)"}
          </BigButton>
        ))}
        {pages > 1 && (
          <span className="ml-auto flex items-center gap-2">
            <BigButton className="min-h-12 px-3" disabled={page <= 1} onClick={() => setPage(page - 1)}>이전</BigButton>
            <span>{page} / {pages}</span>
            <BigButton className="min-h-12 px-3" disabled={page >= pages} onClick={() => setPage(page + 1)}>다음</BigButton>
          </span>
        )}
      </div>
      {!file?.ready && <div className="text-amber-700">이 파일은 아직 가져오는 중이거나 가져오기에 실패했습니다.</div>}
      {err && <div role="alert" className="text-red-700">{err}</div>}
      {src && <img src={src} alt="자재 성적서" draggable={false} className={`w-full rounded border border-slate-300 object-contain ${compact ? "max-h-[48vh]" : "max-h-[70vh]"}`} />}
    </div>
  );
}
