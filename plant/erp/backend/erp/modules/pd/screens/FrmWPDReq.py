"""생산의뢰입력 (ERP 04 5.3.1절, 7.1·7.2절) — 머리 + 시트 입력 화면.

- 조회: `key`가 있으면 그 의뢰, 없으면 조건(사업단위·생산의뢰번호)에 맞는 가장 최근 한 건. 권한 없는 프로젝트의 행은 뺀다(7.1절).
- 저장 규칙:
  * 02 재료자원조회(멀티)의 Jump로 열린 행(`from_kind = 'PJBOM'`)은 프로젝트·품목·BOM레벨을 재료자원에서 다시 가져온다. 의뢰수량 합계가
    재료자원 총소요량을 넘으면 경고만 하고 저장한다(7.2절).
  * 프로젝트를 지정한 행은 `validate_project_ref`(확정 프로젝트만·프로젝트 데이터 권한·호기가 그 프로젝트의 것). 프로젝트를 비운 행은
    표준품 의뢰다. 이미 있던 행이 프로젝트·호기를 그대로 두면 완료·중단 프로젝트라도 고칠 수 있다(7.1절, 진행 중인 문서).
  * 진행상태(7.2절)는 서버가 계획수량으로 다시 정한다. 사용자가 `중단`을 고르면 중단, 다른 값으로 바꾸면 중단 해제.
  * 계획에 쓰인 행은 삭제할 수 없고, 비고·진행상태(중단)만 고칠 수 있다(5.3.1절).
  * 저장·행삭제·삭제·중단 때 같은 트랜잭션에서 02의 재료자원 진행수량 갱신 처리를 부른다(7.2절).
- 단위는 품목의 기준단위만 쓴다(`NEEDS.md`·보고: 계획·작업지시가 기준단위 수량이라 환산을 피하려 정한 것) [자체].
- 번호: `PD_REQ`(YYYYMMDD + 4자리). 자동생성이 꺼져 있으면 사람이 넣은 번호의 중복만 검사한다.
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict, Errors, NotFound
from plant_common.numbering import next_no
from plant_common.screen import (
    ChangeLog, F, Head, Jump, Screen, ScreenContext, Sheet, apply, check_updated_at, save_rows, screen,
)

from ....lookups import fill_help
from ...pj import services as pj
from ...pj.models import PjBom, PjWbs
from .. import plan_services, req_services
from ..models import PdReq, PdReqRow
from ..req_services import FROM_BOM, bom_key, fill_req_rows, has_plan, progress_of, project_visible, refresh_bom_keys
from ..services import req_progress_total

HEAD = [
    F("req_seq", "생산의뢰", "int", hidden=True),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
    F("req_date", "의뢰일", "date", required=True, default="today"),
    F("req_no", "생산의뢰번호", key_edit=True),  # 자동 채번. 자동생성이 꺼진 설정에서만 새 문서에 넣는다
    F("req_dept_seq", "의뢰부서", "help", help="dept", required=True, default="my_dept"),
    F("req_emp_seq", "의뢰담당자", "help", help="emp", required=True, default="my_emp"),
    F("remark", "특이사항", "textarea", width=6),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
ITEM_COLS = [
    F("req_seq", "생산의뢰", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("pjt_seq", "프로젝트", "help", help="pjt", width=160),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_seq", "호기품명", "help", help="pj_unit", help_ctx=["pjt_seq"], width=130,
      help_map={"pj_unit_seq": "unit_seq", "pj_unit_cd": "pj_unit_no", "pj_unit_nm": "unit_nm"}),
    F("pj_unit_no", "호기품번", readonly=True, width=120),
    F("wbs_key", "WBS키", hidden=True),
    F("wbs_name", "WBS", readonly=True, width=140),
    F("item_seq", "품명", "help", help="item", required=True, width=180,
      help_map={"item_seq": "item_seq", "item_no": "item_no", "item_nm": "item_nm", "spec": "spec"}),
    F("item_no", "품번", readonly=True, width=120),
    F("spec", "규격", readonly=True, width=140),
    F("unit_cd", "단위", "help", help="unit", required=True, width=80,
      help_map={"unit_seq": "unit_cd", "unit_cd": "unit_cd_cd", "unit_nm": "unit_cd_nm"}),
    F("req_qty", "의뢰수량", "qty", required=True, width=100),
    F("due_date", "완료요청일", "date", required=True, width=110),
    F("plan_qty", "계획수량", "qty", readonly=True, width=100),
    F("progress", "진행상태", "code", major="6016", width=80),
    F("bom_level", "BOM레벨", readonly=True, width=90),
    F("from_kind", "원천", hidden=True, key_edit=True),
    F("from_seq", "원천 키", "int", hidden=True, key_edit=True),
    F("from_serl", "원천 행", "int", hidden=True, key_edit=True),
    F("remark", "비고", width=160),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
# 계획에 쓰인 행에서 고칠 수 없는 칸(5.3.1절 "계획에 쓰인 행은 수정·삭제하지 않는다")
LOCKED_WITH_PLAN = ("pjt_seq", "unit_seq", "wbs_key", "item_seq", "unit_cd", "req_qty", "due_date")


@screen("FrmWPDReq")
class ReqScreen(Screen):
    name = "생산의뢰입력"
    kind = "입력"
    cond = [F("biz_unit_seq", "사업단위", "help", help="biz_unit"), F("req_no", "생산의뢰번호")]
    head = Head(key=["req_seq"], fields=HEAD)
    sheets = [Sheet(id="items", label="생산의뢰 품목", key=["req_seq", "serl"], columns=ITEM_COLS)]
    jumps = [Jump(id="to_plan", label="주간생산계획입력", target="FrmWPDPlan", **{"from": "items"})]
    change_log = ChangeLog(tables=["pd_req", "pd_req_row"], key="req_seq")

    def change_log_check(self, s, user, table: str, key: str) -> None:
        """변경내역도 문서의 행 프로젝트 전부에 권한이 있어야 본다(7.1절)."""
        from plant_common.errors import Forbidden

        try:
            seq = int(str(key).split(",")[0])
        except ValueError:
            raise Forbidden("이 키의 변경내역은 볼 수 없습니다.") from None
        req_services.assert_doc_access(s, user, PdReqRow, "req_seq", seq)

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("req_seq"):
            r = s.get(PdReq, int(key["req_seq"]))
            if r is not None:  # 권한 없는 프로젝트의 행이 든 문서는 머리째 숨긴다(7.1·8.3절)
                req_services.assert_doc_access(s, ctx.user, PdReqRow, "req_seq", r.req_seq)
        else:
            q = select(PdReq).order_by(PdReq.req_date.desc(), PdReq.req_seq.desc())
            if (dv := req_services.doc_visible(s, ctx.user, PdReq, "req_seq", PdReqRow)) is not None:
                q = q.where(dv)
            if cond.get("biz_unit_seq"):
                q = q.where(PdReq.biz_unit_seq == cond["biz_unit_seq"])
            if cond.get("req_no"):
                q = q.where(PdReq.req_no == cond["req_no"])
            r = s.scalars(q.limit(1)).first()
        if r is None:
            return {"head": None, "sheets": {"items": {"rows": []}}}
        head = {f.name: getattr(r, f.name, None) for f in HEAD}
        for f, k in (("biz_unit_seq", "biz_unit"), ("req_dept_seq", "dept"), ("req_emp_seq", "emp")):
            fill_help(s, [head], f, k)
        q = select(PdReqRow).where(PdReqRow.req_seq == r.req_seq).order_by(PdReqRow.serl)
        if (vis := project_visible(s, ctx.user, PdReqRow.pjt_seq)) is not None:
            q = q.where(vis)
        rows = [{c.name: getattr(x, c.name, None) for c in ITEM_COLS} for x in s.scalars(q)]
        fill_req_rows(s, rows)
        return {"head": head, "sheets": {"items": {"rows": rows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = dict(head or {})
        rows = sheets.get("items", [])
        is_new = not head.get("req_seq")
        r = PdReq() if is_new else s.get(PdReq, int(head["req_seq"]))
        if r is None:
            raise NotFound("생산의뢰가 없습니다. 다시 조회하십시오.")
        if not is_new:  # 문서에 이미 있는 행 전부의 프로젝트 권한(머리 저장·행 수정·행 삭제 모두, 7.1·8.3절)
            req_services.assert_doc_access(s, ctx.user, PdReqRow, "req_seq", r.req_seq)
        check_updated_at(r, head.get("updated_at"))
        apply(r, head, HEAD, is_new=is_new)
        errs = Errors()
        if is_new:
            no = next_no("PD_REQ", r.req_date, session=s)
            if no is None:  # 자동생성이 꺼진 설정: 사람이 넣은 번호의 중복만 본다
                no = (head.get("req_no") or "").strip()
                if not no:
                    errs.add("head", None, "req_no", "생산의뢰번호를 넣으십시오(자동 채번이 꺼져 있습니다).")
                elif s.scalars(select(PdReq).where(PdReq.req_no == no)).first():
                    errs.add("head", None, "req_no", f"생산의뢰번호 {no}가 이미 있습니다.")
            errs.raise_if_any()
            r.req_no = no
            s.add(r)
        s.flush()

        stopped = code("6016", "중단", session=s)
        bom_keys: set[tuple[int, int]] = set()

        def validate(row: dict, i: int, errs: Errors) -> None:
            self._validate_row(ctx, r, row, i, errs)

        def before_delete(obj: PdReqRow, i: int) -> None:
            if has_plan(s, obj.req_seq, obj.serl):
                raise Conflict(f"계획에 쓰인 행은 삭제할 수 없습니다(행 {obj.serl}). 생산계획을 먼저 지우십시오.")
            if k := bom_key(obj):
                bom_keys.add(k)

        def after_apply(obj: PdReqRow, row: dict, i: int) -> None:
            if row["_state"] == "A":
                obj.biz_unit_seq = r.biz_unit_seq
                obj.plan_qty = Decimal(0)
                obj.from_kind = row.get("from_kind") or None
                obj.from_seq = row.get("from_seq") or None
                obj.from_serl = row.get("from_serl") or None
                if obj.from_kind == FROM_BOM:  # 프로젝트·품목·BOM레벨은 재료자원이 정한다(5.3.1절)
                    bom = s.get(PjBom, (obj.from_seq, obj.from_serl))
                    obj.pjt_seq, obj.item_seq, obj.bom_level = bom.pjt_seq, bom.item_seq, bom.bom_level
                    if bom.unit_seq:
                        obj.unit_seq = bom.unit_seq
            obj.progress = progress_of(s, obj.req_qty, obj.plan_qty, stopped=row.get("progress") == stopped)
            if k := bom_key(obj):
                bom_keys.add(k)

        saved = save_rows(s, PdReqRow, rows, parent={"req_seq": r.req_seq}, fields=ITEM_COLS, block="items",
                          validate=validate, before_delete=before_delete, after_apply=after_apply)
        s.flush()
        warns = self._over_total_warnings(s, saved)
        refresh_bom_keys(s, bom_keys)
        msg = f"저장했습니다. 생산의뢰번호 {r.req_no}"
        return {"key": {"req_seq": r.req_seq}, "message": msg + ("".join(f"\n경고: {w}" for w in warns))}

    # ---------- 행 검사 ----------
    def _validate_row(self, ctx: ScreenContext, r: PdReq, row: dict, i: int, errs: Errors) -> None:
        s = ctx.session
        state = row["_state"]
        old = None if state == "A" else s.get(PdReqRow, (r.req_seq, row.get("serl")))
        qty = row.get("req_qty")
        if qty is not None and qty <= 0:
            errs.add("items", i, "req_qty", "의뢰수량은 0보다 커야 합니다.")
        if old is not None and has_plan(s, old.req_seq, old.serl):  # 계획에 쓰인 행(5.3.1절)
            for f in LOCKED_WITH_PLAN:
                if f in row and (row.get(f) or None) != (getattr(old, f) or None):
                    errs.add("items", i, f, "계획에 쓰인 행은 고칠 수 없습니다(비고·중단만 고칠 수 있습니다).")
                    break
        if row.get("item_seq"):
            base = req_services.item_base_unit(s, int(row["item_seq"]))
            if row.get("unit_cd") and base and int(row["unit_cd"]) != base:
                errs.add("items", i, "unit_cd", "단위는 품목의 기준단위로 넣으십시오.")
        pjt = row.get("pjt_seq")
        if state == "A" and row.get("from_kind") == FROM_BOM and not pjt:
            row["pjt_seq"] = pjt = row.get("from_seq")
        if pjt:
            changed = old is None or (old.pjt_seq, old.unit_seq) != (pjt, row.get("unit_seq"))
            if changed:  # 새 행·바꾼 행은 확정 프로젝트만. 그대로인 행은 완료·중단 프로젝트라도 진행한다(7.1절)
                pj.validate_project_ref(s, int(pjt), unit_seq=row.get("unit_seq"), user=ctx.user, new_input=True)
            if row.get("wbs_key") and s.scalars(select(PjWbs.wbs_seq).where(PjWbs.pjt_seq == pjt, PjWbs.wbs_key == row["wbs_key"])).first() is None:
                errs.add("items", i, "wbs_key", "이 프로젝트의 WBS가 아닙니다.")
        elif row.get("unit_seq"):
            errs.add("items", i, "unit_seq", "프로젝트 없이 호기를 넣을 수 없습니다.")
        if state == "A" and row.get("from_kind"):
            self._validate_origin(s, row, i, errs)

    @staticmethod
    def _validate_origin(s, row: dict, i: int, errs: Errors) -> None:
        if row.get("from_kind") != FROM_BOM:
            errs.add("items", i, "from_kind", "생산의뢰는 재료자원(PJBOM)에서 온 행만 원천을 가질 수 있습니다.")
            return
        pjt, serl = row.get("from_seq"), row.get("from_serl")
        bom = s.get(PjBom, (pjt, serl)) if pjt and serl else None
        if bom is None:
            errs.add("items", i, "from_serl", "원천 재료자원 행이 없습니다.")
            return
        if bom.proc_cd != code("7010", "사내제작", session=s):
            errs.add("items", i, "from_serl", f"재료자원 행 {bom.bom_level}은(는) 조달구분이 사내제작이 아닙니다.")
        if bom.check_yn or bom.del_yn:
            errs.add("items", i, "from_serl", f"재료자원 행 {bom.bom_level}은(는) 확인필요이거나 삭제 표시되어 받을 수 없습니다.")
        if bom.item_seq != row.get("item_seq") or (row.get("pjt_seq") not in (None, pjt)):
            errs.add("items", i, "item_seq", "재료자원 행의 품목·프로젝트와 다릅니다.")
        if bom.unit_seq and row.get("unit_seq") not in (None, bom.unit_seq):
            errs.add("items", i, "unit_seq", "재료자원 행의 호기와 다릅니다.")

    @staticmethod
    def _over_total_warnings(s, saved: list[PdReqRow]) -> list[str]:
        """의뢰수량 합계가 재료자원 총소요량을 넘으면 경고(7.2절). 저장은 허용한다."""
        out, seen = [], set()
        for x in saved:
            k = bom_key(x)
            if k is None or k in seen:
                continue
            seen.add(k)
            bom = s.get(PjBom, k)
            if bom is None or bom.total_qty is None:
                continue
            total = req_progress_total(s, *k)
            if total > Decimal(bom.total_qty):
                out.append(f"재료자원 행 {bom.bom_level}의 총소요량 {bom.total_qty.normalize():f}을(를) 넘는 의뢰입니다(의뢰 합계 {total.normalize():f}).")
        return out

    # ---------- 삭제 ----------
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        r = s.get(PdReq, int(key["req_seq"]))
        if r is None:
            raise NotFound("생산의뢰가 없습니다.")
        req_services.assert_doc_access(s, ctx.user, PdReqRow, "req_seq", r.req_seq)
        rows = list(s.scalars(select(PdReqRow).where(PdReqRow.req_seq == r.req_seq)))
        if any(has_plan(s, x.req_seq, x.serl) for x in rows):
            raise Conflict("계획에 쓰인 행이 있는 생산의뢰는 지울 수 없습니다. 생산계획을 먼저 지우십시오.")
        keys = {k for x in rows if (k := bom_key(x))}
        for x in rows:
            s.delete(x)
        s.flush()
        s.delete(r)
        s.flush()
        refresh_bom_keys(s, keys)
        return {"message": f"생산의뢰 {r.req_no}을(를) 지웠습니다."}

    # ---------- Jump ----------
    def jump_to_plan(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """고른 의뢰 행을 주간생산계획입력의 새 계획 행으로 넘긴다(생산계획가져오기와 같은 규칙)."""
        keys = [(int(x["req_seq"]), int(x["serl"])) for x in rows if x.get("req_seq") and x.get("serl")]
        if not keys:
            raise Conflict("계획으로 넘길 행을 먼저 저장하고 고르십시오.")
        return {"init": plan_services.init_from_requests(ctx.session, ctx.user, keys)}
