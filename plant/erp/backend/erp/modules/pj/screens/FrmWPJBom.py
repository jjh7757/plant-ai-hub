"""프로젝트재료자원등록 (ERP 02 5.6절 S33, 3.2·4.4·7.7절) — 머리(프로젝트) + 재료자원(BOM) 시트.

- 확정된 프로젝트만(규칙 1). BOM레벨은 `1`, `1.1`, `1.1.1`처럼 점으로 레벨링하고 위 레벨 행이 있어야 한다. 시트는 BOM레벨 순서다(왼쪽 트리는 이
  순서의 시트로 갈음한다, 공통 지시 "화면 틀이 못 그리는 것").
- 표준품(`std_item_yn`)은 품목을 고르고, 비표준품은 새 행의 품명·품번·품목분류(그 사업단위 품목생성기본값의 행)로 저장할 때 01 `create_item`을
  불러 프로젝트에 종속된 품목(`재료자원품목`)을 만든다. 조달구분이 사내제작이고 기본값에 공정흐름유형이 있으면 04 붙이기 처리도 부른다(규칙 2).
- 총소요량 = 기본소요량 × 제작대수 + 여유수량, 금액 = 총소요량 × 단가(규칙 3·4, 7.7절). 서버가 다시 계산한다. 단가를 비우면 03 구매단가를 넣는다.
- 진행수량·진행상태는 저장된 값을 보인다. 03·04가 요청을 저장·삭제·중단할 때 `pj.services.refresh_bom_progress`가 다시 센다(규칙 5).
  진행수량이 있는 행(또는 다른 문서가 쓴 행)을 고치면 수정여부·확인필요를 켜고 등록구분을 `변경`, 변경내역에 "수량 2 → 5, [구매요청 진행 건]"을 적는다.
  그런 행을 지우면 행을 남기고 삭제여부만 켠다.
- 조건의 상위품명·품명·품번은 [하위품목조회]를 조회조건으로 옮긴 것이고 합계 행이 총소요량·총금액이다. [소요량재계산]은 고른 행 아래의 제작대수를 다시 넣는다(처리 버튼, 저장은 사용자가).
  [재료자원가져오기]는 관련프로젝트의 BOM 구조를 새 행으로 붙인다(비어 있는 프로젝트에만).
- 만들지 않은 것: Unit BOM 가져오기(2차), PDM 연동, 도면 열기.
"""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict, Errors, Invalid, NotFound
from plant_common.screen import (
    Action, ChangeLog, F, Head, Jump, Screen, ScreenContext, Sheet, apply, save_rows, screen,
)

from erp.lookups import fill_help

from ...da.models import DaItem, DaItemAsset, DaItemClass
from .. import bom_services as bs
from .. import project_services as ps
from .. import services as pj
from ..models import PjBom, PjProject, PjUnit

HEAD = [
    F("pjt_seq", "프로젝트", "help", help="pjt", required=True, key_edit=True, width=3),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit", width=2),
    F("pjt_no", "프로젝트번호", readonly=True, width=2),
    F("plan_from", "계획시작일", "date", readonly=True),
    F("plan_to", "계획종료일", "date", readonly=True),
    F("type_seq", "프로젝트유형", "help", help="pj_type", readonly=True),
    F("resp_dept_seq", "책임부서", "help", help="dept", readonly=True),
    F("unit_count", "호기수", "int", readonly=True),
]

