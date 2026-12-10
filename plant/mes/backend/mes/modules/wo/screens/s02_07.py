"""02-07 공정별배분워크센터등록 (MES 02 5.7절, 3.3절, 6.6절 `wo_proc_wc`, 7.7절, 8.1·8.2·8.3절).

- 입력 화면. 왼쪽 시트 `proc`(공정, 모두 회색 `md_proc`)를 고르면(`key={proc_seq, plant_seq}`, `from="proc"`) 오른쪽 시트 `cand`(그 공정의 배분 후보
  워크센터)와 숨은 머리(`proc_seq`, `plant_seq`)를 준다. 머리의 숨은 값은 새 행의 기본값(`@head.…`)이다.
- 저장 규칙(5.7절):
  ① [ERP 등록 가져오기]는 `md_item_proc_wc`(지워지지 않은 행)에 나온 (공정, 워크센터) 쌍 중 표에 없는 것을 `ERP 등록` 행으로 넣는다.
     ERP 등록 행은 지우지 못하고(409) 사용만 끈다. ② ERP 등록이 아닌 행은 사유가 있어야 저장된다(422 `reason`).
  ③ 같은 공정의 ERP 등록 워크센터와 워크센터구분(6010)이 다르면 경고하고 저장한다. ④ 사용 중 작업반이 없는 워크센터는 경고한다(배분할 수 없다).
  ⑤ 바꾼 내용은 01 데이터 변경 기록에 남는다(`audited('wo_proc_wc')`).
- 7.6·7.7절 근거: 공정 × 워크센터는 공장 안에서 유일하고(중복 422) 워크센터는 같은 공장의 사용 중 워크센터여야 한다(422). 저장 뒤 워크센터는 바꾸지 못한다.
  후보는 사용 여부·순서만 고친다. 순서를 비우면 그 공정의 끝(+10)이다. 공정에 "기본" 워크센터는 두지 않는다(순서가 앞선 것이 코드도움 앞에 보일 뿐,
  배분 때 기본은 작업지시의 ERP 워크센터다, 7.7절).
- 권한: 화면 읽고쓰기(PRODCTL RW, 다른 그룹 r, 8.1절) + 기능 `WO.PROC_WC`(8.2절) + 쓰기 공장(8.3절). 조회는 읽기 공장만.
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.errors import Conflict, Errors, Forbidden
from plant_common.screen import Action, F, Head, Layout, Screen, ScreenContext, Sheet, check_updated_at, screen

from ....lookups import fill_help
from ...md.models import MdCrew, MdDept, MdItemProcWc, MdProc, MdRoutingStep, MdWorkcenter
from ...sy import services as _sy
from ...sy.admin_services import user_names
from ...sy.job_services import audited
from ..models import WoProcWc
from ._common import need_read_plant, need_write_plant, plant_cond, truth

PID = "02-07"
FUNC = "WO.PROC_WC"
SORT_STEP = 10

audited("wo_proc_wc")  # 5.7절 규칙 ⑤: 바꾼 내용은 01 데이터 변경 기록에 남는다

PROC_COLS = [
    F("proc_seq", "공정", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True),
    F("proc_cd", "공정코드", readonly=True, width=90),
    F("proc_name", "공정명", readonly=True, width=150),
    F("is_proc_insp", "공정검사여부", "check", readonly=True, width=90),
    F("cand_count", "후보 워크센터 수", "int", readonly=True, width=110),
]
CAND_COLS = [
    F("proc_wc_seq", "배분 후보", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True, default="@head.plant_seq"),
    F("proc_seq", "공정", "int", hidden=True, default="@head.proc_seq"),
    F("wc_seq", "워크센터", "help", help="crew_wc", help_ctx=["plant_seq"], required=True, key_edit=True, width=120),
    F("wc_nm", "워크센터명", readonly=True, width=160),
    F("wc_kind", "워크센터구분", "code", major="6010", readonly=True, width=90),
    F("prod_dept_nm", "생산부서", readonly=True, width=100),
    F("is_erp", "ERP 등록", "check", readonly=True, width=70),
    F("crew_count", "작업반 수", "int", readonly=True, width=70),
    F("sort_no", "순서", "int", width=60),
    F("use_yn", "사용", "check", default=True, width=60),
    F("reason", "사유", width=300),
    F("created_by_nm", "등록자", readonly=True, width=90),
    F("created_at", "등록일시", "datetime", readonly=True, width=140),
    F("updated_at", "최종작업일시", "datetime", readonly=True, hidden=True),
]


@screen(PID)
class ProcWcScreen(Screen):
    module = "wo"
    name = "공정별배분워크센터등록"
    kind = "입력"
    buttons = ["new", "query", "save", "delete_row"]
    layout = Layout(left=["proc"], left_width=520)
    cond = [plant_cond(required=True), F("proc_seq", "공정", "help", help="proc"), F("include_unused", "사용 안 함 포함", "check")]
    head = Head(key=["plant_seq", "proc_seq"], fields=[F("plant_seq", "공장", "int", hidden=True), F("proc_seq", "공정", "int", hidden=True)])
    sheets = [
        Sheet(id="proc", label="공정", key=["proc_seq", "plant_seq"], columns=PROC_COLS, editable=False, row_add=False,
              row_delete=False, select_query=True),
        Sheet(id="cand", label="배분 후보", key=["proc_wc_seq"], columns=CAND_COLS),
    ]
    actions = [
        Action(id="import_erp", label="ERP 등록 가져오기", need="rw", scope="none", action_cd=FUNC,
               ask="ERP 제품별공정별워크센터에 나온 (공정, 워크센터) 중 이 표에 없는 것을 ERP 등록 행으로 넣습니다. 계속할까요?",
               params=[plant_cond(required=True)]),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        include_unused = truth(cond.get("include_unused"))
        if key and key.get("proc_seq") is not None:
            plant = key.get("plant_seq") or cond.get("plant_seq")
            need_read_plant(ctx, plant)
            proc = s.get(MdProc, int(key["proc_seq"]))
            if proc is None:
                raise Conflict("없는 공정입니다. 다시 조회하십시오.")
            return {"head": {"plant_seq": plant, "proc_seq": proc.proc_seq},
                    "sheets": {"cand": {"rows": self._cands(s, plant, proc.proc_seq, include_unused)}}}
        plant = cond["plant_seq"]
        need_read_plant(ctx, plant)
        q = select(MdProc).order_by(MdProc.sort_no, MdProc.proc_cd)
        if cond.get("proc_seq"):
            q = q.where(MdProc.proc_seq == cond["proc_seq"])
        procs = list(s.scalars(q))
        cq = select(WoProcWc.proc_seq, func.count()).where(WoProcWc.plant_seq == plant)
        if not include_unused:
            cq = cq.where(WoProcWc.use_yn == True)  # noqa: E712
        counts = {p: n for p, n in s.execute(cq.group_by(WoProcWc.proc_seq))}
        rows = [{"proc_seq": p.proc_seq, "plant_seq": plant, "proc_cd": p.proc_cd, "proc_name": p.proc_name,
                 "is_proc_insp": p.is_proc_insp, "cand_count": counts.get(p.proc_seq, 0)} for p in procs]
        return {"head": None, "sheets": {"proc": {"rows": rows}}}

    def _cands(self, s, plant: int, proc_seq: int, include_unused: bool) -> list[dict]:
        q = (select(WoProcWc, MdWorkcenter).join(MdWorkcenter, MdWorkcenter.wc_seq == WoProcWc.wc_seq)
             .where(WoProcWc.plant_seq == plant, WoProcWc.proc_seq == proc_seq).order_by(WoProcWc.sort_no, MdWorkcenter.wc_cd))
        if not include_unused:
            q = q.where(WoProcWc.use_yn == True)  # noqa: E712
        pairs = list(s.execute(q))
        crews = {w: n for w, n in s.execute(select(MdCrew.wc_seq, func.count()).where(
            MdCrew.wc_seq.in_([w.wc_seq for _, w in pairs] or [-1]), MdCrew.use_yn == True).group_by(MdCrew.wc_seq))}  # noqa: E712
        users = user_names(s, {r.created_by for r, _ in pairs})
        depts = {cd: nm for cd, nm in s.execute(select(MdDept.dept_cd, MdDept.dept_name))}
        rows = [{"proc_wc_seq": r.proc_wc_seq, "plant_seq": r.plant_seq, "proc_seq": r.proc_seq, "wc_seq": r.wc_seq,
                 "wc_kind": w.wc_kind, "prod_dept_nm": depts.get(w.prod_dept_cd, w.prod_dept_cd), "is_erp": r.is_erp,
                 "crew_count": crews.get(w.wc_seq, 0), "sort_no": r.sort_no, "use_yn": r.use_yn, "reason": r.reason,
                 "created_by_nm": users.get(r.created_by), "created_at": r.created_at, "updated_at": r.updated_at}
                for r, w in pairs]
        fill_help(s, rows, "wc_seq", "wc")
        return rows

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = [r for r in sheets.get("cand", []) if r.get("_state") in ("A", "U", "D")]
        if not rows:
            return {"key": None, "message": "저장할 내용이 없습니다."}
        if not _sy.has_func(ctx.user, FUNC, session=s):
            raise Forbidden("공정별 배분 워크센터를 저장할 권한(WO.PROC_WC)이 없습니다.")
        errs = Errors()
        seen: set[tuple[int, int, int]] = set()
        plan: list[tuple[str, int, dict, WoProcWc | None, int | None, int | None]] = []
        for i, r in enumerate(rows):
            st = r["_state"]
            if st == "A":
                plant = r.get("plant_seq") or (head or {}).get("plant_seq")
                proc_seq = r.get("proc_seq") or (head or {}).get("proc_seq")
                if not plant or not proc_seq:
                    errs.add("cand", i, "wc_seq", "왼쪽에서 공정을 고른 뒤 후보를 넣으십시오.")
                    continue
                need_write_plant(ctx, plant)
                if s.get(MdProc, proc_seq) is None:
                    errs.add("cand", i, "wc_seq", "없는 공정입니다.")
                    continue
                self._check_new(s, r, i, errs, plant, proc_seq, seen)
                plan.append(("A", i, r, None, plant, proc_seq))
            else:
                obj = s.get(WoProcWc, r.get("proc_wc_seq")) if r.get("proc_wc_seq") else None
                if obj is None:
                    errs.add("cand", i, "wc_seq", "이미 지워졌거나 없는 후보입니다. 다시 조회하십시오.")
                    continue
                need_write_plant(ctx, obj.plant_seq)
                if st == "U":
                    check_updated_at(obj, r.get("updated_at"))
                    if r.get("wc_seq") not in (None, obj.wc_seq):
                        errs.add("cand", i, "wc_seq", "저장한 뒤에는 워크센터를 바꿀 수 없습니다. 행을 지우고 다시 넣으십시오.")
                    elif not obj.is_erp and not (r.get("reason") or "").strip():
                        errs.add("cand", i, "reason", "ERP 등록이 아닌 행은 사유가 있어야 합니다.")
                plan.append((st, i, r, obj, obj.plant_seq, obj.proc_seq))
        errs.raise_if_any("입력값을 확인하십시오.")

        for st, i, r, obj, plant, proc_seq in plan:  # 지우기: ERP 등록 행은 막는다(5.7절 ①)
            if st == "D" and obj.is_erp:
                wc = s.get(MdWorkcenter, obj.wc_seq)
                raise Conflict(f"{wc.wc_cd if wc else obj.wc_seq}은(는) ERP에 등록된 행이라 지울 수 없습니다. 사용을 끄십시오.")

        warnings: list[str] = []
        key = None
        for st, i, r, obj, plant, proc_seq in plan:
            key = {"plant_seq": plant, "proc_seq": proc_seq}
            if st == "A":
                obj = WoProcWc(plant_seq=plant, proc_seq=proc_seq, wc_seq=r["wc_seq"], is_erp=False,
                               sort_no=r.get("sort_no") if r.get("sort_no") is not None else self._next_sort(s, plant, proc_seq),
                               use_yn=truth(r.get("use_yn", True)), reason=(r.get("reason") or "").strip() or None)
                s.add(obj)
            elif st == "U":
                if r.get("sort_no") is not None:
                    obj.sort_no = r["sort_no"]
                obj.use_yn = truth(r.get("use_yn"))
                obj.reason = (r.get("reason") or "").strip() or None
            else:
                s.delete(obj)
                continue
            s.flush()
            if obj.use_yn:
                warnings.extend(self._warnings(s, obj))
        s.flush()
        n = len(plan)
        msg = f"저장했습니다({n}건)."
        if warnings:
            msg += " 경고: " + " ".join(dict.fromkeys(warnings))
        return {"key": key, "message": msg}

    def _check_new(self, s, r: dict, i: int, errs: Errors, plant: int, proc_seq: int, seen: set) -> None:
        wc_seq = r.get("wc_seq")
        wc = s.get(MdWorkcenter, wc_seq) if wc_seq else None
        if wc is None or wc.erp_deleted:
            errs.add("cand", i, "wc_seq", "없는 워크센터입니다.")
        elif wc.plant_seq != plant:
            errs.add("cand", i, "wc_seq", "같은 공장의 워크센터만 후보가 될 수 있습니다.")
        elif not wc.use_yn:
            errs.add("cand", i, "wc_seq", "사용하지 않는 워크센터입니다.")
        else:
            dup = s.scalars(select(WoProcWc.proc_wc_seq).where(WoProcWc.plant_seq == plant, WoProcWc.proc_seq == proc_seq,
                                                              WoProcWc.wc_seq == wc_seq)).first()
            if dup is not None or (plant, proc_seq, wc_seq) in seen:
                errs.add("cand", i, "wc_seq", f"{wc.wc_cd}은(는) 이 공정에 이미 후보로 있습니다.")
            seen.add((plant, proc_seq, wc_seq))
        if not (r.get("reason") or "").strip():  # 새로 넣는 행은 ERP 등록이 아니다
            errs.add("cand", i, "reason", "ERP 등록이 아닌 행은 사유가 있어야 합니다.")

    @staticmethod
    def _next_sort(s, plant: int, proc_seq: int) -> int:
        top = s.scalar(select(func.max(WoProcWc.sort_no)).where(WoProcWc.plant_seq == plant, WoProcWc.proc_seq == proc_seq))
        return (top or 0) + SORT_STEP

    def _warnings(self, s, obj: WoProcWc) -> list[str]:
        out: list[str] = []
        wc = s.get(MdWorkcenter, obj.wc_seq)
        if wc is None:
            return out
        erp_kinds = {k for (k,) in s.execute(select(MdWorkcenter.wc_kind).join(WoProcWc, WoProcWc.wc_seq == MdWorkcenter.wc_seq).where(
            WoProcWc.plant_seq == obj.plant_seq, WoProcWc.proc_seq == obj.proc_seq, WoProcWc.is_erp == True))}  # noqa: E712
        if erp_kinds and wc.wc_kind not in erp_kinds:
            names = ", ".join(sorted(_sy.code_name(k, session=s) or k for k in erp_kinds))
            out.append(f"{wc.wc_cd}의 워크센터구분({_sy.code_name(wc.wc_kind, session=s)})이 같은 공정의 ERP 등록 워크센터({names})와 다릅니다. "
                       "배분 때는 작업지시의 ERP 워크센터와 구분이 같은 것만 후보가 됩니다.")
        crews = s.scalar(select(func.count()).select_from(MdCrew).where(MdCrew.wc_seq == wc.wc_seq, MdCrew.use_yn == True))  # noqa: E712
        if not crews:
            out.append(f"{wc.wc_cd}에는 사용 중인 작업반이 없어 작업지시를 배분할 수 없습니다.")
        return out

    # ---------- 처리 ----------
    def action_import_erp(self, ctx: ScreenContext, key: dict | None, rows: list[dict], params: dict) -> dict:
        """[ERP 등록 가져오기](5.7절 ①). `md_item_proc_wc`에 나온 (공정, 워크센터) 쌍 중 표에 없는 것만 `ERP 등록` 행으로 넣는다."""
        s = ctx.session
        plant = params["plant_seq"]
        need_write_plant(ctx, plant)
        q = (select(MdRoutingStep.proc_seq, MdItemProcWc.wc_seq)
             .join(MdItemProcWc, (MdItemProcWc.routing_seq == MdRoutingStep.routing_seq) & (MdItemProcWc.step_no == MdRoutingStep.step_no))
             .join(MdWorkcenter, MdWorkcenter.wc_seq == MdItemProcWc.wc_seq)
             .where(MdItemProcWc.erp_deleted == False, MdRoutingStep.erp_deleted == False,  # noqa: E712
                    MdWorkcenter.erp_deleted == False, MdWorkcenter.plant_seq == plant))  # noqa: E712
        pairs = sorted(set(s.execute(q).all()))
        have = {(p, w) for p, w in s.execute(select(WoProcWc.proc_seq, WoProcWc.wc_seq).where(WoProcWc.plant_seq == plant))}
        added = 0
        for proc_seq, wc_seq in pairs:
            if (proc_seq, wc_seq) in have:
                continue
            s.add(WoProcWc(plant_seq=plant, proc_seq=proc_seq, wc_seq=wc_seq, is_erp=True, use_yn=True,
                           sort_no=self._next_sort(s, plant, proc_seq), reason=None))
            s.flush()
            added += 1
        msg = f"ERP 등록 {added}건을 가져왔습니다." if added else "새로 가져올 ERP 등록이 없습니다."
        return {"message": msg, "result": {"added": added}}

