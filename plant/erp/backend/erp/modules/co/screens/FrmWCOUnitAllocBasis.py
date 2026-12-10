"""프로젝트별호기배부기준등록 (ERP 06 5.12절, 7.6·7.11절) — 프로세스 메뉴 `COS-002` [PJT원가/수익성] 제조원가.

결산의 호기 배부(7.6절: 프로젝트 공통 원가를 호기에 나눈다)가 읽는 입력이다. 바뀐 프로젝트만 등록하고, 등록이 없으면 환경설정 자체 2(`UNIT_ALLOC_DEFAULT`)의 기준을 쓴다.

- 조회조건: 회계단위*, 프로젝트유형, 프로젝트, 프로젝트번호, 완료 프로젝트 포함. 왼쪽 시트는 그 회계단위의 사업단위에 속한 프로젝트(현재 차수, 확정. 완료 포함이면 완료·중단도)다.
  프로젝트 데이터 권한(02 8.3절)이 없는 프로젝트는 목록에서 빠지고 열 수도 저장할 수도 없다.
- 오른쪽 머리: 프로젝트(회색), 적용시작연월*, 배부기준*(균등·계약금액비율·직접원가비율·공수비율·지정비율), 적용 원가요소*(전체·재료비·노무비·경비).
  프로젝트를 고르면 가장 늦은 적용시작연월의 등록이 열리고(없으면 빈 머리), 시트 `hist`(등록 내역)의 행을 고르면 그 등록이 열린다.
  `hist`는 설계서에 없다. 원가요소마다 다른 기준과 적용시작연월을 따로 둘 수 있어(규칙 ②③) 등록을 고를 길이 필요해 더했다 [자체].
- 오른쪽 시트 `units`: 호기품명, 호기품번, 계약금액·당월 직접원가·당월 공수·납품일(회색), 지정비율(지정비율일 때만 입력).
  당월은 오늘이 속한 달이다. 직접원가는 `co_pjt_cost`(호기배부 행 제외, 잠정 제외), 공수는 04 `pd_work_labor`에서 읽는다 [자체].
- 저장 형태: 지정비율이 아니면 `unit_seq = 0` 한 행, 지정비율이면 호기마다 한 행(6.16절). 시트에 없는 호기의 비율은 0으로 본다.
- 규칙: ① 등록이 없으면 환경설정 기준 ② 원가요소마다 다를 수 있고 "전체"와 개별이 함께 있으면 개별이 앞선다 ③ 적용시작연월부터 다음 등록 전까지 쓴다
  ④ 지정비율 합은 100 ⑤ 마감된 달(포함) 이전의 적용시작연월로는 등록·수정·삭제할 수 없다. ②③⑤는 `alloc_services.effective_unit_basis`·`assert_unit_basis_open`이 한다.
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Errors, Forbidden, Invalid, NotFound
from plant_common.screen import ChangeLog, F, Head, Layout, Screen, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ...da.models import DaBizUnit
from ...pj import services as pj
from ...pj.models import PjProject
from .. import alloc_services as al
from .. import close_data
from ..master_services import month_end
from ..models import CoCloseRun, CoPjtCost, CoUnitAllocBasis

PROJECT_COLS = [
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("pjt_no", "프로젝트번호", readonly=True, width=140),
    F("pjt_name", "프로젝트명", readonly=True, width=200),
    F("unit_count", "호기 수", "int", readonly=True, width=70),
    F("basis_text", "적용 기준", readonly=True, width=240),
]
HEAD_FIELDS = [
    F("pjt_seq", "프로젝트", "help", help="pjt", readonly=True),
    F("apply_from", "적용시작연월", "yyyymm", required=True, key_edit=True),
    F("basis_kind", "배부기준", "code", major="8012", required=True),
    F("cost_elem", "적용 원가요소", "code", major="8011", required=True, key_edit=True),
]
UNIT_COLS = [
    F("unit_seq", "호기", "int", hidden=True),
    F("unit_name", "호기품명", readonly=True, width=190),
    F("unit_no", "호기품번", readonly=True, width=140),
    F("contract_amt", "계약금액", "amount", amount=True, readonly=True, width=120),
    F("direct_amt", "당월 직접원가", "amount", amount=True, readonly=True, width=120),
    F("labor_hr", "당월 공수", "qty", readonly=True, width=100),
    F("rate", "지정비율", "qty", width=100),
    F("deliv_date", "납품일", "date", readonly=True, width=100),
]
HIST_COLS = [
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("apply_from", "적용시작연월", "yyyymm", readonly=True, width=110),
    F("cost_elem", "적용 원가요소", "code", major="8011", readonly=True, width=110),
    F("basis_kind", "배부기준", "code", major="8012", readonly=True, width=120),
]
HEAD_KEY = ["pjt_seq", "apply_from", "cost_elem"]


def _this_month() -> str:
    return clock.today().strftime("%Y%m")


@screen("FrmWCOUnitAllocBasis")
class UnitAllocBasisScreen(Screen):
    name = "프로젝트별호기배부기준등록"
    kind = "입력"
    buttons = ["query", "save", "delete_row", "delete"]
    cond = [
        F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, default="my_acc_unit"),
        F("type_seq", "프로젝트유형", "help", help="pj_type"),
        F("pjt_seq", "프로젝트", "help", help="pjt"),
        F("pjt_no", "프로젝트번호"),
        F("include_done", "완료 프로젝트 포함", "check"),
    ]
    layout = Layout(left=["projects"], left_width=520)
    head = Head(key=HEAD_KEY, fields=HEAD_FIELDS)
    sheets = [
        Sheet(id="projects", label="프로젝트", key=["pjt_seq"], columns=PROJECT_COLS, editable=False, row_add=False, row_delete=False,
              select_query=True),
        Sheet(id="hist", label="등록 내역", key=HEAD_KEY, columns=HIST_COLS, editable=False, row_add=False, row_delete=False, select_query=True),
        Sheet(id="units", label="호기", key=["unit_seq"], columns=UNIT_COLS, row_add=False, row_delete=False),
    ]
    change_log = ChangeLog(tables=["co_unit_alloc_basis"], key="pjt_seq")

    # ---------- 조회 ----------
    def _projects(self, ctx: ScreenContext, cond: dict) -> list[dict]:
        s = ctx.session
        acc = int(cond["acc_unit_seq"])
        biz = list(s.scalars(select(DaBizUnit.biz_unit_seq).where(DaBizUnit.acc_unit_seq == acc)))
        states = [code("7003", "확정", session=s)]
        if cond.get("include_done"):
            states += [code("7003", "완료", session=s), code("7003", "중단", session=s)]
        q = (select(PjProject).where(PjProject.is_current == True, PjProject.biz_unit_seq.in_(biz or [-1]),  # noqa: E712
                                     PjProject.status_cd.in_(states)).order_by(PjProject.pjt_no))
        if cond.get("type_seq"):
            q = q.where(PjProject.type_seq == int(cond["type_seq"]))
        if cond.get("pjt_seq"):
            q = q.where(PjProject.pjt_seq == int(cond["pjt_seq"]))
        if cond.get("pjt_no"):
            q = q.where(PjProject.pjt_no.contains(str(cond["pjt_no"]).strip()))
        allowed = pj.accessible_pjt_seqs(s, ctx.user)
        if allowed is not None:
            q = q.where(PjProject.pjt_seq.in_(allowed or [-1]))
        ym = _this_month()
        out = []
        for p in s.scalars(q):
            out.append({"pjt_seq": p.pjt_seq, "pjt_no": p.pjt_no, "pjt_name": p.pjt_name, "unit_count": len(al.project_units(s, p.pjt_seq)),
                        "basis_text": al.basis_text(s, ctx.user.company_seq, p.pjt_seq, ym)})
        return out

    def _unit_rows(self, s, p: PjProject, kind: str | None, stored: list[CoUnitAllocBasis]) -> list[dict]:
        ym = _this_month()
        contract = al.unit_contract_amounts(s, p)
        direct = {u: int(a or 0) for u, a in s.execute(
            select(CoPjtCost.unit_seq, func.sum(CoPjtCost.amt)).where(
                CoPjtCost.pjt_seq == p.pjt_seq, CoPjtCost.yyyymm == ym, CoPjtCost.is_provisional == False,  # noqa: E712
                CoPjtCost.unit_seq.is_not(None), CoPjtCost.src_kind != code("8013", "호기배부", session=s)).group_by(CoPjtCost.unit_seq))}
        # 당월 공수는 결산이 쓰는 계산(`close_data.labor_hours`: 취소된 실적 제외, 공수가 비면 작업시간으로 대체, 인적자원 공수 포함)을 그대로 읽는다
        start = date(int(ym[:4]), int(ym[4:]), 1)
        bu = s.get(DaBizUnit, p.biz_unit_seq) if p.biz_unit_seq else None
        labor: dict[int, Decimal] = {}
        if bu is not None:
            for lr in close_data.labor_hours(s, bu.acc_unit_seq, ym, start, month_end(ym)):
                if lr.pjt_seq == p.pjt_seq and lr.unit_seq is not None:
                    labor[lr.unit_seq] = labor.get(lr.unit_seq, Decimal(0)) + lr.hours
        rates = {r.unit_seq: r.rate for r in stored} if kind == "지정비율" else {}
        rows = []
        for u in al.project_units(s, p.pjt_seq):
            rows.append({"unit_seq": u.unit_seq, "unit_name": u.unit_name, "unit_no": u.unit_no, "contract_amt": contract.get(u.unit_seq),
                         "direct_amt": direct.get(u.unit_seq, 0), "labor_hr": labor.get(u.unit_seq, Decimal(0)),
                         "rate": rates.get(u.unit_seq), "deliv_date": u.deliv_date if u.is_delivered else None})
        return rows

    def _doc(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        pjt_seq = int(key["pjt_seq"])
        p = pj.current_project(s, pjt_seq)
        if p is None:
            raise NotFound("프로젝트가 없습니다.")
        if not pj.has_project_access(s, pjt_seq, ctx.user):
            raise Forbidden("이 프로젝트에 대한 권한이 없습니다.")
        docs = al.unit_basis_docs(s, pjt_seq)
        pick = None
        if key.get("apply_from") and key.get("cost_elem"):
            pick = next((d for d in docs if d[0] == key["apply_from"] and d[1] == key["cost_elem"]), None)
            if pick is None:
                raise NotFound("그 호기배부기준 등록이 없습니다. 다시 조회하십시오.")
        elif docs:
            pick = docs[0]
        stored = al.unit_basis_rows(s, pjt_seq, pick[0], pick[1]) if pick else []
        head = {"pjt_seq": pjt_seq, "apply_from": pick[0] if pick else None, "basis_kind": pick[2] if pick else None,
                "cost_elem": pick[1] if pick else None}
        fill_help(s, [head], "pjt_seq", "pjt")
        hist = [{"pjt_seq": pjt_seq, "apply_from": a, "cost_elem": e, "basis_kind": b} for a, e, b in docs]
        return {"head": head, "sheets": {"hist": {"rows": hist},
                                         "units": {"rows": self._unit_rows(s, p, code_name(pick[2], session=s) if pick else None, stored)}}}

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        if key and key.get("pjt_seq"):
            return self._doc(ctx, key)
        return {"head": None, "sheets": {"projects": {"rows": self._projects(ctx, cond)}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        if head is None or not head.get("pjt_seq"):
            raise Invalid("왼쪽에서 프로젝트를 먼저 고르십시오.")
        pjt_seq = int(head["pjt_seq"])
        # 프로젝트 확정·완료·권한 (02 8.3절). 이미 진행 중인 프로젝트의 다음 단계라 완료·중단도 허용한다(new_input=False)
        p = pj.validate_project_ref(s, pjt_seq, user=ctx.user, new_input=False)
        apply_from, elem_cd, kind_cd = head.get("apply_from"), head.get("cost_elem"), head.get("basis_kind")
        al.assert_unit_basis_open(s, p, apply_from)
        kind = code_name(kind_cd, session=s)
        errs = Errors()
        units = al.project_units(s, pjt_seq)
        unit_ids = {u.unit_seq for u in units}
        urows = [r for r in sheets.get("units", []) if r.get("_state") in ("A", "U")]
        existing = al.unit_basis_rows(s, pjt_seq, apply_from, elem_cd)
        if kind == "지정비율":
            if not units:
                errs.add("head", None, "basis_kind", "호기가 없는 프로젝트는 지정비율을 쓸 수 없습니다.")
            rates = {r.unit_seq: Decimal(r.rate or 0) for r in existing} if existing and existing[0].basis_kind == kind_cd else {}
            for i, r in enumerate(sheets.get("units", [])):
                if r.get("_state") not in ("A", "U"):
                    continue
                if r.get("unit_seq") not in unit_ids:
                    errs.add("units", i, "unit_seq", "이 프로젝트의 호기가 아닙니다.")
                    continue
                v = r.get("rate")
                if v is None or Decimal(v) < 0 or Decimal(v) > 100:
                    errs.add("units", i, "rate", "지정비율은 0 이상 100 이하여야 합니다.")
                    continue
                rates[r["unit_seq"]] = Decimal(v)
            errs.raise_if_any()
            desired = {u: rates.get(u, Decimal(0)) for u in unit_ids}
            total = sum(desired.values(), Decimal(0))
            if total != 100:
                errs.add("units", None, "rate", f"지정비율 합이 100이어야 합니다(현재 {format(total.normalize(), 'f')}).")
        else:
            for i, r in enumerate(sheets.get("units", [])):
                if r.get("_state") in ("A", "U") and r.get("rate") is not None:
                    errs.add("units", i, "rate", "지정비율은 배부기준이 지정비율일 때만 입력합니다.")
            desired = {0: None}
        errs.raise_if_any()

        old = {r.unit_seq: r for r in existing}
        for u, r in old.items():
            if u not in desired:
                s.delete(r)
        s.flush()
        for u, rate in desired.items():
            if u in old:
                old[u].basis_kind, old[u].rate = kind_cd, rate
            else:
                s.add(CoUnitAllocBasis(pjt_seq=pjt_seq, apply_from=apply_from, cost_elem=elem_cd, unit_seq=u, basis_kind=kind_cd, rate=rate))
        s.flush()
        note = self._run_note(s, al.project_acc_unit(s, p), apply_from)
        return {"key": {"pjt_seq": pjt_seq, "apply_from": apply_from, "cost_elem": elem_cd}, "message": "저장했습니다." + note}

    @staticmethod
    def _run_note(s, acc: int | None, apply_from: str) -> str:
        if acc is None:
            return ""
        run = s.scalars(select(CoCloseRun).where(CoCloseRun.acc_unit_seq == acc, CoCloseRun.yyyymm >= apply_from,
                                                 CoCloseRun.close_kind == al.pjt_scope(s)).order_by(CoCloseRun.yyyymm)).first()
        if run is None or code_name(run.status, session=s) not in ("진행중", "완료"):
            return ""
        return f" {run.yyyymm}은(는) 결산이 이미 {code_name(run.status, session=s)} 상태입니다. 그 달 이후는 결산처리를 다시 돌려야 반영됩니다."

    # ---------- 삭제 ----------
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        if not (key.get("pjt_seq") and key.get("apply_from") and key.get("cost_elem")):
            raise Invalid("삭제할 등록(프로젝트·적용시작연월·적용 원가요소)을 먼저 여십시오.")
        p = pj.current_project(s, int(key["pjt_seq"]))
        if p is None:
            raise NotFound("프로젝트가 없습니다.")
        if not pj.has_project_access(s, p.pjt_seq, ctx.user):
            raise Forbidden("이 프로젝트에 대한 권한이 없습니다.")
        rows = al.unit_basis_rows(s, p.pjt_seq, key["apply_from"], key["cost_elem"])
        if not rows:
            raise NotFound("그 호기배부기준 등록이 없습니다. 다시 조회하십시오.")
        al.assert_unit_basis_open(s, p, key["apply_from"])
        for r in rows:
            s.delete(r)
        s.flush()
        return {"message": "삭제했습니다." + self._run_note(s, al.project_acc_unit(s, p), key["apply_from"])}
