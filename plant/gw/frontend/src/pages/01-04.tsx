// 01-04 조직도 (01 5.4절, 7.7절): 왼쪽에 부서 트리와 검색, 가운데에 `조직도` 또는 `사원목록` 보기. 읽기 전용이다.
// 채팅 아이콘과 휴대전화는 없다(설계서 1.2절). 그 자리에 사내전화를 보인다.
import { Modal, get, useDialogs } from "@plant/ui";
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { Avatar } from "../parts/Avatar";
import { Badge, type BadgeTone } from "../parts/Badge";
import { SEARCH_PLACEHOLDER } from "../parts/EmpSearchBox";
import { Pager } from "../parts/Pager";
import { PersonLabel } from "../parts/PersonLabel";
import { copyText, errMsg, qs } from "../lib/format";
import { buildOrgTree, findNode, visibleRows, type OrgNode, type OrgTreeNode } from "../lib/orgTree";

interface TreeResp { root_name: string; biz_units: { biz_unit_cd: string; biz_unit_name: string }[]; nodes: OrgNode[] }
interface EmpRow {
  emp_no: string; name: string; name_en: string | null; label: string; grade: string | null; duty: string | null;
  dept_cd: string | null; dept_name: string | null; work_dept_cd: string | null; work_dept_name: string | null;
  email: string | null; office_tel: string | null; is_external: boolean; work_status: string | null; badges: string[];
}
interface EmpDetail extends EmpRow {
  label_full: string; job: string | null; dept_path: string | null; work_dept: { dept_cd: string; dept_name: string } | null;
  ext_company_name: string | null; notice: string | null;
}
interface ListResp { total: number; page: number; page_size: number; rows: EmpRow[] }

const BADGE_TONE: Record<string, BadgeTone> = { 외부: "warn", 근무: "info", 휴직: "neutral" };
const Badges = ({ list }: { list: string[] }) => <>{list.map((b) => <Badge key={b} tone={BADGE_TONE[b] ?? "neutral"}>{b}</Badge>)}</>;

type View = "chart" | "list";