BOM_COLS = [
    F("pjt_seq", "프로젝트", "int", hidden=True, default="@head.pjt_seq"),
    F("serl", "순번", "int", hidden=True),
    F("parent_serl", "상위 행", "int", hidden=True, readonly=True),
    F("bom_level", "BOM레벨", required=True, width=90),
    F("std_item_yn", "표준품여부", "check", default=True, width=70),
    F("proc_cd", "조달구분", "code", major="7010", required=True, width=90),
    F("del_yn", "삭제여부", "check", width=60),
    F("mod_yn", "수정여부", "check", readonly=True, width=60),
    F("check_yn", "확인필요", "check", width=60),
    F("item_default_seq", "품목분류", "help", help="pj_item_default", width=170, help_ctx=["biz_unit_seq"],
      help_map={"asset_seq": "asset_seq", "class_s_seq": "class_s_seq"}),
    F("asset_seq", "품목자산분류", "int", hidden=True),
    F("class_s_seq", "품목소분류", "int", hidden=True),
    F("item_seq", "표준품 선택", "help", help="item", width=140),
    F("item_nm", "품명", width=180),
    F("item_no", "품번", width=130),
    F("spec", "규격", width=130),
    F("pur_unit_seq", "구매단위", "help", help="unit", required=True, width=80),
    F("base_qty", "기본소요량", "qty", required=True, width=90),
    F("make_cnt", "제작대수", "qty", width=80),
    F("spare_qty", "여유수량", "qty", width=80),
    F("total_qty", "총소요량", "qty", readonly=True, width=90),
    F("unit_price", "단가", "price", amount=True, width=90),
    F("amt", "금액", "amount", readonly=True, amount=True, width=100),
    F("budget_acct_seq", "예산과목", "help", help="pj_budget_acct", width=110),
    F("unit_seq", "호기번호", "help", help="pj_unit", help_ctx=["pjt_seq"], width=130),
    F("reg_kind_cd", "등록구분", "code", major="7009", readonly=True, width=70),
    F("in_req_date", "입고요청일", "date", width=100),
    F("out_req_date", "출고요청일", "date", width=100),
    F("progress_qty", "진행수량", "qty", readonly=True, width=90),
    F("progress_cd", "진행상태", "code", major="1019", readonly=True, width=70),
    F("change_note", "변경내역", readonly=True, width=220),
    F("note", "비고", width=140),
    F("dwg_url1", "도면URL1", width=140),
    F("dwg_url2", "도면URL2", width=140),
    F("from_kind", "원천", hidden=True, key_edit=True),
    F("from_seq", "원천 키", "int", hidden=True, key_edit=True),
    F("from_serl", "원천 행", "int", hidden=True, key_edit=True),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


def _project_head(s, p: PjProject) -> dict:
    h = {"pjt_seq": p.pjt_seq, "biz_unit_seq": p.biz_unit_seq, "pjt_no": p.pjt_no, "plan_from": p.plan_from, "plan_to": p.plan_to,
         "type_seq": p.type_seq, "resp_dept_seq": p.resp_dept_seq, "unit_count": p.unit_count}
    for f, k in (("pjt_seq", "pjt"), ("biz_unit_seq", "biz_unit"), ("type_seq", "pj_type"), ("resp_dept_seq", "dept")):
        fill_help(s, [h], f, k)
    return h


def fill_rows(s, rows: list[dict]) -> list[dict]:
    """코드도움 이름과 품목분류 이름(자산분류 / 소분류)을 채운다."""
    for f, k in (("item_seq", "item"), ("pur_unit_seq", "unit"), ("budget_acct_seq", "pj_budget_acct"), ("unit_seq", "pj_unit")):
        fill_help(s, rows, f, k)
    assets = {a.asset_seq: a.asset_name for a in s.scalars(select(DaItemAsset))}
    classes = {c.class_seq: c.class_name for c in s.scalars(select(DaItemClass))}
    for r in rows:
        r["item_default_nm"] = " / ".join(x for x in (assets.get(r.get("asset_seq")), classes.get(r.get("class_s_seq"))) if x) or None
        r["item_default_cd"] = r["item_default_nm"]
    return rows


def bom_row(b: PjBom) -> dict:
    return {f.name: getattr(b, f.name, None) for f in BOM_COLS}


def _sum_total(rows: list[dict]) -> dict:
    qty = sum((Decimal(str(r["total_qty"])) for r in rows if r.get("total_qty") is not None), Decimal(0))
    amt = sum((int(r["amt"]) for r in rows if r.get("amt") is not None), 0)
    return {"item_nm": "합계", "total_qty": qty, "amt": amt}


@screen("FrmWPJBom")
class BomScreen(Screen):
    name = "프로젝트재료자원등록"
    kind = "입력"
    cond = [
        F("biz_unit_seq", "사업단위", "help", help="biz_unit", default="my_biz_unit"),
        F("pjt_seq", "프로젝트", "help", help="pjt"),
    ]
    cond_more = [
        F("upper_name", "상위품명"),
        F("item_name", "품명"),
        F("item_no", "품번"),
    ]
    head = Head(key=["pjt_seq"], fields=HEAD)
    sheets = [Sheet(id="bom", label="재료자원", key=["pjt_seq", "serl"], columns=BOM_COLS, total_row=True)]
    jumps = [Jump(id="to_list", label="프로젝트재료자원조회(멀티)", target="FrmWPJBomList", **{"from": "head"})]
    actions = [
        Action(id="recalc", label="소요량재계산", need="rw", scope="rows", send=["sheets"],
               ask="고른 행 아래의 제작대수와 총소요량을 다시 계산하시겠습니까? 저장은 따로 누르십시오."),
        Action(id="copy_bom", label="재료자원가져오기", need="rw", scope="doc",
               params=[F("related_pjt_seq", "관련프로젝트", "help", help="pjt", required=True)]),
    ]
    change_log = None

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        p = self._find(ctx, cond, key)
        if p is None:
            return {"head": None, "sheets": {"bom": {"rows": []}}}
        rows = bs.bom_rows(s, p.pjt_seq)
        by_serl = {b.serl: b for b in rows}
        up = (cond.get("upper_name") or "").strip()
        name, no = (cond.get("item_name") or "").strip(), (cond.get("item_no") or "").strip()
        out = []
        items = {i.item_seq: i for i in s.scalars(select(DaItem).where(DaItem.item_seq.in_({b.item_seq for b in rows if b.item_seq} or [-1])))}
        for b in rows:
            it = items.get(b.item_seq)
            if name and name not in (it.item_name if it else ""):
                continue
            if no and no not in (it.item_no if it else ""):
                continue
            if up:
                parent = by_serl.get(b.parent_serl)
                pi = items.get(parent.item_seq) if parent else None
                if not (pi and up in pi.item_name):
                    continue
            out.append(bom_row(b))
        fill_rows(s, out)
        fill_help(s, out, "item_seq", "item")
        return {"head": _project_head(s, p), "sheets": {"bom": {"rows": out, "total": _sum_total(out)}}}

    def _find(self, ctx: ScreenContext, cond: dict, key: dict | None) -> PjProject | None:
        s = ctx.session
        seq = (key or {}).get("pjt_seq") or cond.get("pjt_seq")
        if seq:
            p = pj.current_project(s, int(seq))
            if p is None:
                raise NotFound("프로젝트가 없습니다. 다시 조회하십시오.")
            if not ps.can_see(s, p, ctx.user):
                from plant_common.errors import Forbidden

                raise Forbidden(f"프로젝트 {p.pjt_no}에 대한 권한이 없습니다.")
            return p
        q = select(PjProject).where(PjProject.is_current == True, PjProject.is_confirmed == True)  # noqa: E712
        vis = ps.visible_filter(s, ctx.user)
        if vis is not None:
            q = q.where(vis)
        if cond.get("biz_unit_seq"):
            q = q.where(PjProject.biz_unit_seq == int(cond["biz_unit_seq"]))
        return s.scalars(q.order_by(PjProject.pjt_seq.desc()).limit(1)).first()

    # ------------------------------------------------------------ 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = dict(head or {})
        if not head.get("pjt_seq"):
            raise bs.err("head", None, "pjt_seq", "프로젝트를 고르십시오.")
        pjt = int(head["pjt_seq"])
        p = pj.validate_project_ref(s, pjt, user=ctx.user, new_input=True)  # 규칙 1, 8.3절
        rows = [dict(r) for r in sheets.get("bom", [])]
        if not ctx.auth.can_amount:  # 가려서 받은 단가(null)로 기존 단가를 덮지 않는다
            for r in rows:
                r.pop("unit_price", None)
        existing = {b.serl: b for b in bs.bom_rows(s, pjt)}
        self._prepare(s, p, rows, existing)
        olds: dict[int, dict] = {}

        def validate(row: dict, i: int, errs: Errors) -> None:
            self._validate_row(s, p, row, i, errs, existing, olds)

        def before_delete(obj: PjBom, i: int) -> None:  # 소프트 삭제가 아닌 행만 온다(_prepare)
            pass

        def after_apply(obj: PjBom, row: dict, i: int) -> None:
            self._fill_row(s, p, obj, row, i, existing, olds)

        saved = save_rows(s, PjBom, rows, parent={"pjt_seq": pjt}, fields=BOM_COLS, block="bom", validate=validate,
                          before_delete=before_delete, after_apply=after_apply)
        s.flush()
        all_rows = bs.bom_rows(s, pjt)
        by_level = {b.bom_level: b for b in all_rows}
        for b in all_rows:  # 상위 행 연결
            up = by_level.get(bs.parent_level(b.bom_level) or "")
            b.parent_serl = up.serl if up else None
        s.flush()
        for b in saved:  # 수량이 바뀌면 진행상태(미진행·진행중·완료)가 달라질 수 있다
            if b in s and b.serl in existing:
                pj.refresh_bom_progress(s, pjt, b.serl)
        return {"key": {"pjt_seq": pjt}, "message": f"프로젝트 {p.pjt_no}의 재료자원을 저장했습니다."}

    def _prepare(self, s, p: PjProject, rows: list[dict], existing: dict[int, PjBom]) -> None:
        """레벨 검사(형식·중복·위 레벨·하위 행)와 지우기 방식 정하기. 진행수량이 있거나 다른 문서가 쓰는 행의 삭제는 삭제여부만 켠다."""
        errs = Errors()
        final: dict[object, str] = {serl: b.bom_level for serl, b in existing.items()}
        hard_deleted: dict[object, int] = {}
        for i, r in enumerate(rows):
            st = r.get("_state")
            if st == "D":
                serl = r.get("serl")
                b = existing.get(serl)
                if b is None:
                    continue
                pj.refresh_bom_progress(s, p.pjt_seq, serl)
                if Decimal(b.progress_qty or 0) > 0 or bs.is_referenced(s, p.pjt_seq, serl):
                    r["_state"] = "U"  # 행을 지우지 않고 삭제여부만 켠다(S33 규칙 5)
                    r["del_yn"] = True
                    r["_soft_delete"] = True
                else:
                    final.pop(serl, None)
                    hard_deleted[serl] = i
            elif st in ("A", "U"):
                lvl = (r.get("bom_level") or "").strip()
                try:
                    bs.parse_level(lvl)
                except ValueError:
                    errs.add("bom", i, "bom_level", "BOM레벨은 '.'으로 레벨링합니다. 예) 1 / 1.1 / 1.1.1")
                    continue
                r["bom_level"] = lvl
                final[serl if (serl := r.get("serl")) and st == "U" else ("new", i)] = lvl
        seen: dict[str, object] = {}
        for k, lvl in final.items():
            if lvl in seen:
                idx = next((j for j, r in enumerate(rows) if (r.get("serl") == k if not isinstance(k, tuple) else j == k[1])), None)
                errs.add("bom", idx, "bom_level", f"BOM레벨 {lvl}이(가) 중복됩니다.")
            seen[lvl] = k
        levels = set(final.values())
        deleted_levels = {existing[serl].bom_level for serl in hard_deleted}
        for k, lvl in final.items():
            up = bs.parent_level(lvl)
            if up and up not in levels and up not in deleted_levels:  # 지운 행의 하위 행은 아래에서 따로 알린다
                idx = next((j for j, r in enumerate(rows) if (r.get("serl") == k if not isinstance(k, tuple) else j == k[1])), None)
                errs.add("bom", idx, "bom_level", f"위 레벨 {up} 행이 없습니다.")
        for serl, i in hard_deleted.items():
            lvl = existing[serl].bom_level
            if any(x.startswith(lvl + ".") for x in levels):
                errs.add("bom", i, "bom_level", f"하위 행이 있어 {lvl} 행을 지울 수 없습니다. 하위 행을 먼저 지우십시오.")
        errs.raise_if_any()

    def _validate_row(self, s, p: PjProject, row: dict, i: int, errs: Errors, existing: dict[int, PjBom], olds: dict) -> None:
        state = row["_state"]
        old = existing.get(row.get("serl")) if state == "U" else None
        if old is not None:
            olds[old.serl] = {"total": Decimal(old.total_qty or 0), "unit": old.unit_seq, "item": old.item_seq,
                              "referenced": Decimal(old.progress_qty or 0) > 0 or bs.is_referenced(s, p.pjt_seq, old.serl)}
        if row.get("_soft_delete"):
            return
        std = bool(row.get("std_item_yn"))
        if old is not None and std != bool(old.std_item_yn):
            errs.add("bom", i, "std_item_yn", "표준품여부는 저장한 뒤 바꿀 수 없습니다.")
        for f, label in (("base_qty", "기본소요량"), ("make_cnt", "제작대수"), ("spare_qty", "여유수량")):
            if row.get(f) is not None and Decimal(row[f]) < 0:
                errs.add("bom", i, f, f"{label}은(는) 0 이상이어야 합니다.")
        if row.get("unit_seq"):
            u = s.get(PjUnit, int(row["unit_seq"]))
            if u is None or u.pjt_seq != p.pjt_seq:
                errs.add("bom", i, "unit_seq", "이 프로젝트의 호기가 아닙니다.")
        if state == "A":
            if std:
                if not row.get("item_seq"):
                    errs.add("bom", i, "item_seq", "표준품은 품목을 고르십시오.")
            else:
                if not (row.get("item_nm") or "").strip():
                    errs.add("bom", i, "item_nm", "비표준품은 품명을 적으십시오.")
                if not (row.get("item_no") or "").strip():
                    errs.add("bom", i, "item_no", "비표준품은 품번을 적으십시오.")
                if bs.item_default_of(s, p.biz_unit_seq, row.get("asset_seq"), row.get("class_s_seq")) is None:
                    errs.add("bom", i, "item_default_seq", "품목분류는 이 사업단위 품목생성기본값에 있는 (자산분류, 소분류)만 고를 수 있습니다.")
        elif old is not None and not std and old.item_seq:
            it = s.get(DaItem, old.item_seq)
            if it is not None and ((row.get("item_no") or it.item_no).strip() != it.item_no
                                   or (row.get("item_nm") or it.item_name).strip() != it.item_name):
                errs.add("bom", i, "item_no", "품목을 만든 뒤에는 품명·품번을 바꿀 수 없습니다. 규격만 고칩니다.")

    def _fill_row(self, s, p: PjProject, obj: PjBom, row: dict, i: int, existing: dict[int, PjBom], olds: dict) -> None:
        is_new = row["_state"] == "A"
        by_level = {b.bom_level: b for b in bs.bom_rows(s, p.pjt_seq) if b is not obj}
        obj.bom_level = row["bom_level"]
        if row.get("_soft_delete"):
            obj.del_yn = True
            return
        errs = Errors()
        if is_new:
            obj.std_item_yn = bool(row.get("std_item_yn"))
            obj.pjt_seq = p.pjt_seq
            if obj.std_item_yn:
                it = s.get(DaItem, int(row["item_seq"]))
                if it is None:
                    errs.add("bom", i, "item_seq", "없는 품목입니다.")
                    errs.raise_if_any()
                if why := pj.stopped_item_message(s, it.item_seq):
                    errs.add("bom", i, "item_seq", why)
                    errs.raise_if_any()
                obj.item_seq = it.item_seq
            else:
                d = bs.item_default_of(s, p.biz_unit_seq, row.get("asset_seq"), row.get("class_s_seq"))
                try:
                    obj.item_seq = bs.create_row_item(
                        s, p, proc_cd=obj.proc_cd, asset_seq=d.asset_seq, class_s_seq=d.class_s_seq,
                        item_no=row["item_no"].strip(), item_name=row["item_nm"].strip(), spec=row.get("spec"), d=d)
                except Invalid as e:
                    errs.add("bom", i, "item_no", f"품목을 만들지 못했습니다: {e.message}")
                    errs.raise_if_any()
                if not obj.pur_unit_seq:
                    obj.pur_unit_seq = d.stock_unit_seq
                elif obj.pur_unit_seq != d.stock_unit_seq:
                    errs.add("bom", i, "pur_unit_seq", "비표준품의 구매단위는 기준단위(품목생성기본값의 재고단위)와 같아야 합니다.")
                    errs.raise_if_any()
        it = s.get(DaItem, obj.item_seq) if obj.item_seq else None
        if it is not None:  # 표준품이면 분류·규격 기본값은 품목의 것(회색으로 보인다)
            obj.asset_seq, obj.class_s_seq = it.asset_seq, it.class_s_seq
            if not obj.spec:
                obj.spec = it.spec
            if not obj.pur_unit_seq:
                obj.pur_unit_seq = it.purchase_unit_seq or it.base_unit_seq
        if not obj.pur_unit_seq:
            errs.add("bom", i, "pur_unit_seq", "구매단위는 필수 항목입니다.")
        errs.raise_if_any()
        # 수량·금액 (7.7절)
        if obj.make_cnt is None:
            obj.make_cnt = bs.default_make_cnt(p, obj.bom_level, by_level)
        obj.spare_qty = obj.spare_qty if obj.spare_qty is not None else Decimal(0)
        if obj.unit_price is None and (is_new or "unit_price" in row):
            obj.unit_price = bs.default_price(s, obj.item_seq, obj.pur_unit_seq)
        obj.total_qty = bs.calc_total(obj.base_qty, obj.make_cnt, obj.spare_qty)
        obj.amt = bs.calc_amt(obj.total_qty, obj.unit_price)
        if is_new:
            obj.reg_kind_cd = code("7009", "최초", session=s)
            obj.progress_qty = Decimal(0)
            obj.progress_cd = code("1019", "미진행", session=s)
            obj.del_yn = bool(row.get("del_yn"))
            obj.mod_yn = False
            if not row.get("from_kind"):
                obj.from_kind = obj.from_seq = obj.from_serl = None
        else:
            o = olds.get(obj.serl)
            if o and o["referenced"] and (o["total"], o["unit"], o["item"]) != (Decimal(obj.total_qty), obj.unit_seq, obj.item_seq):
                bs.mark_changed(s, obj, o["total"], o["unit"], o["item"])

    # ------------------------------------------------------------ 삭제
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        pjt = int(key["pjt_seq"])
        p = pj.validate_project_ref(s, pjt, user=ctx.user, new_input=True)
        rows = bs.bom_rows(s, pjt)
        for b in rows:
            pj.refresh_bom_progress(s, pjt, b.serl)
            if Decimal(b.progress_qty or 0) > 0 or bs.is_referenced(s, pjt, b.serl):
                raise Conflict(f"재료자원 행 {b.bom_level}을(를) 원천으로 한 요청이 있어 전체를 지울 수 없습니다. 행마다 삭제여부를 켜십시오.")
        for b in rows:
            s.delete(b)
        s.flush()
        return {"message": f"프로젝트 {p.pjt_no}의 재료자원 {len(rows)}행을 지웠습니다."}

    # ------------------------------------------------------------ 처리 버튼
    def action_recalc(self, ctx: ScreenContext, key, rows, params) -> dict:
        """[소요량재계산]: 고른 행 아래의 제작대수 = 바로 위 행의 기본소요량 × 제작대수. 화면에서 고친 값(저장 전)을 먼저 얹어 계산한다."""
        s = ctx.session
        picked = [r for r in rows if r.get("bom_level")]
        if not picked:
            raise Invalid("다시 계산할 행(상위 행)을 고르십시오.")
        pjt = int(picked[0].get("pjt_seq") or 0)
        if not pjt:
            raise Invalid("프로젝트를 먼저 조회하십시오.")
        pj.validate_project_ref(s, pjt, user=ctx.user, new_input=True)
        view = {b.serl: SimpleNamespace(pjt_seq=b.pjt_seq, serl=b.serl, bom_level=b.bom_level, base_qty=b.base_qty, make_cnt=b.make_cnt,
                                        spare_qty=b.spare_qty, total_qty=b.total_qty, unit_price=b.unit_price, amt=b.amt)
                for b in bs.bom_rows(s, pjt)}
        extra: list[SimpleNamespace] = []
        for r in (ctx.sheets or {}).get("bom", []):  # 저장 전 변경
            if r.get("_state") == "U" and r.get("serl") in view:
                v = view[r["serl"]]
                for f in ("bom_level", "base_qty", "make_cnt", "spare_qty", "unit_price"):
                    if f in r:
                        setattr(v, f, r[f])
            elif r.get("_state") == "A" and r.get("bom_level"):
                extra.append(SimpleNamespace(pjt_seq=pjt, serl=None, bom_level=r["bom_level"], base_qty=r.get("base_qty"),
                                             make_cnt=r.get("make_cnt"), spare_qty=r.get("spare_qty"), total_qty=None,
                                             unit_price=r.get("unit_price"), amt=None))
        everyone = list(view.values()) + extra
        changed: dict[int, SimpleNamespace] = {}
        for r in picked:
            for v in bs.recalc_below(everyone, r["bom_level"]):
                if v.serl is not None:
                    changed[v.serl] = v
        patch = [{"pjt_seq": pjt, "serl": v.serl, "make_cnt": v.make_cnt, "total_qty": v.total_qty, "amt": v.amt}
                 for v in changed.values()]
        return {"message": f"{len(patch)}개 행을 다시 계산했습니다. 저장하면 반영됩니다.", "patch": {"sheets": {"bom": patch}}}

    def action_copy_bom(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        pjt = int((key or {}).get("pjt_seq") or 0)
        if not pjt:
            raise Invalid("프로젝트를 먼저 조회하십시오.")
        p = pj.validate_project_ref(s, pjt, user=ctx.user, new_input=True)
        src = int(params["related_pjt_seq"])
        if src == pjt:
            raise Invalid("같은 프로젝트에서는 가져올 수 없습니다.")
        if pj.current_project(s, src) is None:
            raise NotFound("관련프로젝트가 없습니다.")
        if not pj.has_project_access(s, src, ctx.user):
            from plant_common.errors import Forbidden

            raise Forbidden("관련프로젝트에 대한 권한이 없습니다.")
        if s.scalars(select(PjBom.serl).where(PjBom.pjt_seq == pjt).limit(1)).first() is not None:
            raise Conflict("이미 재료자원이 있는 프로젝트에는 가져올 수 없습니다. 비어 있는 프로젝트에서 가져오십시오.")
        new_rows = bs.copy_rows(s, src, p)
        if not new_rows:
            raise Conflict("관련프로젝트에 가져올 재료자원이 없습니다.")
        fill_rows(s, new_rows)
        fill_help(s, new_rows, "item_seq", "item")
        for r in new_rows:
            r["item_nm"], r["item_no"] = r.get("item_nm"), r.get("item_no")
        return {"message": f"{len(new_rows)}개 행을 가져왔습니다. 저장하면 반영됩니다.", "rows": {"bom": new_rows}}

    # ------------------------------------------------------------ Jump
    def jump_to_list(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else {}
        return {"cond": {"pjt_seq": r.get("pjt_seq")} if r.get("pjt_seq") else {}}


_ = apply
