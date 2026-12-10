"""프로젝트구매요청입력 (ERP 03 5.3절) — 머리 + 시트 입력 화면.

- 조회: `key`가 있으면 그 요청, 없으면 조건(요청번호)에 맞는 가장 최근 프로젝트 구매요청 한 건. 권한 없는 프로젝트의 행은 뺀다(8.1절).
- 저장(5.3절·7절 규칙):
  * 재료자원(`PJBOM`)에서 온 행은 프로젝트·호기·품목·예산과목을 재료자원에서 다시 가져오고 요청수량은 02의 잔량(총소요량 − 진행수량)을
    넘을 수 없다(7.2절). 확인필요가 켜진 재료자원 행은 새로 받지 않는다. 직접 입력한 행(`기타요청`)은 원천이 없다.
  * 프로젝트 칸은 1.6절의 검사(`validate_project_ref`: 확정 프로젝트만·프로젝트 데이터 권한·호기가 그 프로젝트의 것). 프로젝트를 비운 행은
    구매요청구분이 `기타요청`일 때만 둘 수 있다.
  * 품의가 진행된 행은 삭제할 수 없고, 요청수량을 품의진행수량 밑으로 줄이거나 품목·프로젝트·호기를 바꿀 수 없다(7.4절).
  * 저장·삭제와 요청수량 변경 때 같은 트랜잭션에서 02의 재료자원 진행수량 갱신 처리를 부른다(7.1절).
  * 확정(5.3절·3.3절): 01 `확정기능사용여부`의 `구매요청`이 꺼져 있으면(기본) 저장과 동시에 확정이고 확정 뒤에도 고칠 수 있다(01 4.5절).
    켜져 있으면 머리의 확정 체크로 확정·확정취소하고(확정권한 `구매요청`), 확정된 요청은 고칠 수 없으며, 품의가 진행된 요청은 확정을 풀 수 없다.
- 번호: `PU_REQ`(`PUPOReq` + YYYYMMDD + 4자리). 자동생성이 꺼져 있으면 사람이 넣은 번호의 중복만 검사한다.
- 만들지 않은 것: [프로젝트구매요청서] 출력, 결재상신·결재상태(2차, 5.3절).
"""

from __future__ import annotations

from decimal import Decimal

from sqlalchemy import select

from plant_common import clock
from plant_common.audit import log_change
from plant_common.codes import code
from plant_common.errors import Conflict, Errors, NotFound
from plant_common.numbering import next_no
from plant_common.screen import (
    ChangeLog, F, Head, Jump, Screen, ScreenContext, Sheet, apply, check_updated_at, save_rows, screen,
)

from ....lookups import fill_help
from ...pj import services as pj
from ...pj.models import PjBom, PjWbs
from ...sy.services import check_confirm, is_confirm_used
from .. import appro_services
from ..doc_common import fmt_dec as fmt
from ..models import PuApproRow, PuReq, PuReqRow
from ..req_services import (
    DOC_PJT, FROM_BOM, assert_doc_access, bom_key, doc_visible, fill_item_rows, forbid_project, project_visible, recalc_req_row,
    refresh_bom_keys,
)