export default function OrgChart() {
  const { notify } = useDialogs();
  const [tree, setTree] = useState<TreeResp | null>(null);
  const [bizUnit, setBizUnit] = useState("");
  const [err, setErr] = useState("");
  const [view, setView] = useState<View>("chart");
  const [dept, setDept] = useState<string | null>(null); // null = 전사
  const [sub, setSub] = useState(true);
  const [collapsed, setCollapsed] = useState<Set<string>>(new Set());
  const [side, setSide] = useState(true); // 왼쪽 칸 펼침(접기 화살표 `<`)
  const [query, setQuery] = useState("");
  const [list, setList] = useState<ListResp | null>(null);
  const [page, setPage] = useState(1);
  const [listErr, setListErr] = useState("");
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const [detail, setDetail] = useState<string | null>(null);

  useEffect(() => {
    get<TreeResp>(`org/tree${qs({ biz_unit: bizUnit })}`).then((r) => { setTree(r); setErr(""); }).catch((e) => setErr(errMsg(e, "조직도를 받지 못했습니다.")));
  }, [bizUnit]);
  const roots = useMemo(() => buildOrgTree(tree?.nodes ?? []), [tree]);
  const rows = useMemo(() => visibleRows(roots, collapsed), [roots, collapsed]);
  const searching = query.trim().length >= 2;

  // 사원목록: 검색어가 있으면 검색 결과, 없으면 고른 부서의 표
  useEffect(() => {
    if (view !== "list" && !searching) return;
    let live = true;
    const path = searching
      ? `org/search${qs({ q: query.trim(), dept, sub, limit: 200 })}`
      : `org/members${qs({ dept, sub, page })}`;
    get<ListResp & { q?: string }>(path)
      .then((r) => { if (live) { setList(r); setListErr(""); } })
      .catch((e) => { if (live) { setList(null); setListErr(errMsg(e)); } });
    return () => { live = false; };
  }, [view, dept, sub, page, query, searching]);
  useEffect(() => { setPicked(new Set()); }, [list]);

  const pickDept = (d: string | null) => { setDept(d); setPage(1); if (view === "chart") setView("list"); };
  const toggle = (cd: string) => setCollapsed((s) => { const n = new Set(s); if (n.has(cd)) n.delete(cd); else n.add(cd); return n; });

  const copy = useCallback(async (text: string, what: string) => {
    notify((await copyText(text)) ? `${what}을(를) 복사했습니다.` : "복사하지 못했습니다.", "info");
  }, [notify]);
  const copyPicked = () => {
    const mails = (list?.rows ?? []).filter((r) => picked.has(r.emp_no) && r.email).map((r) => r.email!);
    if (!mails.length) { notify("이메일이 있는 사람을 고르십시오.", "error"); return; }
    void copy(mails.join("; "), `이메일 ${mails.length}건`);
  };

  const chartRoot = findNode(roots, dept);
  const deptName = dept ? findNode(roots, dept)?.dept_name ?? dept : tree?.root_name ?? "전사";

  return (
    <div className="flex h-full min-h-0 flex-col md:flex-row" data-screen="01-04">
      {/* 왼쪽 머리 + 트리 */}
      {side ? (
        <aside className="flex max-h-[45vh] w-full shrink-0 flex-col border-b border-line bg-panel md:max-h-none md:w-[260px] md:border-b-0 md:border-r" aria-label="부서 트리">
          <div className="space-y-2 border-b border-line-soft p-2">
            <div className="flex items-center justify-between">
              <span className="font-semibold">조직도</span>
              <button className="btn" aria-label="왼쪽 칸 접기" title="접기" onClick={() => setSide(false)}>&lt;</button>
            </div>
            <div className="flex gap-1" role="group" aria-label="보기 전환">
              <button className={`btn flex-1 ${view === "chart" ? "btn-primary" : ""}`} aria-pressed={view === "chart"} onClick={() => setView("chart")}>조직도</button>
              <button className={`btn flex-1 ${view === "list" ? "btn-primary" : ""}`} aria-pressed={view === "list"} onClick={() => setView("list")}>사원목록</button>
            </div>
            <input className="inp" placeholder={SEARCH_PLACEHOLDER} aria-label={SEARCH_PLACEHOLDER} value={query}
              onChange={(e) => { setQuery(e.target.value); setPage(1); if (e.target.value.trim().length >= 2) setView("list"); }} />
            {query.trim().length === 1 && <div className="text-[12px] text-ink-2">두 글자 이상 입력하십시오.</div>}
            {tree && tree.biz_units.length > 0 && (
              <select className="inp" aria-label="사업단위 거르기" value={bizUnit} onChange={(e) => { setBizUnit(e.target.value); setDept(null); setPage(1); }}>
                <option value="">사업단위 전체</option>
                {tree.biz_units.map((b) => <option key={b.biz_unit_cd} value={b.biz_unit_cd}>{b.biz_unit_name}</option>)}
              </select>
            )}
          </div>
          <div className="min-h-0 flex-1 overflow-auto py-1" role="tree">
            {err && <div className="p-2 text-danger" role="alert">{err}</div>}
            <button role="treeitem" aria-selected={dept === null} className={`flex w-full items-center px-2 py-[3px] text-left hover:bg-head ${dept === null ? "bg-accent-soft font-semibold text-accent" : ""}`} onClick={() => pickDept(null)}>
              {tree?.root_name ?? "전사"}
            </button>
            {rows.map(({ node, depth }) => (
              <div key={node.dept_cd} role="treeitem" aria-selected={dept === node.dept_cd} aria-expanded={node.children.length ? !collapsed.has(node.dept_cd) : undefined}
                className={`flex items-center hover:bg-head ${dept === node.dept_cd ? "bg-accent-soft font-semibold text-accent" : ""}`} style={{ paddingLeft: 8 + (depth + 1) * 12 }}>
                {node.children.length > 0
                  ? <button className="w-4 shrink-0 text-ink-2" aria-label={collapsed.has(node.dept_cd) ? "펼치기" : "접기"} onClick={() => toggle(node.dept_cd)}>{collapsed.has(node.dept_cd) ? "▸" : "▾"}</button>
                  : <span className="w-4 shrink-0" />}
                <button className="flex min-w-0 flex-1 items-center justify-between gap-1 py-[3px] pr-2 text-left" onClick={() => pickDept(node.dept_cd)}>
                  <span className="truncate">{node.dept_name}</span>
                  {node.member_count !== null && <span className="shrink-0 text-ink-2">{node.member_count}</span>}
                </button>
              </div>
            ))}
          </div>
        </aside>
      ) : (
        <div className="shrink-0 border-b border-line bg-panel p-1 md:border-b-0 md:border-r">
          <button className="btn" aria-label="왼쪽 칸 펼치기" title="펼치기" onClick={() => setSide(true)}>&gt;</button>
        </div>
      )}

      {/* 가운데 */}
      <main className="min-h-0 min-w-0 flex-1 overflow-auto p-3">
        {view === "chart" && !searching ? (
          <ChartView root={chartRoot} roots={roots} rootName={tree?.root_name ?? "전사"} onOpen={pickDept} />
        ) : (
          <div>
            <div className="mb-2 flex flex-wrap items-center gap-2">
              <span className="font-semibold">{searching ? `검색: ${query.trim()}` : deptName}</span>
              {list && <span className="text-ink-2">{list.total.toLocaleString()}명</span>}
              {!searching && (
                <label className="flex items-center gap-1"><input type="checkbox" checked={sub} onChange={(e) => { setSub(e.target.checked); setPage(1); }} />아래 부서 포함</label>
              )}
              <span className="flex-1" />
              <button className="btn" disabled={picked.size === 0} onClick={copyPicked}>선택한 사람 이메일 복사</button>
            </div>
            {listErr && <div className="mb-2 text-danger" role="alert">{listErr}</div>}
            <div className="overflow-x-auto border border-line bg-panel">
              <table className="w-full border-collapse text-left">
                <thead>
                  <tr className="bg-head">
                    <th className="w-8 border-b border-line px-2 py-[5px]">
                      <input type="checkbox" aria-label="전체 선택" checked={!!list?.rows.length && picked.size === list.rows.length}
                        onChange={(e) => setPicked(e.target.checked ? new Set((list?.rows ?? []).map((r) => r.emp_no)) : new Set())} />
                    </th>
                    <th className="border-b border-line px-2 py-[5px]">이름 직급 / 부서</th>
                    <th className="border-b border-line px-2 py-[5px]">이메일</th>
                    <th className="border-b border-line px-2 py-[5px]">사내전화</th>
                  </tr>
                </thead>
                <tbody>
                  {list && list.rows.length === 0 && <tr><td colSpan={4} className="px-2 py-6 text-center text-ink-2">찾은 사람이 없습니다.</td></tr>}
                  {!list && !listErr && <tr><td colSpan={4} className="px-2 py-6 text-center text-ink-2">불러오는 중...</td></tr>}
                  {list?.rows.map((r, i) => (
                    <tr key={`${r.emp_no}:${i}`} className="cursor-pointer border-b border-line-soft hover:bg-[#f7f8f9]" onClick={() => setDetail(r.emp_no)}>
                      <td className="px-2 py-1" onClick={(e) => e.stopPropagation()}>
                        <input type="checkbox" aria-label={`${r.label} 선택`} checked={picked.has(r.emp_no)}
                          onChange={(e) => setPicked((s) => { const n = new Set(s); if (e.target.checked) n.add(r.emp_no); else n.delete(r.emp_no); return n; })} />
                      </td>
                      <td className="px-2 py-1"><PersonLabel name={r.name} label={r.label} sub={r.dept_name} badges={<Badges list={r.badges} />} /></td>
                      <td className="px-2 py-1" onClick={(e) => e.stopPropagation()}>
                        {r.email && (
                          <span className="inline-flex items-center gap-1.5">
                            <a href={`mailto:${r.email}`} aria-label={`${r.label}에게 메일 보내기`} title="메일 보내기" className="text-ink-2 hover:text-accent">&#9993;</a>
                            <span className="break-all">{r.email}</span>
                            <button className="text-ink-2 hover:text-accent" aria-label={`${r.label} 이메일 복사`} title="이메일 복사" onClick={() => void copy(r.email!, "이메일")}>&#10064;</button>
                          </span>
                        )}
                      </td>
                      <td className="whitespace-nowrap px-2 py-1">{r.office_tel}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {!searching && list && <Pager page={list.page} pageSize={list.page_size} total={list.total} onPage={setPage} />}
          </div>
        )}
      </main>
      {detail && <EmpDetailDialog empNo={detail} onClose={() => setDetail(null)} />}
    </div>
  );
}

/** `조직도` 보기: 고른 부서부터 아래로 부서 상자를 그린다. 상자를 누르면 그 부서의 `사원목록`을 연다. */
function ChartView({ root, roots, rootName, onOpen }: { root: OrgTreeNode | null; roots: OrgTreeNode[]; rootName: string; onOpen: (dept: string) => void }) {
  const top: OrgTreeNode[] = root ? [root] : roots;
  if (top.length === 0) return <div className="text-ink-2">부서가 없습니다.</div>;
  return (
    <div className="inline-flex min-w-full flex-col items-center gap-3">
      {!root && <div className="border border-accent bg-accent-soft px-4 py-1 font-semibold text-accent">{rootName}</div>}
      <div className="flex flex-wrap items-start justify-center gap-3">
        {top.map((n) => <ChartBox key={n.dept_cd} node={n} onOpen={onOpen} />)}
      </div>
    </div>
  );
}

function ChartBox({ node, onOpen }: { node: OrgTreeNode; onOpen: (dept: string) => void }) {
  return (
    <div className="flex flex-col items-center gap-2">
      <button className="min-w-[130px] border border-line bg-panel px-3 py-2 text-center hover:border-accent hover:bg-accent-soft" onClick={() => onOpen(node.dept_cd)}
        aria-label={`${node.dept_name} 사원목록 열기`}>
        <div className="font-semibold">{node.dept_name}</div>
        <div className="text-[12px] text-ink-2">{node.head_label ?? "부서장 없음"}</div>
        <div className="text-[12px] text-ink-2">{node.member_count ?? 0}명</div>
      </button>
      {node.children.length > 0 && (
        <div className="flex flex-wrap items-start justify-center gap-3 border-t border-line pt-2">
          {node.children.map((c) => <ChartBox key={c.dept_cd} node={c} onOpen={onOpen} />)}
        </div>
      )}
    </div>
  );
}

/** 사원 상세 창: 항목은 01 5.4절 그대로. 외부직원이면 소속업체와 안내를 보인다. */
function EmpDetailDialog({ empNo, onClose }: { empNo: string; onClose: () => void }) {
  const [e, setE] = useState<EmpDetail | null>(null);
  const [err, setErr] = useState("");
  useEffect(() => { get<EmpDetail>(`org/emp/${encodeURIComponent(empNo)}`).then(setE).catch((x) => setErr(errMsg(x))); }, [empNo]);
  const row = (k: string, v: ReactNode) => v ? (
    <div className="flex gap-3 border-b border-line-soft py-1"><dt className="w-[88px] shrink-0 text-ink-2">{k}</dt><dd className="min-w-0 break-words">{v}</dd></div>
  ) : null;
  return (
    <Modal title="사원 상세" onClose={onClose} width={420} footer={<button className="btn" onClick={onClose}>닫기</button>}>
      {err && <div className="text-danger" role="alert">{err}</div>}
      {!e && !err && <div className="text-ink-2">불러오는 중...</div>}
      {e && (
        <div>
          <div className="mb-3 flex items-center gap-3">
            <Avatar name={e.name} size={44} />
            <div><div className="text-[15px] font-semibold">{e.label_full}</div>{e.badges.length > 0 && <div className="mt-1 flex gap-1"><Badges list={e.badges} /></div>}</div>
          </div>
          <dl>
            {row("영문성명", e.name_en)}
            {row("부서", e.dept_path ?? e.dept_name)}
            {row("근무부서", e.work_dept?.dept_name)}
            {row("직무", e.job)}
            {row("이메일", e.email && <a className="text-accent underline" href={`mailto:${e.email}`}>{e.email}</a>)}
            {row("사내전화", e.office_tel)}
            {row("소속업체", e.ext_company_name)}
          </dl>
          {e.notice && <div className="mt-3 border border-line-soft bg-warn-soft p-2">{e.notice}</div>}
        </div>
      )}
    </Modal>
  );
}
