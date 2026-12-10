// 06-03 계보도 (MES 06 5.3절). 화면 정의 kind = "custom", component = "TrGraph".
//  조회조건 → [조회] → `GET /api/v1/mes/tr/graph`의 마디·간선을 SVG로 직접 그린다(깊이별 열 배치, 계산은 trGraphLayout.ts).
//  마디를 누르면 오른쪽에 원본 요약과 Jump, 위에는 색인이 뒤처졌다는 경고 띠. 공장 데이터 권한·등급 가림은 서버가 해서 준 그대로 그린다.
import { ApiError, get, post, useShell, type CustomScreenProps, type Json, type JumpResponse } from "@plant/ui";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  KIND_LEGEND, TONE_COLOR, canAutoRun, condToForm, clip, collapseSiblings, groupIds, kindStyle, layout, linkPath, stateTone, unitTail, BOX_H, BOX_W,
  type GEdge, type GNode,
} from "./trGraphLayout";

interface GraphRes {
  as_of: string | null;
  center: number | null;
  nodes: GNode[];
  edges: GEdge[];
  truncated: boolean;
  message?: string | null;
  warnings: string[];
}
interface PlantRow { plant_seq: number; plant_cd?: string; plant_nm?: string }
interface Query { plant_seq: number; center_kind: string; center_key: string; direction: string; depth: number; show_records: boolean }

const FONT = "Malgun Gothic, Apple SD Gothic Neo, sans-serif";
const ZOOMS = [0.4, 0.55, 0.7, 0.85, 1, 1.25, 1.5, 2];
const msgOf = (e: unknown, fb: string) => (e instanceof ApiError ? e.message : fb);

