"""프로젝트재료자원조회(멀티) (ERP 02 5.6절 S34, 7.7절) — 조회 화면. 여러 프로젝트의 재료자원을 한 번에 보고 조달구분별로 다음 문서로 넘긴다.

- 왼쪽 시트는 조건(사업단위·프로젝트유형·프로젝트)에 맞는 확정 프로젝트, 오른쪽 시트는 그 프로젝트들의 재료자원이다. 오른쪽 조건(품명·품번·BOM레벨·조달구분·등록구분·진행구분)은
  [BOM조회]를 눌러 거른다(조회 버튼이 둘을 함께 새로 조회한다). 서버는 화면의 "선택"을 모르므로 조건에 맞는 모든 프로젝트의 행이 나온다. 프로젝트를 좁히려면 프로젝트 조건을 쓴다.
- 구매품여부·외주여부·생산의뢰여부는 조달구분(7010) 코드 플래그다. 잔량 = 총소요량 − 진행수량(저장된 값).
- Jump 규칙: 버튼마다 그 플래그가 켜진 고른 행만 넘기고, 받는 문서의 행에 원천(`PJBOM`, 프로젝트, 재료자원 행)·호기·예산과목을 남긴다.
  구매품 → 03 `FrmWPUPjtReq`(`pu.req_services.init_from_bom`), 사내제작 → 04 `FrmWPDReq`(`pd.req_services.init_from_bom`). 외주제작 → 외주계약요청은 2차라 버튼이 없다.
  확인필요·삭제 표시 행, 잔량이 없는 행은 받는 쪽 처리가 사유와 함께 거절한다. 한 번에 한 프로젝트의 행만 넘긴다.
- 아래 옵션 "호기별로 나누기"는 화면 틀에 머리 밖 옵션이 없어 시트의 `호기별로 나누기` 열(체크)로 둔다. 체크한 행은 호기번호가 비어 있으면 호기마다 한 줄(잔량 ÷ 호기수, 끝수는 마지막 호기)로 나눈다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code
from plant_common.screen import F, Jump, Layout, Screen, ScreenContext, Sheet, screen

from erp.lookups import fill_help

from ...da.models import DaItem
from .. import bom_services as bs
from .. import project_services as ps
from ..models import PjBom, PjProject
from .FrmWPJBom import fill_rows

PROJECT_COLS = [
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("pjt_name", "프로젝트", readonly=True, width=200),
    F("pjt_no", "프로젝트번호", readonly=True, width=130),
]
BOM_COLS = [
    F("pjt_seq", "프로젝트", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("pur_yn", "구매품여부", "check", readonly=True, width=60),
    F("outsrc_yn", "외주여부", "check", readonly=True, width=60),
    F("make_yn", "생산의뢰여부", "check", readonly=True, width=70),
    F("pjt_nm", "프로젝트", readonly=True, width=160),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("bom_level", "BOM레벨", readonly=True, width=80),
    F("std_item_yn", "표준품여부", "check", readonly=True, width=60),
    F("proc_cd", "조달구분", "code", major="7010", readonly=True, width=80),
    F("item_default_nm", "품목분류", readonly=True, width=150),
    F("item_nm", "품명", readonly=True, width=180),
    F("item_no", "품번", readonly=True, width=130),
    F("spec", "규격", readonly=True, width=120),
    F("pur_unit_seq", "구매단위", "help", help="unit", readonly=True, width=70),
    F("unit_seq", "호기번호", "help", help="pj_unit", readonly=True, width=130),
    F("budget_acct_seq", "예산과목", "help", help="pj_budget_acct", readonly=True, width=100),
    F("total_qty", "총소요량", "qty", readonly=True, width=90),
    F("progress_qty", "진행수량", "qty", readonly=True, width=90),
    F("remain_qty", "잔량", "qty", readonly=True, width=90),
    F("in_req_date", "입고요청일", "date", readonly=True, width=100),
    F("check_yn", "확인필요", "check", readonly=True, width=60),
    F("split_unit", "호기별로 나누기", "check", width=80),
    F("asset_seq", "품목자산분류", "int", hidden=True),
    F("class_s_seq", "품목소분류", "int", hidden=True),
    F("item_seq", "품목", "int", hidden=True),
    F("reg_kind_cd", "등록구분", "code", major="7009", readonly=True, hidden=True),
    F("progress_cd", "진행구분", "code", major="1019", readonly=True, hidden=True),
]


@screen("FrmWPJBomList")
class BomListScreen(Screen):
    name = "프로젝트재료자원조회(멀티)"
    kind = "조회"
    cond = [
        F("biz_unit_seq", "사업단위", "help", help="biz_unit", default="my_biz_unit"),
        F("type_seq", "프로젝트유형", "help", help="pj_type"),
        F("pjt_seq", "프로젝트", "help", help="pjt"),
        F("item_name", "품명"),
        F("item_no", "품번"),
        F("bom_level", "BOM레벨"),
        F("proc_cd", "조달구분", "code", major="7010"),
        F("reg_kind_cd", "등록구분", "code", major="7009"),
        F("progress_cd", "진행구분", "code", major="1019"),
    ]
    layout = Layout(left=["projects"], left_width=320)
    sheets = [
        Sheet(id="projects", label="프로젝트", key=["pjt_seq"], columns=PROJECT_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="bom", label="재료자원", key=["pjt_seq", "serl"], columns=BOM_COLS, row_add=False, row_delete=False),
    ]
    jumps = [
        Jump(id="to_pu", label="프로젝트구매요청입력", target="FrmWPUPjtReq", **{"from": "bom"}),
        Jump(id="to_pd", label="생산의뢰입력", target="FrmWPDReq", **{"from": "bom"}),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        q = select(PjProject).where(PjProject.is_current == True, PjProject.is_confirmed == True)  # noqa: E712
        vis = ps.visible_filter(s, ctx.user)
        if vis is not None:
            q = q.where(vis)
        for f in ("biz_unit_seq", "type_seq", "pjt_seq"):
            if cond.get(f):
                q = q.where(getattr(PjProject, f) == int(cond[f]))
        projects = list(s.scalars(q.order_by(PjProject.pjt_no)))
        proj_rows = [{"pjt_seq": p.pjt_seq, "pjt_name": p.pjt_name, "pjt_no": p.pjt_no} for p in projects]
        rows: list[dict] = []
        name, no = (cond.get("item_name") or "").strip(), (cond.get("item_no") or "").strip()
        lvl = (cond.get("bom_level") or "").strip()
        for p in projects:
            boms = bs.bom_rows(s, p.pjt_seq)
            items = {i.item_seq: i for i in s.scalars(select(DaItem).where(DaItem.item_seq.in_({b.item_seq for b in boms if b.item_seq} or [-1])))}
            for b in boms:
                it = items.get(b.item_seq)
                if name and name not in (it.item_name if it else ""):
                    continue
                if no and no not in (it.item_no if it else ""):
                    continue
                if lvl and not (b.bom_level == lvl or b.bom_level.startswith(lvl + ".")):
                    continue
                if cond.get("proc_cd") and b.proc_cd != cond["proc_cd"]:
                    continue
                if cond.get("reg_kind_cd") and b.reg_kind_cd != cond["reg_kind_cd"]:
                    continue
                if cond.get("progress_cd") and b.progress_cd != cond["progress_cd"]:
                    continue
                f = bs.proc_flags(s, b.proc_cd)
                d = {c.name: getattr(b, c.name, None) for c in BOM_COLS}
                d.update(pur_yn=f["purchase"], outsrc_yn=f["outsource"], make_yn=f["make"], remain_qty=bs.remain_qty(b),
                         split_unit=False)
                rows.append(d)
        fill_help(s, rows, "pjt_seq", "pjt")
        fill_rows(s, rows)
        for r in rows:  # 프로젝트 칸 이름은 `pjt_nm`(프로젝트명)·`pjt_cd`(프로젝트번호)
            r.setdefault("pjt_nm", None)
        return {"head": None, "sheets": {"projects": {"rows": proj_rows}, "bom": {"rows": rows}}}

    # ------------------------------------------------------------ Jump
    def jump_to_pu(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return {"init": bs.jump_pu(ctx.session, ctx.user, rows)}

    def jump_to_pd(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return {"init": bs.jump_pd(ctx.session, ctx.user, rows)}


_ = (code, PjBom)
