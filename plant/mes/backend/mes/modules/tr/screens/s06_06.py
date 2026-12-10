"""06-06 계보색인관리 (MES 06 5.6절, 7.2·7.3절, 8.1·8.2절) — 조회·처리 화면. 색인이 원본을 얼마나 따라가는지(원천 상태)와 실행 기록·차이·통계를 보고,
[재색인]·[차이 다시 확인]·[무시]를 한다. 색인 행을 고치는 화면은 없다(색인은 원본에서 다시 만들 뿐이다).

- 탭 `sources`(원천 상태: 표·담당 문서·워터마크·마지막 실행·마지막 처리 행 수·지연 분. 15분을 넘으면 노랑, 60분이면 빨강), `runs`(`tr_index_run`), `diffs`(`tr_diff`), `stats`(마디·간선 수).
- [재색인]: 기능 `TR.REINDEX`(시스템관리자·품질책임자). 범위 `호기`·`프로젝트`는 값★, `전체`는 시스템관리자만이고 업무 시간(평일 08:00~18:00)이면 메시지로 알린다.
  호기 하나씩 한 저장점에서 한다. [차이 다시 확인]: 열린 차이를 원본과 다시 비교해 맞으면 `해소`. [무시](사유★): 원본이 맞고 색인 규칙상 표현하지 않는 차이만.
- 데이터 권한(8.3절): 공장은 읽기 공장(재색인·차이 쓰기는 쓰기 공장). 실행 기록은 공장 칸이 없어 모두 보이고, 차이는 그 공장의 호기만 보인다.
"""

from __future__ import annotations

from datetime import date, datetime, time, timedelta

from sqlalchemy import func, select

from plant_common import clock
from plant_common.errors import Forbidden, Invalid
from plant_common.screen import Action, F, Head, Jump, Screen, ScreenContext, Sheet, Tab, screen

from ...md.screens._common import need_write_plant
from ...sy.admin_services import user_names
from ...sy.services import code, code_name, data_scope, group_members, is_super
from ...wo.models import WoPlan
from .. import index_services as ix
from ..models import TrDiff, TrEdge, TrIndexRun, TrNode, TrSyncState
from ._common import need_read_plant, plant_cond

PID = "06-06"
FUNC = "TR.REINDEX"
YELLOW, RED = 15, 60  # 5.6절 탭 [원천 상태]
SRC_COLS = [
    F("src_table", "원천 테이블", readonly=True, width=130), F("owner_doc", "담당 문서", readonly=True, width=60),
    F("last_updated_at", "워터마크(updated_at)", "datetime", readonly=True, width=140), F("last_run_at", "마지막 실행", "datetime", readonly=True, width=140),
    F("last_rows", "마지막 처리 행 수", "int", readonly=True, width=90), F("lag_min", "지연(분)", "int", readonly=True, width=65), F("lag_level", "지연 표시", readonly=True, width=60),
]
RUN_COLS = [
    F("run_seq", "실행", "int", hidden=True), F("started_at", "실행일시", "datetime", readonly=True, width=140), F("run_kind", "구분", "code", major="6504", readonly=True, width=70),
    F("scope_text", "범위", readonly=True, width=140), F("result", "결과", "code", major="1519", readonly=True, width=55),
    F("node_upserts", "마디 반영", "int", readonly=True, width=65), F("edge_upserts", "간선 반영", "int", readonly=True, width=65),
    F("edge_voids", "무효 간선", "int", readonly=True, width=65), F("diff_found", "찾은 차이", "int", readonly=True, width=65),
    F("diff_resolved", "해소", "int", readonly=True, width=45), F("took_sec", "걸린 시간(초)", "int", readonly=True, width=80),
    F("run_by_nm", "실행한 사람", readonly=True, width=80), F("message", "내용", readonly=True, width=240),
]
DIFF_COLS = [
    F("diff_seq", "차이", "int", hidden=True), F("found_at", "발견일시", "datetime", readonly=True, width=140), F("diff_kind", "구분", "code", major="6505", readonly=True, width=70),
    F("src_table", "원천 테이블", readonly=True, width=110), F("src_seq", "행 키", "int", readonly=True, width=70), F("unit_no", "호기", readonly=True, width=130),
    F("detail", "내용(원본 → 색인)", readonly=True, width=360), F("status", "상태", "code", major="6506", readonly=True, width=55),
    F("resolved_run_seq", "해소한 실행", "int", readonly=True, width=80), F("ignore_reason", "무시 사유", readonly=True, width=160),
]
STAT_COLS = [F("group", "구분", readonly=True, width=80), F("name", "종류·호기", readonly=True, width=160), F("valid_cnt", "유효", "int", readonly=True, width=70),
             F("void_cnt", "무효", "int", readonly=True, width=70)]