export function TrGraph({ def, auth, apiPrefix, openCond }: CustomScreenProps) {
  const shell = useShell();
  const dflt = (name: string, fb: unknown) => def.cond?.find((f) => f.name === name)?.default ?? fb;
  const optsOf = (name: string) => def.cond?.find((f) => f.name === name)?.options ?? [];
  const kindOpts = optsOf("center_kind");
  const dirOpts = optsOf("direction");

  const [plants, setPlants] = useState<PlantRow[]>([]);
  // 06-01·06-02의 Jump [계보도]가 넘긴 조건(openCond)이 있으면 그 값으로 칸을 채우고, 처음 한 번 바로 조회한다.
  const [init] = useState(() => condToForm(openCond, { plant: "", kind: String(dflt("center_kind", "식별표")), key: "", dir: String(dflt("direction", "둘 다")), depth: Number(dflt("depth", 3)), records: dflt("show_records", true) !== false }));
  const [plant, setPlant] = useState<number | "">(init.plant);
  const [kind, setKind] = useState(init.kind);
  const [key, setKey] = useState(init.key);
  const [dir, setDir] = useState(init.dir);
  const [depth, setDepth] = useState(init.depth);
  const [records, setRecords] = useState(init.records);
  const autoRan = useRef(false);

  const [res, setRes] = useState<GraphRes | null>(null);
  const [asked, setAsked] = useState<Query | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const [selected, setSelected] = useState<number | null>(null);
  const [expanded, setExpanded] = useState<Set<string>>(new Set());
  const [expandAll, setExpandAll] = useState(false);
  const [zoom, setZoom] = useState(1);
  const svgRef = useRef<SVGSVGElement>(null);

  // 공장 목록(읽기 공장만 온다). 하나뿐이면 바로 고른다.
  useEffect(() => {
    let live = true;
    get<{ rows: PlantRow[] }>(`sy/codehelp/plant?q=&program_id=${encodeURIComponent(def.program_id)}`)
      .then((r) => { if (!live) return; setPlants(r.rows); setPlant((p) => (p === "" && r.rows.length ? r.rows[0]!.plant_seq : p)); })
      .catch((e) => live && setErr(msgOf(e, "공장 목록을 받지 못했습니다.")));
    return () => { live = false; };
  }, [def.program_id]);

  const runWith = useCallback(async (f: { plant: number | ""; kind: string; key: string; dir: string; depth: number; records: boolean }) => {
    if (f.plant === "") { setErr("공장을 고르십시오."); return; }
    if (!f.key.trim()) { setErr("중심 마디 값을 넣으십시오."); return; }
    const q: Query = { plant_seq: f.plant, center_kind: f.kind, center_key: f.key.trim(), direction: f.dir, depth: f.depth, show_records: f.records };
    setBusy(true); setErr("");
    try {
      const p = new URLSearchParams({ plant_seq: String(q.plant_seq), kind: q.center_kind, key: q.center_key, dir: q.direction, depth: String(q.depth), records: String(q.show_records) });
      const r = await get<GraphRes>(`/api/v1/mes/tr/graph?${p.toString()}`);
      setRes(r); setAsked(q); setSelected(null); setExpanded(new Set()); setExpandAll(false); setZoom(1);
    } catch (e) { setErr(msgOf(e, "계보도를 받지 못했습니다.")); }
    finally { setBusy(false); }
  }, []);
  const run = useCallback(() => runWith({ plant, kind, key, dir, depth, records }), [runWith, plant, kind, key, dir, depth, records]);

  // Jump로 열렸으면 공장 목록이 오는 대로(조건에 공장이 있으면 바로) 한 번만 자동 조회
  useEffect(() => {
    if (autoRan.current || openCond === undefined) return;
    const f = { ...init, plant: init.plant === "" && plants.length ? plants[0]!.plant_seq : init.plant };
    if (!canAutoRun(f)) return;
    autoRan.current = true;
    setPlant(f.plant);
    void runWith(f);
  }, [openCond, init, plants, runWith]);

  const shown = useMemo(() => (res ? collapseSiblings(res.nodes, res.edges, expanded, expandAll) : { nodes: [], edges: [] }), [res, expanded, expandAll]);
  const lay = useMemo(() => layout(shown.nodes, shown.edges), [shown]);
  const hasGroups = useMemo(() => (res ? groupIds(res.nodes, res.edges).length > 0 : false), [res]);
  const sel = useMemo(() => shown.nodes.find((n) => n.node_seq === selected) ?? null, [shown, selected]);

  const toggleGroup = (id: string) => setExpanded((s) => { const n = new Set(s); if (n.has(id)) n.delete(id); else n.add(id); return n; });
  const onBox = (n: GNode) => { if (n.group) toggleGroup(n.group.id); else setSelected(n.node_seq); };

  async function jump(id: string, row: Json) {
    setErr("");
    try {
      const j = await post<JumpResponse>(`${apiPrefix}/jump/${id}`, { rows: [row] });
      shell.openScreen(j.key ? { programId: j.program_id, key: j.key } : j.init ? { programId: j.program_id, init: j.init } : { programId: j.program_id, cond: j.cond ?? {} });
    } catch (e) { setErr(msgOf(e, "화면을 열지 못했습니다.")); }
  }
  const hasJump = (id: string) => !!def.jumps?.some((j) => j.id === id);

  // PNG 저장: 지금 그림을 그대로 캔버스에 옮겨 내려받는다(확대 배율과 무관하게 전체 그림, 2배 해상도).
  async function savePng() {
    const svg = svgRef.current;
    if (!svg) return;
    try {
      const clone = svg.cloneNode(true) as SVGSVGElement;
      clone.setAttribute("xmlns", "http://www.w3.org/2000/svg");
      clone.setAttribute("width", String(lay.width));
      clone.setAttribute("height", String(lay.height));
      const url = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(new XMLSerializer().serializeToString(clone))}`;
      const img = new Image();
      await new Promise<void>((ok, bad) => { img.onload = () => ok(); img.onerror = () => bad(new Error("img")); img.src = url; });
      const canvas = document.createElement("canvas");
      canvas.width = lay.width * 2; canvas.height = lay.height * 2;
      const c = canvas.getContext("2d")!;
      c.fillStyle = "#ffffff"; c.fillRect(0, 0, canvas.width, canvas.height);
      c.drawImage(img, 0, 0, canvas.width, canvas.height);
      const blob = await new Promise<Blob | null>((ok) => canvas.toBlob(ok, "image/png"));
      if (!blob) throw new Error("blob");
      const a = document.createElement("a");
      a.href = URL.createObjectURL(blob);
      a.download = `계보도_${asked?.center_key ?? "그림"}.png`;
      a.click();
      setTimeout(() => URL.revokeObjectURL(a.href), 1000);
    } catch { setErr("그림을 파일로 저장하지 못했습니다."); }
  }

  const summary = !res ? "" : res.center === null ? "색인에서 찾지 못했습니다." : `마디 ${res.nodes.length}개 · 간선 ${res.edges.length}개${res.truncated ? " · 줄였습니다" : ""}`;
  const warns = res ? [...(res.message ? [res.message] : []), ...res.warnings] : [];

  return (
    <div className="flex h-full min-h-0 flex-col gap-1.5 overflow-hidden p-2">
      <div className="flex shrink-0 flex-wrap items-center gap-1" role="toolbar" aria-label="버튼 줄">
        <button className="btn btn-primary" disabled={busy} onClick={() => void run()}>조회</button>
        <button className="btn" disabled={!hasGroups} onClick={() => setExpandAll(true)}>모두 펼치기</button>
        <button className="btn" disabled={!hasGroups} onClick={() => { setExpandAll(false); setExpanded(new Set()); }}>접기</button>
        <span className="btn-sep" />
        <button className="btn" disabled={!sel || !!sel.group || !hasJump("to_forward")} onClick={() => sel && void jump("to_forward", sel as unknown as Json)}>이 마디에서 정추적</button>
        <button className="btn" disabled={!sel || !!sel.group || !hasJump("to_backward")} onClick={() => sel && void jump("to_backward", sel as unknown as Json)}>이 마디에서 역추적</button>
        <span className="btn-sep" />
        <button className="btn" disabled={!res || !res.nodes.length || !auth.can_print} onClick={() => void savePng()} title={auth.can_print ? "" : "출력 권한이 없습니다."}>그림 저장</button>
        <button className="btn" disabled={!asked || !hasJump("to_print")} onClick={() => asked && void jump("to_print", asked as unknown as Json)}>출력</button>
        <span className="btn-sep" />
        <span className="text-ink-2">확대</span>
        <button className="btn" onClick={() => setZoom((z) => ZOOMS[Math.max(0, ZOOMS.findIndex((v) => v >= z) - 1)] ?? z)} aria-label="축소">−</button>
        <button className="btn" onClick={() => setZoom(1)} aria-label="원래 크기">{Math.round(zoom * 100)}%</button>
        <button className="btn" onClick={() => setZoom((z) => ZOOMS.find((v) => v > z) ?? z)} aria-label="확대">+</button>
      </div>

      <div className="panel flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1 p-2">
        <label className="flex items-center gap-1.5"><span className="lbl req">공장</span>
          <select className="inp" value={plant} onChange={(e) => setPlant(e.target.value === "" ? "" : Number(e.target.value))} aria-label="공장">
            {plants.length === 0 && <option value="">(없음)</option>}
            {plants.map((p) => <option key={p.plant_seq} value={p.plant_seq}>{p.plant_nm ?? p.plant_cd ?? p.plant_seq}</option>)}
          </select>
        </label>
        <label className="flex items-center gap-1.5"><span className="lbl req">중심 마디 구분</span>
          <select className="inp" value={kind} onChange={(e) => setKind(e.target.value)} aria-label="중심 마디 구분">
            {kindOpts.map((o) => <option key={String(o.value)} value={String(o.value)}>{o.label}</option>)}
          </select>
        </label>
        <label className="flex items-center gap-1.5"><span className="lbl req">값</span>
          <input className="inp" style={{ width: 200 }} value={key} onChange={(e) => setKey(e.target.value)} onKeyDown={(e) => { if (e.key === "Enter") void run(); }} aria-label="중심 마디 값" />
        </label>
        <label className="flex items-center gap-1.5"><span className="lbl">방향</span>
          <select className="inp" value={dir} onChange={(e) => setDir(e.target.value)} aria-label="방향">
            {dirOpts.map((o) => <option key={String(o.value)} value={String(o.value)}>{o.label}</option>)}
          </select>
        </label>
        <label className="flex items-center gap-1.5"><span className="lbl">깊이</span>
          <input className="inp num" type="number" min={1} style={{ width: 56 }} value={depth} onChange={(e) => setDepth(Math.max(1, Number(e.target.value) || 1))} aria-label="깊이" />
        </label>
        <label className="flex items-center gap-1.5"><input type="checkbox" checked={records} onChange={(e) => setRecords(e.target.checked)} /><span className="lbl">기록 간선 보이기</span></label>
      </div>

      {err && <div role="alert" className="shrink-0 border border-danger bg-danger-soft px-2 py-1 text-danger">{err}</div>}
      {warns.map((w) => <div key={w} role="status" className="shrink-0 border border-line bg-warn-soft px-2 py-1">{w}</div>)}
      {res && <div className="shrink-0 text-ink-2">색인 기준 시각 {res.as_of ?? "—"}{summary ? ` · ${summary}` : ""}</div>}

      <div className="flex min-h-0 flex-1 gap-2">
        <div className="sheet-scroll min-w-0 flex-1" aria-label="계보도 그림">
          {!res && <div className="p-4 text-ink-2">조회조건을 넣고 [조회]를 누르십시오.</div>}
          {res && res.center !== null && (
            <svg ref={svgRef} role="img" aria-label="계보도" viewBox={`0 0 ${lay.width} ${lay.height}`} width={lay.width * zoom} height={lay.height * zoom} fontFamily={FONT}>
              <rect x={0} y={0} width={lay.width} height={lay.height} fill="#ffffff" />
              {lay.columns.length > 0 && lay.links.map((l) => {
                const rec = l.edge.class === "기록";
                const void_ = !!l.edge.is_void;
                const mx = (l.x1 + l.x2) / 2 + (l.loop ? 36 : 0);
                return (
                  <g key={l.edge_seq}>
                    <path d={linkPath(l)} fill="none" stroke={void_ ? "#b6bbc1" : rec ? "#2c5f8e" : "#3a4047"} strokeWidth={1.4} strokeDasharray={rec ? "5 4" : undefined} opacity={void_ ? 0.8 : 1}>
                      <title>{`${l.edge.kind ?? ""}${l.edge.class ? ` (${l.edge.class})` : ""}${l.edge.repair_rev ? ` 보수 ${l.edge.repair_rev}차` : ""}${l.edge.attr ? ` ${l.edge.attr}` : ""}${void_ ? " · 무효" : ""}`}</title>
                    </path>
                    {!!l.edge.repair_rev && (
                      <g transform={`translate(${mx},${(l.y1 + l.y2) / 2})`}>
                        <rect x={-13} y={-8} width={26} height={16} rx={8} fill="#fff6dd" stroke="#b7791f" />
                        <text textAnchor="middle" y={4} fontSize={10} fill="#8a5a00">R{l.edge.repair_rev}</text>
                      </g>
                    )}
                  </g>
                );
              })}
              {lay.boxes.map((b) => {
                const n = b.node;
                const ks = kindStyle(n.kind);
                const tone = TONE_COLOR[stateTone(n.state)];
                const isSel = n.node_seq === selected;
                const isCenter = n.node_seq === res.center;
                const tail = unitTail(n.unit_no);
                return (
                  <g key={n.node_seq} transform={`translate(${b.x},${b.y})`} style={{ cursor: "pointer" }} opacity={n.is_void ? 0.55 : 1} onClick={() => onBox(n)}>
                    <title>{n.group ? `${n.label} — 누르면 펼칩니다` : `${n.kind ?? ""} ${n.key}${n.state ? ` · ${n.state}` : ""}`}</title>
                    {n.group && <rect x={4} y={4} width={BOX_W} height={BOX_H} rx={ks.pill ? BOX_H / 2 : 4} fill="#e4e6e9" stroke="#8a9099" />}
                    <rect width={BOX_W} height={BOX_H} rx={ks.pill ? BOX_H / 2 : 4} fill={isCenter ? "#e6eef6" : "#ffffff"} stroke={n.group ? "#5b6168" : tone.stroke} strokeWidth={isSel ? 3.5 : 1.6} strokeDasharray={n.is_void ? "4 3" : undefined} />
                    <circle cx={22} cy={BOX_H / 2} r={13} fill={ks.fill} />
                    <text x={22} y={BOX_H / 2 + 4.5} textAnchor="middle" fontSize={13} fontWeight={700} fill="#ffffff">{ks.icon}</text>
                    {n.group ? (
                      <>
                        <text x={42} y={23} fontSize={13} fontWeight={700} fill="#1f2328">{n.label}</text>
                        <text x={42} y={40} fontSize={10.5} fill="#5b6168">눌러서 펼치기</text>
                      </>
                    ) : (
                      <>
                        <text x={42} y={22} fontSize={12} fontWeight={700} fill="#1f2328">{clip(n.key, 17)}</text>
                        <text x={42} y={40} fontSize={11} fill={tone.text}>{clip(`${n.state ?? ""}${tail ? `${n.state ? " · " : ""}…${tail}` : ""}`, 19)}</text>
                      </>
                    )}
                  </g>
                );
              })}
            </svg>
          )}
          {res && res.center === null && <div className="p-4 text-ink-2">색인에서 찾지 못했습니다. 종류와 값을 확인하거나 계보 색인이 만들어졌는지 확인하십시오.</div>}
        </div>

        <aside className="panel flex w-72 shrink-0 flex-col gap-2 overflow-auto p-2" aria-label="마디 정보">
          <div className="font-semibold">마디 정보</div>
          {!sel && <div className="text-ink-2">그림의 마디를 누르면 원본 요약과 원본 화면 이동이 여기에 보입니다.</div>}
          {sel && !sel.group && (
            <>
              <dl className="grid grid-cols-[72px_1fr] gap-x-2 gap-y-1">
                <dt className="lbl">종류</dt><dd>{sel.kind}</dd>
                <dt className="lbl">번호</dt><dd className="break-all">{sel.key}</dd>
                {sel.label && sel.label !== sel.key && (<><dt className="lbl">표시</dt><dd className="break-all">{sel.label}</dd></>)}
                <dt className="lbl">상태</dt><dd style={{ color: TONE_COLOR[stateTone(sel.state)].text }}>{sel.state ?? "—"}{sel.is_void ? " (무효)" : ""}</dd>
                <dt className="lbl">프로젝트</dt><dd>{sel.pjt_no ?? "—"}</dd>
                <dt className="lbl">호기</dt><dd>{sel.unit_no ?? "—"}</dd>
                <dt className="lbl">구분</dt><dd>{sel.side ?? "—"}{sel.depth ? ` (깊이 ${sel.depth})` : ""}</dd>
              </dl>
              <div className="flex flex-col gap-1">
                {hasJump("to_source") && <button className="btn" onClick={() => void jump("to_source", sel as unknown as Json)}>원본 화면</button>}
                {hasJump("to_forward") && <button className="btn" onClick={() => void jump("to_forward", sel as unknown as Json)}>이 마디에서 정추적</button>}
                {hasJump("to_backward") && <button className="btn" onClick={() => void jump("to_backward", sel as unknown as Json)}>이 마디에서 역추적</button>}
              </div>
            </>
          )}
          <div className="mt-auto border-t border-line-soft pt-2">
            <div className="lbl mb-1">범례</div>
            <ul className="grid grid-cols-2 gap-x-2 gap-y-0.5 text-[11px]">
              {KIND_LEGEND.map((k) => (
                <li key={k.kind} className="flex items-center gap-1">
                  <span className="inline-flex h-4 w-4 items-center justify-center text-[10px] font-bold text-white" style={{ background: k.fill, borderRadius: k.pill ? 8 : 2 }}>{k.icon}</span>{k.kind}
                </li>
              ))}
            </ul>
            <div className="mt-1 space-y-0.5 text-[11px] text-ink-2">
              <div>실선 = 계보 간선, 점선 = 기록 간선, 회색 = 무효 간선</div>
              <div><span style={{ color: TONE_COLOR.bad.text }}>빨강</span> 불합격·미결·불일치 / <span style={{ color: TONE_COLOR.warn.text }}>노랑</span> 검사대기·미판정 / <span style={{ color: TONE_COLOR.ok.text }}>초록</span> 합격·완성·종결</div>
              <div>상자 끝의 …NN = 호기 끝 두 자리, R2 = 보수 2차</div>
            </div>
          </div>
        </aside>
      </div>
    </div>
  );
}
