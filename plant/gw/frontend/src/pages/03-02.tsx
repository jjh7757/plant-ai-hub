// 03-02 결재함 — 왼쪽 메뉴의 함 열한 개와 사용자 분류 묶음(03 5.2절).
import { get } from "@plant/ui";
import { useEffect, useRef, useState } from "react";
import { useNavigate, useParams, useSearchParams } from "react-router";
import { DocRows, rowPath } from "../approval/DocRows";
import type { BoxPage } from "../approval/types";
import { useFullScreen } from "../approval/useFullScreen";
import { errMsg, qs, todayStr } from "../lib/format";
import { Pager } from "../parts/Pager";
import { useGwData } from "../shell/GwData";

const BOXES = ["결재할문서", "임시저장", "회수", "진행상신", "진행승인", "진행참조열람", "완료상신", "완료승인", "완료수신", "완료반려", "완료참조열람"];
/** 일시 열의 이름(5.2절 표 "일시 열") */
const AT_LABEL: Record<string, string> = {
  결재할문서: "도착 일시", 임시저장: "저장 일시", 회수: "회수 일시", 진행상신: "상신 일시", 진행승인: "처리 일시", 진행참조열람: "상신 일시",
  완료상신: "완료 일시", 완료승인: "완료 일시", 완료수신: "전달 일시", 완료반려: "반려 일시", 완료참조열람: "완료·반려 일시",
};
const PERIODS = ["전체기간", "1주", "1개월", "3개월"];
const CUSTOM = "직접 입력";

export default function BoxList() {
  const { box = "" } = useParams();
  const [sp] = useSearchParams();
  const folder = sp.get("folder");
  const navigate = useNavigate();
  const { reloadCounts } = useGwData();
  const [size, setSize] = useState(15);
  const [page, setPage] = useState(1);
  const [periodSel, setPeriodSel] = useState("전체기간");
  const [from, setFrom] = useState("");
  const [to, setTo] = useState(todayStr());
  const [text, setText] = useState("");
  const [q, setQ] = useState("");
  const [form, setForm] = useState("");
  const [forms, setForms] = useState<{ form_seq: number; form_name: string }[]>([]);
  const [data, setData] = useState<BoxPage | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [full, toggleFull] = useFullScreen();
  const seq = useRef(0);

  // 함·묶음이 바뀌면 거르기를 처음으로 돌린다(쪽만).
  useEffect(() => { setPage(1); }, [box, folder]);
  useEffect(() => { get<{ forms: { form_seq: number; form_name: string }[] }>("ap/forms").then((r) => setForms(r.forms)).catch(() => {}); }, []);

  const period = periodSel === CUSTOM ? (from && to ? `${from}~${to}` : "") : periodSel;

  useEffect(() => {
    if (!BOXES.includes(box)) { setErr("없는 함입니다."); setData(null); return; }
    const mine = ++seq.current;
    setBusy(true);
    get<BoxPage>(`ap/boxes/${encodeURIComponent(box)}${qs({ page, size, period, q, folder, form })}`)
      .then((r) => { if (mine === seq.current) { setData(r); setErr(""); reloadCounts(); } })
      .catch((e) => { if (mine === seq.current) { setErr(errMsg(e)); setData(null); } })
      .finally(() => { if (mine === seq.current) setBusy(false); });
  }, [box, folder, page, size, period, q, form, reloadCounts]);

  function search() {
    const t = text.trim();
    if (t && t.length < 2) { setErr("검색어는 두 글자 이상 입력하십시오."); return; }
    setErr(""); setPage(1); setQ(t);
  }

  return (
    <div className="p-3" data-screen="03-02">
      <h1 className="mb-2 text-[15px] font-semibold">{data?.title ?? "결재함"}</h1>
      <div className="mb-2 flex flex-wrap items-center gap-2">
        <label className="flex items-center gap-1"><span className="sr-only">몇 개씩 보기</span>
          <select className="inp w-auto" value={size} onChange={(e) => { setSize(Number(e.target.value)); setPage(1); }}>
            {(data?.sizes ?? [15, 30, 50]).map((n) => <option key={n} value={n}>{n}개씩 보기</option>)}
          </select>
        </label>
        <label className="flex items-center gap-1"><span className="sr-only">기간</span>
          <select className="inp w-auto" value={periodSel} onChange={(e) => { setPeriodSel(e.target.value); setPage(1); }}>
            {[...PERIODS, CUSTOM].map((p) => <option key={p}>{p}</option>)}
          </select>
        </label>
        {periodSel === CUSTOM && (
          <span className="flex items-center gap-1">
            <input type="date" className="inp w-[130px]" aria-label="시작일" value={from} max={to || undefined} onChange={(e) => setFrom(e.target.value)} />~
            <input type="date" className="inp w-[130px]" aria-label="종료일" value={to} min={from || undefined} onChange={(e) => setTo(e.target.value)} />
          </span>
        )}
        <label className="flex items-center gap-1"><span className="sr-only">양식</span>
          <select className="inp w-auto" value={form} onChange={(e) => { setForm(e.target.value); setPage(1); }}>
            <option value="">모든 양식</option>
            {forms.map((f) => <option key={f.form_seq} value={f.form_seq}>{f.form_name}</option>)}
          </select>
        </label>
        <form className="flex items-center gap-1" onSubmit={(e) => { e.preventDefault(); search(); }}>
          <input className="inp w-[200px]" value={text} maxLength={100} placeholder="제목·문서번호·기안자·양식 검색" aria-label="검색" onChange={(e) => setText(e.target.value)} />
          <button className="btn" type="submit">검색</button>
          {q && <button className="btn" type="button" onClick={() => { setText(""); setQ(""); setPage(1); }}>지우기</button>}
        </form>
        <button className="btn hidden md:inline-block" aria-pressed={full} onClick={toggleFull}>{full ? "전체화면 닫기" : "전체화면"}</button>
      </div>
      {err && <div className="mb-2 text-danger" role="alert">{err}</div>}
      <div aria-busy={busy}>
        <DocRows rows={data?.items ?? []} atLabel={AT_LABEL[box] ?? "일시"} empty={busy ? "불러오는 중입니다." : "문서가 없습니다."}
          onOpen={(r) => navigate(rowPath(r))} />
      </div>
      {data && <Pager page={data.page} pageSize={data.size} total={data.total} onPage={setPage} />}
    </div>
  );
}