def _lag_level(m: int | None) -> str:
    return "정상" if not m or m < YELLOW else ("노랑" if m < RED else "빨강")


@screen(PID)
class IndexAdminScreen(Screen):
    module = "tr"
    name = "계보색인관리"
    kind = "처리"
    buttons = ["query", "excel"]
    actions = [
        Action(id="reindex", label="재색인", scope="none", action_cd=FUNC, ask="원본에서 색인을 다시 만듭니다. 호기 하나씩 처리합니다.",
               params=[F("scope_kind", "범위", "select", required=True, options=[{"value": "호기", "label": "호기"}, {"value": "프로젝트", "label": "프로젝트"},
                                                                                 {"value": "전체", "label": "전체"}]),
                       F("scope_key", "호기·프로젝트번호"), F("plant_seq", "공장", "int", hidden=True)]),
        Action(id="recheck", label="차이 다시 확인", scope="rows", action_cd=FUNC),
        Action(id="ignore", label="무시", scope="rows", action_cd=FUNC, params=[F("reason", "사유", required=True)]),
    ]
    jumps = [Jump(id="to_monitor", label="작업처리결과모니터링", target="01-31", **{"from": "runs"})]
    cond = [
        plant_cond(),
        F("run_from", "실행일(부터)", "date"), F("run_to", "실행일(까지)", "date"),
        F("run_kind", "실행구분", "code", major="6504"), F("result", "결과", "code", major="1519"),
        F("diff_status", "차이 상태", "code", major="6506"), F("unit_no", "호기"),
    ]
    head = Head(key=["head_key"], fields=[F("head_key", "키", hidden=True), F("as_of", "색인 기준 시각", "datetime", readonly=True),
                                          F("open_diffs", "열린 차이", "int", readonly=True), F("summary", "요약", readonly=True)])
    tabs = [Tab(id="t_src", label="원천 상태", blocks=["sources"]), Tab(id="t_run", label="실행 기록", blocks=["runs"]), Tab(id="t_diff", label="차이", blocks=["diffs"]),
            Tab(id="t_stat", label="통계", blocks=["stats"])]
    sheets = [
        Sheet(id="sources", label="원천 상태", key=["src_table"], columns=SRC_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="runs", label="실행 기록", key=["run_seq"], columns=RUN_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="diffs", label="차이", key=["diff_seq"], columns=DIFF_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="stats", label="통계", key=["group", "name"], columns=STAT_COLS, editable=False, row_add=False, row_delete=False),
    ]

    # ---------------------------------------------------------------- 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        need_read_plant(ctx, cond.get("plant_seq"))
        plant = cond["plant_seq"]
        states = {st.src_table: st for st in s.scalars(select(TrSyncState))}
        now = clock.now()  # 지연은 지금 기준(마지막 성공 이후 시간을 포함, 7.2절 7번)
        sources = []
        for sp in ix.SPECS:
            st = states.get(sp.table)
            sources.append({"src_table": sp.table, "owner_doc": sp.owner, "last_updated_at": st.last_updated_at if st else None,
                            "last_run_at": st.last_run_at if st else None, "last_rows": st.last_rows if st else None,
                            "lag_min": ix.source_lag(st, now) if st else None, "lag_level": _lag_level(ix.source_lag(st, now)) if st else "미실행"})
        runs = self._runs(ctx, cond)
        diffs = self._diffs(ctx, cond, plant)
        open_cd = code("6506", "열림", session=s)
        open_n = sum(1 for d in diffs if d["status"] == open_cd)
        as_of = ix.index_as_of(s)
        worst = max((x["lag_min"] or 0 for x in sources), default=0)
        head = {"head_key": "1", "as_of": as_of, "open_diffs": open_n,
                "summary": f"원천 {len(sources)}개 · 가장 큰 지연 {worst}분({_lag_level(worst)})" + ("" if as_of else " · 아직 증분이 돌지 않았습니다. [재색인]으로 만드십시오.")}
        return {"head": head, "sheets": {"sources": {"rows": sources}, "runs": {"rows": runs}, "diffs": {"rows": diffs}, "stats": {"rows": self._stats(s, plant)}}}

    def _runs(self, ctx: ScreenContext, cond: dict) -> list[dict]:
        s = ctx.session
        q = select(TrIndexRun)
        lo = cond.get("run_from") or (clock.today() - timedelta(days=30))
        q = q.where(TrIndexRun.started_at >= datetime.combine(lo, time(0, 0)))
        if cond.get("run_to"):
            q = q.where(TrIndexRun.started_at < datetime.combine(cond["run_to"] + timedelta(days=1), time(0, 0)))
        for k in ("run_kind", "result"):
            if cond.get(k):
                q = q.where(getattr(TrIndexRun, k) == cond[k])
        if cond.get("unit_no"):
            q = q.where(TrIndexRun.scope_key == cond["unit_no"])
        rows = list(s.scalars(q.order_by(TrIndexRun.run_seq.desc()).limit(500)))
        names = user_names(s, {r.run_by for r in rows})
        return [{"run_seq": r.run_seq, "started_at": r.started_at, "run_kind": r.run_kind,
                 "scope_text": r.scope_kind + (f" {r.scope_key}" if r.scope_key else ""), "result": r.result, "node_upserts": r.node_upserts,
                 "edge_upserts": r.edge_upserts, "edge_voids": r.edge_voids, "diff_found": r.diff_found, "diff_resolved": r.diff_resolved,
                 "took_sec": int((r.ended_at - r.started_at).total_seconds()) if r.ended_at else None, "run_by_nm": names.get(r.run_by) or "SYSTEM",
                 "message": r.message} for r in rows]

    def _plant_units(self, s, plant: int) -> set[str]:
        return {u for (u,) in s.execute(select(WoPlan.unit_no).where(WoPlan.plant_seq == plant, WoPlan.unit_no.is_not(None)).distinct())}

    def _diffs(self, ctx: ScreenContext, cond: dict, plant: int) -> list[dict]:
        s = ctx.session
        q = select(TrDiff)
        if cond.get("diff_status"):
            q = q.where(TrDiff.status == cond["diff_status"])
        if cond.get("unit_no"):
            q = q.where(TrDiff.unit_no == cond["unit_no"])
        lo = cond.get("run_from")
        if lo:
            q = q.where(TrDiff.found_at >= datetime.combine(lo, time(0, 0)))
        if cond.get("run_to"):
            q = q.where(TrDiff.found_at < datetime.combine(cond["run_to"] + timedelta(days=1), time(0, 0)))
        units = self._plant_units(s, plant)
        out = []
        for d in s.scalars(q.order_by(TrDiff.diff_seq.desc()).limit(1000)):
            if d.unit_no is not None and d.unit_no not in units:
                continue  # 다른 공장의 호기
            out.append({k.key: getattr(d, k.key) for k in d.__mapper__.column_attrs})
        return out

    def _stats(self, s, plant: int) -> list[dict]:
        out: list[dict] = []
        for kind_cd in s.scalars(select(TrNode.node_kind).where(TrNode.plant_seq == plant).distinct().order_by(TrNode.node_kind)):
            v = int(s.scalar(select(func.count()).select_from(TrNode).where(TrNode.plant_seq == plant, TrNode.node_kind == kind_cd, TrNode.is_void == False)) or 0)  # noqa: E712
            x = int(s.scalar(select(func.count()).select_from(TrNode).where(TrNode.plant_seq == plant, TrNode.node_kind == kind_cd, TrNode.is_void == True)) or 0)  # noqa: E712
            out.append({"group": "마디", "name": code_name(kind_cd, session=s), "valid_cnt": v, "void_cnt": x})
        mine = select(TrNode.node_seq).where(TrNode.plant_seq == plant)
        for kind_cd in s.scalars(select(TrEdge.edge_kind).where(TrEdge.from_node.in_(mine)).distinct().order_by(TrEdge.edge_kind)):
            base = select(func.count()).select_from(TrEdge).where(TrEdge.from_node.in_(mine), TrEdge.edge_kind == kind_cd)
            out.append({"group": "간선", "name": code_name(kind_cd, session=s), "valid_cnt": int(s.scalar(base.where(TrEdge.is_void == False)) or 0),  # noqa: E712
                        "void_cnt": int(s.scalar(base.where(TrEdge.is_void == True)) or 0)})  # noqa: E712
        for unit, n in s.execute(select(TrNode.unit_no, func.count()).where(TrNode.plant_seq == plant, TrNode.unit_no.is_not(None), TrNode.is_void == False)  # noqa: E712
                                 .group_by(TrNode.unit_no).order_by(TrNode.unit_no)):
            out.append({"group": "호기", "name": unit, "valid_cnt": int(n), "void_cnt": 0})
        return out

    # ---------------------------------------------------------------- 버튼
    def action_reindex(self, ctx: ScreenContext, key, rows, params: dict) -> dict:
        s = ctx.session
        kind, key_v = params.get("scope_kind"), (params.get("scope_key") or "").strip()
        plant = params.get("plant_seq")
        if kind == "전체":
            if not (is_super(ctx.user) or ctx.user.user_seq in group_members("SYSADMIN", session=s)):
                raise Forbidden("범위 `전체` 재색인은 시스템관리자만 할 수 있습니다.")
        else:
            if not key_v:
                raise Invalid(f"{kind} 번호를 넣으십시오.")
        if plant is None and kind != "전체":
            raise Invalid("공장을 고르십시오.")
        if plant is not None:
            need_write_plant(ctx, plant, "재색인")
        try:
            r = ix.reindex(s, kind, key_v or None, plant_seq=plant if kind != "전체" else None, run_by=ctx.user.user_seq)
        except ValueError as e:  # 없는 호기·프로젝트, 알 수 없는 범위
            raise Invalid(str(e)) from e
        now = clock.now()
        busy = now.weekday() < 5 and time(8, 0) <= now.time() < time(18, 0)
        msg = f"{kind}{' ' + key_v if key_v else ''} 재색인을 마쳤습니다(마디 {r['nodes']}, 간선 {r['edges']})."
        if r.get("warnings"):
            msg += " 주의: " + "; ".join(r["warnings"])
        if kind == "전체" and busy:
            msg += " 업무 시간 안에 전체 재색인을 했습니다. 그동안 추적 화면의 결과가 달라 보였을 수 있습니다."
        return {"message": msg, "result": {"run_seq": r["run_seq"], "nodes": r["nodes"], "edges": r["edges"]}}

    def _open_diffs(self, ctx: ScreenContext, rows: list[dict]) -> list[TrDiff]:
        seqs = [int(r["diff_seq"]) for r in rows if r.get("diff_seq")]
        if not seqs:
            raise Invalid("차이 탭에서 행을 먼저 고르십시오.")
        s = ctx.session
        ds = list(s.scalars(select(TrDiff).where(TrDiff.diff_seq.in_(seqs))))
        write = set(data_scope(ctx.user, "공장", session=s)["write"])
        for d in ds:  # 차이의 공장이 쓰기 공장이어야 한다. 호기 칸이 없는 차이(원본 행·간선만 가리키는 것)도 마디·간선·원본 행에서 공장을 찾아 본다
            plants = self._diff_plants(s, d)
            if not plants:
                if is_super(ctx.user):
                    continue
                raise Forbidden("이 차이의 공장을 알 수 없어 고칠 수 없습니다(시스템관리자에게 요청하십시오).")
            if not (plants & write):
                raise Forbidden("이 차이가 있는 공장을 고칠 데이터 권한이 없습니다.")
        return ds

    @staticmethod
    def _diff_plants(s, d: TrDiff) -> set[int]:
        """차이의 공장: 마디·간선의 공장 → 원천 행의 공장 → 호기의 공장 순으로 찾는다."""
        if d.node_seq:
            n = s.get(TrNode, d.node_seq)
            if n is not None:
                return {n.plant_seq}
        if d.edge_seq:
            e = s.get(TrEdge, d.edge_seq)
            n = s.get(TrNode, e.from_node) if e is not None else None
            if n is not None:
                return {n.plant_seq}
        sp = ix.SPEC_BY.get(d.src_table or "")
        if sp is not None and d.src_seq and hasattr(sp.model, "plant_seq"):
            pl = s.scalars(select(sp.model.plant_seq).where(getattr(sp.model, sp.key) == d.src_seq)).first()
            if pl is not None:
                return {pl}
        if d.unit_no:
            return {p for (p,) in s.execute(select(WoPlan.plant_seq).where(WoPlan.unit_no == d.unit_no).distinct())}
        return set()

    def action_recheck(self, ctx: ScreenContext, key, rows, params) -> dict:
        ds = self._open_diffs(ctx, rows)
        r = ix.recheck_diffs(ctx.session, ds)
        return {"message": f"차이 {r['checked']}건을 다시 확인했습니다(해소 {r['resolved']}, 남음 {r['still']}).", "result": r}

    def action_ignore(self, ctx: ScreenContext, key, rows, params: dict) -> dict:
        reason = (params.get("reason") or "").strip()
        if not reason:
            raise Invalid("무시 사유를 적으십시오.")
        ds = [d for d in self._open_diffs(ctx, rows) if d.status == code("6506", "열림", session=ctx.session)]
        if not ds:
            raise Invalid("열린 차이를 고르십시오.")
        ign = code("6506", "무시", session=ctx.session)
        for d in ds:
            d.status, d.ignore_reason, d.ignored_by = ign, reason[:200], ctx.user.user_seq
        ctx.session.flush()
        return {"message": f"차이 {len(ds)}건을 무시했습니다."}

    def jump_to_monitor(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        d = (rows[0].get("started_at") if rows else None) or clock.now()
        day = d.date() if isinstance(d, datetime) else date.fromisoformat(str(d)[:10])
        return {"cond": {"run_from": day, "run_to": day, "task_name": "TR.INDEX.SYNC"}}