HEAD = [
    F("req_seq", "구매요청", "int", hidden=True),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
    F("req_date", "요청일", "date", required=True, default="today"),
    F("req_no", "요청번호", key_edit=True),  # 자동 채번. 자동생성이 꺼진 설정에서만 새 문서에 넣는다
    F("dept_seq", "요청부서", "help", help="dept", required=True, default="my_dept"),
    F("emp_seq", "요청담당자", "help", help="emp", required=True, default="my_emp", help_ctx=["dept_seq"]),
    F("req_kind", "구매요청구분", "code", major="5001"),
    F("req_type", "구매요청유형", "code", major="5002"),
    F("is_confirmed", "확정", "check"),
    F("confirmed_at", "확정일", "datetime", readonly=True),
    F("remark", "특이사항", "textarea", width=6),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
]
ITEM_COLS = [
    F("req_seq", "구매요청", "int", hidden=True),
    F("serl", "순번", "int", hidden=True),
    F("pjt_seq", "프로젝트", "help", help="pjt", width=160),
    F("pjt_cd", "프로젝트번호", readonly=True, width=130),
    F("unit_seq", "호기품명", "help", help="pj_unit", help_ctx=["pjt_seq"], width=130),
    F("unit_cd", "호기품번", readonly=True, width=120),
    F("wbs_key", "WBS", hidden=True),
    F("wbs_name", "WBS명", readonly=True, width=140),
    F("item_seq", "품명", "help", help="item", required=True, width=180,
      help_map={"item_seq": "item_seq", "item_no": "item_no", "item_nm": "item_nm", "spec": "spec"}),
    F("item_no", "품번", readonly=True, width=120),
    F("spec", "규격", readonly=True, width=140),
    F("unit_code", "단위", "help", help="unit", required=True, width=80,
      help_map={"unit_seq": "unit_code", "unit_cd": "unit_code_cd", "unit_nm": "unit_code_nm"}),
    F("req_qty", "요청수량", "qty", required=True, width=100),
    F("due_req_date", "납기요청일", "date", required=True, width=110),
    F("in_out_kind", "내외자구분", "code", major="5003", width=90),
    F("wh_seq", "창고", "help", help="pu_wh", width=110),
    F("cust_seq", "구매거래처", "help", help="cust", width=150),
    F("maker", "제조사", width=110),
    F("budget_acct_seq", "예산과목", "help", help="pj_budget_acct", readonly=True, width=110),
    F("appro_qty", "품의진행수량", "qty", readonly=True, width=100),
    F("progress", "진행상태", "code", major="5005", readonly=True, width=80),
    F("from_kind", "원천", hidden=True, key_edit=True),
    F("from_seq", "원천 키", "int", hidden=True, key_edit=True),
    F("from_serl", "원천 행", "int", hidden=True, key_edit=True),
    F("remark", "비고", width=160),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


@screen("FrmWPUPjtReq")
class PjtReqScreen(Screen):
    name = "프로젝트구매요청입력"
    kind = "입력"
    cond = [F("req_seq", "요청번호", "help", help="pu_req")]
    head = Head(key=["req_seq"], fields=HEAD)
    sheets = [Sheet(id="items", label="구매요청 품목", key=["req_seq", "serl"], columns=ITEM_COLS)]
    jumps = [Jump(id="to_appro", label="프로젝트구매품의입력", target="FrmWPUPjtAppro", **{"from": "items"})]
    change_log = ChangeLog(tables=["pu_req", "pu_req_row"], key="req_seq")

    def change_log_check(self, s, user, table: str, key: str) -> None:
        """변경내역도 문서의 행 프로젝트 전부에 권한이 있어야 본다(8.1절)."""
        from plant_common.errors import Forbidden

        try:
            seq = int(str(key).split(",")[0])
        except ValueError:
            raise Forbidden("이 키의 변경내역은 볼 수 없습니다.") from None
        assert_doc_access(s, user, PuReqRow, "req_seq", seq)

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        r = None
        if key and key.get("req_seq"):
            r = s.get(PuReq, int(key["req_seq"]))
            if r is not None:
                assert_doc_access(s, ctx.user, PuReqRow, "req_seq", r.req_seq)  # 권한 없는 프로젝트의 행이 든 문서는 머리도 막는다(8.1절)
        else:
            q = select(PuReq).where(PuReq.doc_kind == DOC_PJT).order_by(PuReq.req_date.desc(), PuReq.req_seq.desc())
            if (vis_ := doc_visible(s, ctx.user, PuReq, "req_seq", PuReqRow)) is not None:
                q = q.where(vis_)
            if cond.get("req_seq"):
                q = q.where(PuReq.req_seq == cond["req_seq"])
            r = s.scalars(q.limit(1)).first()
        if r is None:
            return {"head": None, "sheets": {"items": {"rows": []}}}
        head = {f.name: getattr(r, f.name, None) for f in HEAD}
        for f, k in (("biz_unit_seq", "biz_unit"), ("dept_seq", "dept"), ("emp_seq", "emp")):
            fill_help(s, [head], f, k)
        q = select(PuReqRow).where(PuReqRow.req_seq == r.req_seq).order_by(PuReqRow.serl)
        if (cond_ := project_visible(s, ctx.user, PuReqRow.pjt_seq)) is not None:
            q = q.where(cond_)
        rows = []
        for x in s.scalars(q):
            d = {c.name: getattr(x, c.name, None) for c in ITEM_COLS}
            if x.is_stopped:
                d["progress"] = code("5005", "중단", session=s)  # 화면의 진행상태 `중단`은 is_stopped다(6.3절)
            rows.append(d)
        fill_item_rows(s, rows)
        return {"head": head, "sheets": {"items": {"rows": rows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        user = ctx.user
        head = dict(head or {})
        rows = sheets.get("items", [])
        is_new = not head.get("req_seq")
        r = PuReq() if is_new else s.get(PuReq, int(head["req_seq"]))
        if r is None:
            raise NotFound("구매요청이 없습니다. 다시 조회하십시오.")
        if not is_new and r.doc_kind != DOC_PJT:
            raise Conflict("일반 구매요청은 구매요청입력(2차)에서 고칩니다.")
        if not is_new:  # 기존 문서의 행 전부(고치지 않는 행 포함)에 프로젝트 데이터 권한을 건다(8.1절)
            assert_doc_access(s, user, PuReqRow, "req_seq", r.req_seq)
        check_updated_at(r, head.get("updated_at"))
        was_confirmed = bool(r.is_confirmed) if not is_new else False
        used = is_confirm_used("구매요청", session=s)
        want = bool(head.get("is_confirmed")) if used else True
        changes = any(x.get("_state") in ("A", "U", "D") for x in rows) or self._head_changed(r, head)
        if used and was_confirmed and want and changes:
            raise Conflict("확정된 구매요청은 고칠 수 없습니다. 확정을 풀고 고치십시오.")
        if used and was_confirmed and not want:
            check_confirm("구매요청", user, cancel=True, session=s)
            if s.scalars(select(PuReqRow.serl).where(PuReqRow.req_seq == r.req_seq, PuReqRow.appro_qty > 0).limit(1)).first():
                raise Conflict("품의가 진행된 구매요청은 확정을 풀 수 없습니다.")
        if used and not was_confirmed and want:
            check_confirm("구매요청", user, session=s)

        h = {k: v for k, v in head.items() if k != "is_confirmed"}
        apply(r, h, HEAD, is_new=is_new)
        r.req_kind = head.get("req_kind") or r.req_kind or self._kind(s, r, rows)
        errs = Errors()
        if is_new:
            r.doc_kind = DOC_PJT
            no = next_no("PU_REQ", r.req_date, session=s)
            if no is None:  # 자동생성이 꺼진 설정: 사람이 넣은 번호의 중복만 본다
                no = (head.get("req_no") or "").strip()
                if not no:
                    errs.add("head", None, "req_no", "요청번호를 넣으십시오(자동 채번이 꺼져 있습니다).")
                elif s.scalars(select(PuReq).where(PuReq.req_no == no)).first():
                    errs.add("head", None, "req_no", f"요청번호 {no}가 이미 있습니다.")
            errs.raise_if_any()
            r.req_no = no
            s.add(r)
        s.flush()

        bom_keys: set[tuple[int, int]] = set()
        old_qty: dict[int, Decimal] = {}  # 고치는 행의 옛 요청수량(수량을 늘렸는지 보려고)

        def validate(row: dict, i: int, errs: Errors) -> None:
            if row["_state"] == "U" and (o := s.get(PuReqRow, (r.req_seq, row.get("serl")))) is not None:
                old_qty[o.serl] = Decimal(o.req_qty or 0)
            self._validate_row(ctx, r, row, i, errs)

        def before_delete(obj: PuReqRow, i: int) -> None:
            forbid_project(s, user, obj.pjt_seq)
            if (obj.appro_qty or 0) > 0:
                raise Conflict(f"품의가 진행된 행은 삭제할 수 없습니다(행 {obj.serl}, 품의진행수량 {obj.appro_qty}).")
            if k := bom_key(obj):
                bom_keys.add(k)

        def after_apply(obj: PuReqRow, row: dict, i: int) -> None:
            if row["_state"] == "A":
                obj.appro_qty = Decimal(0)
                obj.is_stopped = False
                obj.from_kind = row.get("from_kind") or None
                obj.from_seq = row.get("from_seq") or None
                obj.from_serl = row.get("from_serl") or None
                if obj.from_kind == FROM_BOM:  # 프로젝트·호기·품목·예산과목은 재료자원이 정한다(7.2절)
                    bom = s.get(PjBom, (obj.from_seq, obj.from_serl))
                    obj.pjt_seq, obj.item_seq, obj.budget_acct_seq = bom.pjt_seq, bom.item_seq, bom.budget_acct_seq
                    if bom.unit_seq:
                        obj.unit_seq = bom.unit_seq
            if not obj.in_out_kind:
                obj.in_out_kind = code("5003", "내수", session=s)
            recalc_req_row(s, obj)
            if k := bom_key(obj):
                bom_keys.add(k)

        saved = save_rows(s, PuReqRow, rows, parent={"req_seq": r.req_seq}, fields=ITEM_COLS, block="items",
                          validate=validate, before_delete=before_delete, after_apply=after_apply)
        s.flush()
        self._check_bom_totals(s, saved, old_qty)
        # 확정 표시
        now = clock.now().replace(microsecond=0)
        if want and not was_confirmed:
            r.is_confirmed, r.confirmed_at, r.confirmed_by = True, now, user.user_seq
            if not is_new:
                log_change("pu_req", r.req_seq, "확정", {"is_confirmed": [False, True]}, session=s)
        elif not want and was_confirmed:
            r.is_confirmed, r.confirmed_at, r.confirmed_by = False, None, None
            log_change("pu_req", r.req_seq, "확정취소", {"is_confirmed": [True, False]}, session=s)
        refresh_bom_keys(s, bom_keys)
        return {"key": {"req_seq": r.req_seq}, "message": f"저장했습니다. 요청번호 {r.req_no}"}

    @staticmethod
    def _head_changed(r: PuReq, head: dict) -> bool:
        for f in HEAD:
            if f.readonly or f.hidden or f.key_edit or f.name == "is_confirmed" or f.name not in head:
                continue
            if (getattr(r, f.name, None) or None) != (head[f.name] or None):
                return True
        return False

    @staticmethod
    def _kind(s, r: PuReq, rows: list[dict]) -> str:
        """구매요청구분을 비워 보내면 재료자원에서 온 행이 있을 때 `프로젝트재료자원`, 아니면 `기타요청`(5.3절 규칙 1)."""
        bom = any(x.get("from_kind") == FROM_BOM for x in rows if x.get("_state") == "A")
        if not bom and r.req_seq:
            bom = s.scalars(select(PuReqRow.serl).where(PuReqRow.req_seq == r.req_seq, PuReqRow.from_kind == FROM_BOM)
                            .limit(1)).first() is not None
        return code("5001", "프로젝트재료자원" if bom else "기타요청", session=s)

    # ---------- 행 검사 ----------
    def _validate_row(self, ctx: ScreenContext, r: PuReq, row: dict, i: int, errs: Errors) -> None:
        s = ctx.session
        state = row["_state"]
        old = None if state == "A" else s.get(PuReqRow, (r.req_seq, row.get("serl")))
        if old is not None:
            forbid_project(s, ctx.user, old.pjt_seq)  # 바뀌기 전 프로젝트(8.1절)
        forbid_project(s, ctx.user, row.get("pjt_seq"))  # 바뀐 뒤 프로젝트
        qty = row.get("req_qty")
        if qty is not None and qty <= 0:
            errs.add("items", i, "req_qty", "요청수량은 0보다 커야 합니다.")
        if old is not None and (old.appro_qty or 0) > 0:  # 7.4절 뒤 단계가 진행된 행
            if (row.get("item_seq"), row.get("pjt_seq"), row.get("unit_seq")) != (old.item_seq, old.pjt_seq, old.unit_seq):
                errs.add("items", i, "item_seq", "품의가 진행된 행은 품목·프로젝트·호기를 바꿀 수 없습니다.")
            if qty is not None and qty < old.appro_qty:
                errs.add("items", i, "req_qty", f"요청수량은 품의진행수량({old.appro_qty}) 밑으로 줄일 수 없습니다.")
        if state == "A" and row.get("from_kind") == FROM_BOM and not row.get("pjt_seq"):
            row["pjt_seq"] = row.get("from_seq")
        pjt = row.get("pjt_seq")
        if pjt:
            changed = old is None or (old.pjt_seq, old.unit_seq) != (pjt, row.get("unit_seq"))
            if changed:  # 새 행·바꾼 행은 확정 프로젝트만. 그대로인 행은 완료·중단 프로젝트라도 진행한다(1.6절)
                pj.validate_project_ref(s, int(pjt), unit_seq=row.get("unit_seq"), user=ctx.user, new_input=True)
            if row.get("wbs_key") and s.scalars(select(PjWbs.wbs_seq).where(PjWbs.pjt_seq == pjt, PjWbs.wbs_key == row["wbs_key"])).first() is None:
                errs.add("items", i, "wbs_key", "이 프로젝트의 WBS가 아닙니다.")
        else:
            if row.get("unit_seq"):
                errs.add("items", i, "unit_seq", "프로젝트 없이 호기를 넣을 수 없습니다.")
            kind = r.req_kind
            if kind == code("5001", "프로젝트재료자원", session=s):
                errs.add("items", i, "pjt_seq", "프로젝트를 비운 행은 구매요청구분이 기타요청일 때만 둘 수 있습니다.")
        if state == "A" and row.get("from_kind"):
            self._validate_origin(s, row, i, errs)

    @staticmethod
    def _validate_origin(s, row: dict, i: int, errs: Errors) -> None:
        if row.get("from_kind") != FROM_BOM:
            errs.add("items", i, "from_kind", "1차에서는 재료자원(PJBOM)에서 온 행만 원천을 가질 수 있습니다.")
            return
        pjt, serl = row.get("from_seq"), row.get("from_serl")
        bom = s.get(PjBom, (pjt, serl)) if pjt and serl else None
        if bom is None:
            errs.add("items", i, "from_serl", "원천 재료자원 행이 없습니다.")
            return
        if bom.check_yn:
            errs.add("items", i, "from_serl", f"재료자원 행 {bom.bom_level}은(는) 확인필요가 켜져 있어 받을 수 없습니다.")
        if bom.item_seq != row.get("item_seq") or (row.get("pjt_seq") not in (None, pjt)):
            errs.add("items", i, "item_seq", "재료자원 행의 품목·프로젝트와 다릅니다.")
        if bom.unit_seq and row.get("unit_seq") not in (None, bom.unit_seq):
            errs.add("items", i, "unit_seq", "재료자원 행의 호기와 다릅니다.")

    @staticmethod
    def _check_bom_totals(s, saved: list[PuReqRow], old_qty: dict[int, Decimal]) -> None:
        """요청수량이 재료자원 소요량을 넘지 않는가(7.2절 "수량은 원천 잔량을 넘을 수 없다"). 새 행과 수량을 늘린 행만 본다.
        02가 재료자원 수량을 줄인 뒤의 기존 요청은 줄이거나 중단하는 것이 구매 담당자의 일이라(7.10절) 늘리지 않은 수정은 막지 않는다."""
        from ..services import bom_progress_total

        errs = Errors()
        checked: set[tuple[int, int]] = set()
        for x in saved:
            k = bom_key(x)
            if k is None or k in checked or (x.serl in old_qty and Decimal(x.req_qty) <= old_qty[x.serl]):
                continue
            checked.add(k)
            bom = s.get(PjBom, k)
            if bom is None or bom.total_qty is None:
                continue
            total_req = bom_progress_total(s, *k)
            if total_req > Decimal(bom.total_qty):
                errs.add("items", None, "req_qty",
                         f"재료자원 행 {bom.bom_level}의 소요량 {fmt(bom.total_qty)}을(를) 넘는 요청입니다(요청 합계 {fmt(total_req)}).")
        errs.raise_if_any()

    # ---------- 삭제 ----------
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        s = ctx.session
        r = s.get(PuReq, int(key["req_seq"]))
        if r is None:
            raise NotFound("구매요청이 없습니다.")
        if r.doc_kind != DOC_PJT:
            raise Conflict("일반 구매요청은 구매요청입력(2차)에서 지웁니다.")
        if r.is_confirmed and is_confirm_used("구매요청", session=s):
            raise Conflict("확정된 구매요청은 지울 수 없습니다. 확정을 풀고 지우십시오.")
        assert_doc_access(s, ctx.user, PuReqRow, "req_seq", r.req_seq)
        rows = list(s.scalars(select(PuReqRow).where(PuReqRow.req_seq == r.req_seq)))
        if any((x.appro_qty or 0) > 0 for x in rows) or s.scalars(
                select(PuApproRow.serl).where(PuApproRow.from_kind == "PUREQ", PuApproRow.from_seq == r.req_seq).limit(1)).first():
            raise Conflict("품의가 진행된 구매요청은 지울 수 없습니다.")
        keys = {k for x in rows if (k := bom_key(x))}
        for x in rows:
            s.delete(x)
        s.flush()
        s.delete(r)
        s.flush()
        refresh_bom_keys(s, keys)
        return {"message": f"구매요청 {r.req_no}을(를) 지웠습니다."}

    # ---------- Jump ----------
    def jump_to_appro(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """고른 요청 행(확정된 요청의 작성 행)을 프로젝트구매품의입력의 새 문서로 넘긴다(5.4절과 같은 규칙)."""
        keys = [(int(x["req_seq"]), int(x["serl"])) for x in rows if x.get("req_seq") and x.get("serl")]
        if not keys:
            raise Conflict("품의로 넘길 행을 먼저 저장하고 고르십시오.")
        return {"init": appro_services.init_from_requests(ctx.session, ctx.user, keys)}

