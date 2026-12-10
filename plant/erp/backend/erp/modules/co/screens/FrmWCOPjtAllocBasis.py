"""프로젝트배부기준등록 (ERP 06 5.8절) — 자동계산이 아닌 배부기준의 값을 사람이 넣는 화면.

- 조회조건(머리 구역): 회계단위*, 원가연월*, 배부기준*(코드도움: 자동계산 아님 + 프로젝트배부사용). [전월데이터복사] 버튼.
  제품의 선례(`FrmWPJReportPeriod`)처럼 조회조건 줄이 머리 구실을 하고, 시트 행은 `@cond`로 이 값을 이어받는다 [자체].
- 시트: 보내는 코스트센터, 받는 대상구분(코스트센터·프로젝트·호기), 받는 대상, 프로젝트번호(회색), 호기품명(회색), 배부기준값.
  `받는 대상`은 구분에 따라 코스트센터·프로젝트·호기를 고르는 한 칸이다(코드도움 `co_target`). 저장하면 서버가 `to_cc_seq`·`pjt_seq`·`unit_seq`로 풀어 넣는다.
  프로젝트·호기를 고르면 받는 코스트센터는 그 프로젝트의 활동센터(06 `find_cost_center`)다.
- 규칙(5.8절): 보내는 코스트센터를 비우면 그 기준을 쓰는 모든 배부에 같은 값이 쓰인다(`from_cc_seq` NULL).
- 프로젝트·호기 행은 `pj.services.validate_project_ref`(프로젝트 확정·호기 소속·프로젝트권한)로 검사한다(02 8.3절, 개요 4.4절).
- 원가 마감된 달의 값은 입력·수정·삭제·전월복사 모두 막는다(`master_services.assert_cost_open`).
- 이 화면이 넣은 행은 `is_manual = 1`이다. 결산의 자동 집계 행은 이 화면에 보이지 않는다.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors, Invalid
from plant_common.screen import Action, ChangeLog, F, Screen, ScreenContext, Sheet, save_rows, screen

from ....lookups import fill_help
from ...pj.models import PjProject, PjUnit
from ...pj.services import accessible_pjt_seqs, assert_projects_access, validate_project_ref
from .. import services
from ..master_services import assert_cost_open, basis_value_count, prev_ym
from ..models import CoAllocBasis, CoAllocBasisValue, CoCostCenter

COLS = [
    F("basis_value_seq", "배부기준값", "int", hidden=True),
    F("acc_unit_seq", "회계단위", "int", hidden=True, key_edit=True, default="@cond.acc_unit_seq"),
    F("yyyymm", "원가연월", "yyyymm", hidden=True, key_edit=True, default="@cond.yyyymm"),
    F("basis_seq", "배부기준", "int", hidden=True, key_edit=True, default="@cond.basis_seq"),
    F("from_cc_seq", "보내는 코스트센터", "help", help="co_cc", width=170),
    F("target_kind", "받는 대상구분", "code", major="8007", required=True, width=100),
    F("target_seq", "받는 대상", "help", help="co_target", help_ctx=["target_kind"], required=True, width=180),
    F("pjt_no", "프로젝트번호", readonly=True, width=130),
    F("unit_name", "호기품명", readonly=True, width=170),
    F("basis_value", "배부기준값", "qty", required=True, width=110),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


def _keys(cond: dict | None) -> tuple[int, str, int]:
    c = cond or {}
    if not (c.get("acc_unit_seq") and c.get("yyyymm") and c.get("basis_seq")):
        raise Invalid("회계단위·원가연월·배부기준을 먼저 정하십시오.")
    return int(c["acc_unit_seq"]), c["yyyymm"], int(c["basis_seq"])


def _manual_basis(s, basis_seq: int) -> CoAllocBasis:
    b = s.get(CoAllocBasis, basis_seq)
    if b is None:
        raise Invalid("없는 배부기준입니다.")
    if b.is_auto or not b.use_pjt:
        raise Invalid(f"{b.basis_name}은(는) 자동계산 기준이거나 프로젝트배부를 쓰지 않는 기준이라 값을 넣을 수 없습니다.")
    return b


@screen("FrmWCOPjtAllocBasis")
class PjtAllocBasisScreen(Screen):
    name = "프로젝트배부기준등록"
    kind = "입력"
    buttons = ["query", "save", "delete_row"]
    actions = [Action(id="copy_prev", label="전월데이터복사", need="rw", scope="none", send=["cond"],
                      ask="전월에 넣은 값을 이 달 시트에 가져올까요? 저장은 [저장]을 눌러야 됩니다.")]
    cond = [
        F("acc_unit_seq", "회계단위", "help", help="acc_unit", required=True, default="my_acc_unit"),
        F("yyyymm", "원가연월", "yyyymm", required=True),
        F("basis_seq", "배부기준", "help", help="co_basis", required=True, width=160),
    ]
    sheets = [Sheet(id="sheet1", label="배부기준값", key=["basis_value_seq"], columns=COLS)]
    change_log = ChangeLog(tables=["co_alloc_basis_value"], key="basis_value_seq")

    # ---------- 조회 ----------
    def _rows(self, s, user, acc: int, ym: str, basis: int) -> list[dict]:
        q = (select(CoAllocBasisValue).where(CoAllocBasisValue.acc_unit_seq == acc, CoAllocBasisValue.yyyymm == ym,
                                             CoAllocBasisValue.basis_seq == basis, CoAllocBasisValue.is_manual == True)  # noqa: E712
             .order_by(CoAllocBasisValue.basis_value_seq))
        vals = list(s.scalars(q))
        ok = accessible_pjt_seqs(s, user)  # None = 모든 프로젝트. 프로젝트가 걸린 수기 값은 권한 있는 것만 낸다(02 8.3절)
        if ok is not None:
            vals = [v for v in vals if v.pjt_seq is None or v.pjt_seq in ok]
        projects = {p.pjt_seq: p for p in s.scalars(select(PjProject).where(PjProject.is_current == True))}  # noqa: E712
        units = {u.unit_seq: u for u in s.scalars(select(PjUnit))}
        ccs = {c.cc_seq: c for c in s.scalars(select(CoCostCenter))}
        out = []
        for v in vals:
            kind = code_name(v.target_kind, session=s)
            tseq = {"코스트센터": v.to_cc_seq, "프로젝트": v.pjt_seq, "호기": v.unit_seq}.get(kind)
            if kind == "코스트센터":
                cd, nm = (ccs[tseq].cc_code, ccs[tseq].cc_name) if tseq in ccs else (None, None)
            elif kind == "프로젝트":
                cd, nm = (projects[tseq].pjt_no, projects[tseq].pjt_name) if tseq in projects else (None, None)
            else:
                cd, nm = (units[tseq].unit_no, units[tseq].unit_name) if tseq in units else (None, None)
            p = projects.get(v.pjt_seq)
            u = units.get(v.unit_seq)
            out.append({"basis_value_seq": v.basis_value_seq, "acc_unit_seq": v.acc_unit_seq, "yyyymm": v.yyyymm, "basis_seq": v.basis_seq,
                        "from_cc_seq": v.from_cc_seq, "target_kind": v.target_kind, "target_seq": tseq, "target_cd": cd, "target_nm": nm,
                        "pjt_no": p.pjt_no if p else None, "unit_name": u.unit_name if u else None,
                        "basis_value": v.basis_value, "updated_at": v.updated_at})
        fill_help(s, out, "from_cc_seq", "co_cc")
        return out

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        acc, ym, basis = _keys(cond)
        return {"head": None, "sheets": {"sheet1": {"rows": self._rows(ctx.session, ctx.user, acc, ym, basis)}}}

    # ---------- 저장 ----------
    @staticmethod
    def _check_existing_rows(s, ctx: ScreenContext, rows: list[dict], acc: int, ym: str, basis: int) -> None:
        """수정·삭제 행은 요청이 적은 키가 아니라 **DB 행**을 본다: 조회 범위가 같은지, 마감되지 않았는지, 수기 값인지, 프로젝트 권한이 있는지."""
        for r in rows:
            if r.get("_state") not in ("U", "D") or r.get("basis_value_seq") in (None, ""):
                continue
            v = s.get(CoAllocBasisValue, r["basis_value_seq"])
            if v is None:
                continue  # 없는 행은 save_rows가 '이미 지워졌거나 없는 행'으로 알린다
            if (v.acc_unit_seq, v.yyyymm, v.basis_seq) != (acc, ym, basis):
                raise Invalid("조회한 회계단위·원가연월·배부기준의 값이 아닌 행입니다. 다시 조회하십시오.")
            assert_cost_open(s, v.acc_unit_seq, v.yyyymm)
            if not v.is_manual:
                raise Conflict("자동 집계한 값은 이 화면에서 고치거나 지울 수 없습니다.")
            assert_projects_access(s, ctx.user, [v.pjt_seq])

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("sheet1", [])
        if not rows:
            return {"key": None, "message": "바뀐 내용이 없습니다."}
        # 시트 행은 조회조건의 값을 키로 이어받는다. 행마다 같은 (회계단위, 원가연월, 배부기준)이어야 한다
        triples = {(r.get("acc_unit_seq"), r.get("yyyymm"), r.get("basis_seq")) for r in rows
                   if r.get("_state") in ("A", "U", "D") and r.get("acc_unit_seq")}
        if len(triples) != 1:
            raise Invalid("한 번에 하나의 회계단위·원가연월·배부기준만 저장할 수 있습니다.")
        acc, ym, basis = next(iter(triples))
        _manual_basis(s, basis)
        assert_cost_open(s, acc, ym)
        self._check_existing_rows(s, ctx, rows, acc, ym, basis)
        kinds = {k: code("8007", k, session=s) for k in ("코스트센터", "프로젝트", "호기")}
        seen: set[tuple] = set()
        existing = {(v.from_cc_seq, v.target_kind, v.to_cc_seq, v.pjt_seq, v.unit_seq): v.basis_value_seq
                    for v in s.scalars(select(CoAllocBasisValue).where(CoAllocBasisValue.acc_unit_seq == acc, CoAllocBasisValue.yyyymm == ym,
                                                                      CoAllocBasisValue.basis_seq == basis))}
        resolved: dict[int, dict] = {}

        def validate(row: dict, i: int, e: Errors) -> None:
            kind = code_name(row.get("target_kind"), session=s)
            tseq = row.get("target_seq")
            to_cc = pjt = unit = None
            if kind == "코스트센터":
                cc = s.get(CoCostCenter, tseq)
                if cc is None or not cc.use_yn:
                    e.add("sheet1", i, "target_seq", "사용 중인 코스트센터를 고르십시오.")
                    return
                to_cc = tseq
            elif kind in ("프로젝트", "호기"):
                if kind == "호기":
                    u = s.get(PjUnit, tseq)
                    if u is None:
                        e.add("sheet1", i, "target_seq", "없는 호기입니다.")
                        return
                    pjt, unit = u.pjt_seq, u.unit_seq
                else:
                    pjt = tseq
                # 프로젝트 확정·호기 소속·프로젝트권한(02 8.3절). 권한 없음 403, 확정 전·완료 409는 그대로 올려 보낸다
                validate_project_ref(s, pjt, unit_seq=unit, user=ctx.user, new_input=False)
                found = services.find_cost_center(s, "프로젝트", pjt)
                if found is None:
                    e.add("sheet1", i, "target_seq", "이 프로젝트에는 코스트센터(활동센터)가 없습니다.")
                    return
                to_cc = found["cc_seq"]
            from_cc = row.get("from_cc_seq")
            if from_cc and s.get(CoCostCenter, from_cc) is None:
                e.add("sheet1", i, "from_cc_seq", "없는 코스트센터입니다.")
            val = row.get("basis_value")
            if val is None or Decimal(val) < 0:
                e.add("sheet1", i, "basis_value", "배부기준값은 0 이상이어야 합니다.")
            ident = (from_cc, row.get("target_kind"), to_cc, pjt, unit)
            if ident in seen or (existing.get(ident) not in (None, row.get("basis_value_seq"))):
                e.add("sheet1", i, "target_seq", "같은 보내는 코스트센터·받는 대상의 값이 이미 있습니다.")
            seen.add(ident)
            resolved[i] = {"to_cc_seq": to_cc, "pjt_seq": pjt, "unit_seq": unit}

        def before_delete(v: CoAllocBasisValue, i: int) -> None:
            if not v.is_manual:
                raise Conflict("자동 집계한 값은 이 화면에서 지울 수 없습니다.")

        def after_apply(v: CoAllocBasisValue, row: dict, i: int) -> None:
            # 회계단위·원가연월·배부기준은 `parent`가 새 행에 넣는다. 있는 행의 키 칸은 덮지 않는다
            v.is_manual = True
            for f, val in resolved.get(i, {}).items():
                setattr(v, f, val)

        # 시트의 target_seq는 DB 칸이 아니므로 apply가 건너뛴다. 풀어낸 칸은 after_apply가 넣는다
        # 키 칸(회계단위·원가연월·배부기준)은 새 행에서 apply가 옮기고, 있는 행의 키는 건드리지 않는다
        parent = {"acc_unit_seq": acc, "yyyymm": ym, "basis_seq": basis}
        saved = save_rows(s, CoAllocBasisValue, rows, parent=parent, fields=COLS, block="sheet1", serl=None, key=["basis_value_seq"],
                          validate=validate, before_delete=before_delete, after_apply=after_apply)
        return {"key": None, "message": f"저장했습니다({len(saved)}건)."}

    # ---------- 전월데이터복사 ----------
    def action_copy_prev(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        acc, ym, basis = _keys(getattr(ctx, "cond", None))
        _manual_basis(s, basis)
        assert_cost_open(s, acc, ym)
        if basis_value_count(s, acc, ym, basis):
            raise Conflict(f"{ym}에 이미 값이 있어 전월 데이터를 가져올 수 없습니다. 먼저 지우십시오.")
        prev = self._rows(s, ctx.user, acc, prev_ym(ym), basis)
        if not prev:
            raise Invalid(f"{prev_ym(ym)}에 넣은 값이 없습니다.")
        new = [{**{k: v for k, v in r.items() if k not in ("basis_value_seq", "updated_at")}, "_state": "A", "yyyymm": ym} for r in prev]
        return {"message": f"전월 데이터 {len(new)}건을 가져왔습니다. 저장해야 반영됩니다.", "rows": {"sheet1": new}}
