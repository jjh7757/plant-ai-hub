"""원가계정범위등록 (ERP 06 5.4절, 3.4절) — 시트 둘.

- 시트 `scope` `재무제표 종류별 원가계정 범위설정`: 재무제표종류명, 원가명세서 구조명, 노무비계정(항목종류, 재무제표항목), 경비계정(항목종류, 재무제표항목).
  재무제표항목은 06 `co_profit_struct_row`(재무제표 양식)의 항목이고, 그 항목 아래 매단 계정이 범위가 된다(5.4절 규칙).
  1차는 제조원가명세서 한 줄이다(손익계산서의 판매관리비계정·수익성분석의 매출액계정은 2차). 종류·구조는 시스템이 주므로 더하고 지우지 못하고,
  노무비계정·경비계정이 가리키는 재무제표항목만 바꾼다.
- 시트 `mat` `원가 재료비 계정설정`: 계정과목명*, 비용구분*. 행을 더하면 그 계정을 양식(제조원가명세서)의 재료비 항목 아래에도 매단다(seed와 같다).
  원가계정으로 이미 등록된 계정은 범위에서 뺄 수 없다(원가계정등록에서 먼저 취소).
- 화면 틀의 시트 열은 행마다 선택지를 줄 수 있는 칸(`type_from`)으로 재무제표항목을 고른다(선택지는 그 구조의 합계 항목).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Conflict, Errors, Forbidden
from plant_common.screen import ChangeLog, F, Screen, ScreenContext, Sheet, check_updated_at, save_rows, screen

from ....lookups import fill_help
from ...ac.models import AcAccount
from ..master_services import (FS_COST, accounts_under, default_struct, hang_account, material_parent_row, scope_rows,
                               unhang_account)
from ..models import CoAcctScope, CoCostAcct, CoProfitStructRow

SCOPE_COLS = [
    F("fs_kind", "재무제표종류명", readonly=True, width=130),
    F("struct_seq", "원가명세서 구조", "int", hidden=True),
    F("struct_nm", "원가명세서 구조명", readonly=True, width=190),
    F("labor_scope_seq", "노무비계정", "int", hidden=True),
    F("labor_kind", "노무비계정 항목종류", readonly=True, width=120),
    F("labor_row", "노무비계정 재무제표항목", width=170, type_from="cell_type", options_from="cell_options"),
    F("exp_scope_seq", "경비계정", "int", hidden=True),
    F("exp_kind", "경비계정 항목종류", readonly=True, width=120),
    F("exp_row", "경비계정 재무제표항목", width=170, type_from="cell_type", options_from="cell_options"),
    F("cell_type", "입력 종류", hidden=True, readonly=True),
    F("cell_options", "선택지", hidden=True, readonly=True),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
MAT_COLS = [
    F("scope_seq", "범위", "int", hidden=True),
    F("acct_seq", "계정과목명", "help", help="co_account", required=True, key_edit=True, width=200),
    F("cost_type", "비용구분", "code", major="3001", required=True, width=90),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


def _item_options(s, struct_seq: int) -> list[dict]:
    rows = s.scalars(select(CoProfitStructRow).where(CoProfitStructRow.struct_seq == struct_seq, CoProfitStructRow.item_kind == "재무제표항목",
                                                    CoProfitStructRow.calc_type == "트리하위합계").order_by(CoProfitStructRow.sort_no))
    return [{"value": str(r.row_seq), "label": r.item_name} for r in rows]


@screen("FrmWCOAcctScope")
class AcctScopeScreen(Screen):
    name = "원가계정범위등록"
    kind = "입력"
    buttons = ["query", "save", "delete_row"]
    sheets = [
        Sheet(id="scope", label="재무제표 종류별 원가계정 범위설정", key=["fs_kind"], columns=SCOPE_COLS, row_add=False, row_delete=False),
        Sheet(id="mat", label="원가 재료비 계정설정", key=["scope_seq"], columns=MAT_COLS),
    ]
    change_log = ChangeLog(tables=["co_acct_scope", "co_profit_struct_row"], key="scope_seq")

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        st = default_struct(s, FS_COST)
        scope = []
        if st is not None:
            labor = (scope_rows(s, FS_COST, "노무비계정") or [None])[0]
            exp = (scope_rows(s, FS_COST, "경비계정") or [None])[0]
            scope.append({
                "fs_kind": FS_COST, "struct_seq": st.struct_seq, "struct_nm": st.form_name,
                "labor_scope_seq": labor.scope_seq if labor else None, "labor_kind": "재무제표항목",
                "labor_row": str(labor.fs_row_seq) if labor and labor.fs_row_seq else None,
                "exp_scope_seq": exp.scope_seq if exp else None, "exp_kind": "재무제표항목",
                "exp_row": str(exp.fs_row_seq) if exp and exp.fs_row_seq else None,
                "cell_type": "select", "cell_options": _item_options(s, st.struct_seq),
                "updated_at": max((x.updated_at for x in (labor, exp) if x and x.updated_at), default=None)})
        mat = []
        for sc in scope_rows(s, FS_COST, "재료비"):
            mat.append({"scope_seq": sc.scope_seq, "acct_seq": sc.acct_seq, "cost_type": sc.cost_type, "updated_at": sc.updated_at})
        fill_help(s, mat, "acct_seq", "co_account")
        return {"head": None, "sheets": {"scope": {"rows": scope}, "mat": {"rows": mat}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = Errors()
        st = default_struct(s, FS_COST)
        n_scope = 0
        for i, r in enumerate(sheets.get("scope", [])):
            if r.get("_state") in ("A", "D"):
                raise Forbidden("재무제표 종류별 범위는 시스템이 주는 행이라 더하거나 지울 수 없습니다.")
            if r.get("_state") != "U":
                continue
            if r.get("fs_kind") != FS_COST or st is None:
                errs.add("scope", i, "fs_kind", "1차는 제조원가명세서의 범위만 다룹니다.")
                continue
            valid = {o["value"] for o in _item_options(s, st.struct_seq)}
            before = len(errs.items)
            picks = {}
            for f, scope_f in (("labor_row", "labor_scope_seq"), ("exp_row", "exp_scope_seq")):
                v = r.get(f)
                if v in (None, "") or str(v) not in valid:
                    errs.add("scope", i, f, "이 구조의 재무제표항목(합계 항목)을 고르십시오.")
                    continue
                sc = s.get(CoAcctScope, r.get(scope_f))
                if sc is None or sc.fs_kind != FS_COST:
                    errs.add("scope", i, f, "범위 행이 없습니다. 다시 조회하십시오.")
                    continue
                check_updated_at(sc, r.get("updated_at"))
                picks[f] = (sc, int(v))
            if len(picks) == 2 and picks["labor_row"][1] == picks["exp_row"][1]:
                errs.add("scope", i, "exp_row", "노무비계정과 경비계정은 서로 다른 재무제표항목이어야 합니다.")
            if len(errs.items) > before:
                continue
            for f, (sc, row_seq) in picks.items():
                if sc.fs_row_seq != row_seq:
                    sc.fs_row_seq = row_seq
                    n_scope += 1
        errs.raise_if_any()

        mat_rows = sheets.get("mat", [])
        parent = material_parent_row(s, st) if st is not None else None

        def validate(row: dict, i: int, e: Errors) -> None:
            if row.get("_state") == "A":
                acct = s.get(AcAccount, row.get("acct_seq"))
                if acct is None:
                    e.add("mat", i, "acct_seq", "없는 계정과목입니다.")
                    return
                if any(sc.acct_seq == acct.acct_seq for sc in scope_rows(s, FS_COST, "재료비")):
                    e.add("mat", i, "acct_seq", f"{acct.acct_name}은(는) 이미 재료비 계정입니다.")
                if st is not None and any(x.acct_seq == acct.acct_seq for sc in scope_rows(s, FS_COST, "노무비계정") + scope_rows(s, FS_COST, "경비계정")
                                          for x in accounts_under(s, st.struct_seq, sc.fs_row_seq or -1)):
                    e.add("mat", i, "acct_seq", f"{acct.acct_name}은(는) 노무비·경비계정 범위에 들어 있습니다.")

        def before_delete(sc: CoAcctScope, i: int) -> None:
            reg = s.scalars(select(CoCostAcct).where(CoCostAcct.acct_seq == sc.acct_seq)).first()
            if reg is not None:
                raise Conflict(f"{reg.cost_acct_name}은(는) 원가계정으로 등록되어 있어 범위에서 뺄 수 없습니다. 원가계정등록에서 먼저 취소하십시오.")
            if st is not None:
                unhang_account(s, st, parent, sc.acct_seq)

        saved = save_rows(s, CoAcctScope, mat_rows, parent={"fs_kind": FS_COST, "scope_kind": "재료비",
                                                           "struct_seq": st.struct_seq if st else None},
                          fields=MAT_COLS, block="mat", serl=None, key=["scope_seq"], validate=validate, before_delete=before_delete)
        for sc in saved:
            acct = s.get(AcAccount, sc.acct_seq)
            if st is not None and parent is not None and acct is not None:
                hang_account(s, st, parent, acct)
        s.flush()
        return {"key": None, "message": f"저장했습니다(범위 {n_scope}건, 재료비 계정 {len(saved)}건)."}
