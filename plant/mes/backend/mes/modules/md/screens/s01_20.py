"""01-20 도면등록 (MES 01 5.20절, 4.6절, 6.7절, 7.10절).

도면 머리, 개정(작성 → 승인 → 유효 → 폐지. 설계에서 승인된 도면을 받으므로 검토 단계가 없다), 연결 품목을 다룬다.

- 왼쪽 시트 = 도면 목록, 오른쪽 = 머리 + 탭 [개정]·[품목]. 01-19와 같은 배치다(머리 = 도면 + 지금 만지는 개정, 개정 칸은 탭 [개정]).
- 도면의 Rev는 설계가 정한 값을 그대로 넣는다(채번하지 않는다). 새 도면은 머리의 Rev로 첫 개정을 함께 만들고, 이미 있는 도면은 [신규 개정]이
  Rev를 묻는다.
- [승인]은 `MD.DWG.APPROVE` 기능권한이 있고 등록자가 아닌 사람만. 등급은 연결 품목 등급 중 가장 높은 것 이상(7.10절).
- [ERP 도면번호 가져오기]: ERP 품목의 도면번호 중 아직 등록되지 않은 것을 골라 도면 행과 품목 연결을 만든다(파일은 사람이 올린다).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Conflict, Errors, Invalid, NotFound
from plant_common.screen import (
    Action, F, Head, Layout, Screen, ScreenContext, Sheet, Tab, apply, check_updated_at, save_rows, screen,
)

from ....lookups import fill_help
from ...sy import attach_services as att
from ...sy.services import code, code_name
from .. import doc_services as ds
from ..models import MdDrawing, MdDrawingItem, MdDrawingRev, MdItem
from ._doc_common import user_labels, view_rows  # noqa: F401  (view_rows: 01-20에는 [열람] 탭이 없다)

PID = "01-20"
TABLE = "md_drawing_rev"

REV_FIELDS = [
    F("rev_no", "Rev", required=True, key_edit=True),
    F("rev_status", "개정상태", "code", major="1510", readonly=True),
    F("change_summary", "바뀐 점", "textarea", width=6),
    F("effective_from", "시행일", "date"),
    F("sec_grade", "등급", "code", major="1511", required=True),
    F("data_origin", "출처", "code", major="1512", required=True),
    F("sheet_count", "시트 수", "int"),
    F("grade_reason", "등급 사유"),
    F("registered_by_nm", "등록자", readonly=True),
    F("approved_by_nm", "승인자", readonly=True),
    F("approved_at", "승인일시", "datetime", readonly=True),
    F("obsoleted_at", "폐지일시", "datetime", readonly=True),
]
HEAD = [
    F("dwg_seq", "도면", "int", hidden=True),
    F("rev_seq", "개정", "int", hidden=True),
    F("attach_group_seq", "도면 파일", "int", hidden=True),
    F("drawing_no", "도면번호", required=True, key_edit=True, width=3),
    F("title", "제목", required=True, width=4),
    F("erp_pjt_no", "프로젝트번호"),
    F("pdm_url", "PDM 주소", readonly=True, width=4),
    F("remark", "비고", width=4),
    F("updated_at", "최종작업일시", "datetime", readonly=True),
    *REV_FIELDS,
]
DWG_COLS = [
    F("dwg_seq", "도면", "int", hidden=True),
    F("drawing_no", "도면번호", readonly=True, width=190),
    F("title", "제목", readonly=True, width=220),
    F("erp_pjt_no", "프로젝트번호", readonly=True, width=110),
    F("cur_rev_no", "유효 Rev", readonly=True, width=70),
    F("sheet_count", "시트 수", "int", readonly=True, width=60),
    F("sec_grade", "등급", "code", major="1511", readonly=True, width=70),
    F("data_origin", "출처", "code", major="1512", readonly=True, width=90),
]
REV_COLS = [
    F("dwg_rev_seq", "개정", "int", hidden=True),
    F("rev_no", "Rev", readonly=True, width=50),
    F("status", "개정상태", "code", major="1510", readonly=True, width=70),
    F("effective_from", "시행일", "date", readonly=True, width=90),
    F("sec_grade", "등급", "code", major="1511", readonly=True, width=70),
    F("data_origin", "출처", "code", major="1512", readonly=True, width=90),
    F("sheet_count", "시트 수", "int", readonly=True, width=60),
    F("change_summary", "바뀐 점", readonly=True, width=240),
    F("registered_by_nm", "등록자", readonly=True, width=80),
    F("approved_by_nm", "승인자", readonly=True, width=80),
    F("approved_at", "승인일시", "datetime", readonly=True, width=130),
    F("obsoleted_at", "폐지일시", "datetime", readonly=True, width=130),
]
ITEM_COLS = [
    F("item_seq", "품번", "help", help="item", required=True, key_edit=True),
    F("item_nm", "품명", readonly=True, width=200),
    F("unit_order", "호기순번", "int", readonly=True),
    F("item_grade", "품목 등급", "code", major="1511", readonly=True),
]
REV_FIELD_NAMES = ("change_summary", "effective_from", "sec_grade", "data_origin", "sheet_count")


def working_rev(s, dwg: MdDrawing) -> MdDrawingRev | None:
    live = [code("1510", n, session=s) for n in ds.IN_PROGRESS]
    q = select(MdDrawingRev).where(MdDrawingRev.dwg_seq == dwg.dwg_seq)
    r = s.scalars(q.where(MdDrawingRev.status.in_(live)).order_by(MdDrawingRev.dwg_rev_seq.desc()).limit(1)).first()
    if r is None and dwg.current_rev_seq:
        r = s.get(MdDrawingRev, dwg.current_rev_seq)
    return r or s.scalars(q.order_by(MdDrawingRev.dwg_rev_seq.desc()).limit(1)).first()


@screen(PID)
class DrawingScreen(Screen):
    module = "md"
    name = "도면등록"
    kind = "입력"
    actions = [
        Action(id="new_rev", label="신규 개정", scope="doc", params=[
            F("rev_no", "Rev(설계가 정한 값)", required=True),
            F("change_summary", "바뀐 점"),
            F("effective_from", "시행일", "date")]),
        Action(id="approve", label="승인", scope="doc", ask="이 개정을 승인하시겠습니까?"),
        Action(id="obsolete", label="폐지", scope="doc", ask="도면을 폐지하시겠습니까? 모든 개정이 폐지됩니다."),
        Action(id="view", label="보기", need="read", scope="doc"),
        Action(id="import_erp", label="ERP 도면번호 가져오기", scope="none",
               ask="ERP 품목의 도면번호 중 아직 등록되지 않은 것을 가져옵니다."),
    ]
    cond = [
        F("drawing_no", "도면번호"),
        F("title", "제목"),
        F("item_seq", "품목", "help", help="item"),
        F("erp_pjt_no", "프로젝트번호"),
        F("sec_grade", "등급", "code", major="1511"),
        F("rev_status", "개정상태", "code", major="1510"),
    ]
    layout = Layout(left=["dwgs"], left_width=470)
    head = Head(key=["dwg_seq"], fields=HEAD)
    tabs = [
        Tab(id="rev", label="개정", blocks=["revs"], head_fields=[f.name for f in REV_FIELDS]),
        Tab(id="items", label="품목", blocks=["items"]),
    ]
    sheets = [
        Sheet(id="dwgs", label="도면", key=["dwg_seq"], columns=DWG_COLS, editable=False, row_add=False,
              row_delete=False, select_query=True),
        Sheet(id="revs", label="개정 이력", key=["dwg_rev_seq"], columns=REV_COLS, editable=False, row_add=False,
              row_delete=False, select_query=True),
        Sheet(id="items", label="연결 품목", key=["item_seq"], columns=ITEM_COLS),
    ]
    attach = True
    attach_source = (TABLE, "dwg_rev_seq")

    # ---------------------------------------------------------------- 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key:
            return self._one(s, key)
        q = select(MdDrawing).order_by(MdDrawing.drawing_no)
        if cond.get("drawing_no"):
            q = q.where(MdDrawing.drawing_no.contains(cond["drawing_no"].strip()))
        if cond.get("title"):
            q = q.where(MdDrawing.title.contains(cond["title"].strip()))
        if cond.get("erp_pjt_no"):
            q = q.where(MdDrawing.erp_pjt_no == cond["erp_pjt_no"].strip())
        if cond.get("item_seq"):
            q = q.where(MdDrawing.dwg_seq.in_(select(MdDrawingItem.dwg_seq).where(MdDrawingItem.item_seq == int(cond["item_seq"]))))
        if cond.get("sec_grade"):
            q = q.where(MdDrawing.dwg_seq.in_(select(MdDrawingRev.dwg_seq).where(MdDrawingRev.sec_grade == cond["sec_grade"])))
        if cond.get("rev_status"):
            q = q.where(MdDrawing.dwg_seq.in_(select(MdDrawingRev.dwg_seq).where(MdDrawingRev.status == cond["rev_status"])))
        rows = []
        for d in s.scalars(q):
            cur = s.get(MdDrawingRev, d.current_rev_seq) if d.current_rev_seq else working_rev(s, d)
            rows.append({"dwg_seq": d.dwg_seq, "drawing_no": d.drawing_no, "title": d.title, "erp_pjt_no": d.erp_pjt_no,
                         "cur_rev_no": cur.rev_no if cur and d.current_rev_seq else None,
                         "sheet_count": cur.sheet_count if cur else None, "sec_grade": cur.sec_grade if cur else None,
                         "data_origin": cur.data_origin if cur else None})
        return {"sheets": {"dwgs": {"rows": rows}}}

    def _one(self, s, key: dict) -> dict:
        if key.get("dwg_rev_seq"):
            rev = s.get(MdDrawingRev, int(key["dwg_rev_seq"]))
            if rev is None:
                raise NotFound("개정이 없습니다. 다시 조회하십시오.")
            dwg = s.get(MdDrawing, rev.dwg_seq)
        else:
            dwg = s.get(MdDrawing, int(key["dwg_seq"]))
            if dwg is None:
                raise NotFound("도면이 없습니다. 다시 조회하십시오.")
            rev = working_rev(s, dwg)
        revs = list(s.scalars(select(MdDrawingRev).where(MdDrawingRev.dwg_seq == dwg.dwg_seq)
                              .order_by(MdDrawingRev.dwg_rev_seq.desc())))
        who = user_labels(s, {r.registered_by for r in revs} | {r.approved_by for r in revs})
        items = [{"item_seq": it.item_seq, "item_nm": it.item_name, "item_no": it.item_no, "unit_order": it.unit_order,
                  "item_grade": it.sec_grade, "drawing_url": it.drawing_url}
                 for it in s.scalars(select(MdItem).join(MdDrawingItem, MdDrawingItem.item_seq == MdItem.item_seq)
                                     .where(MdDrawingItem.dwg_seq == dwg.dwg_seq).order_by(MdItem.item_no))]
        h = {"dwg_seq": dwg.dwg_seq, "drawing_no": dwg.drawing_no, "title": dwg.title, "erp_pjt_no": dwg.erp_pjt_no,
             "remark": dwg.remark, "updated_at": dwg.updated_at, "rev_seq": None, "attach_group_seq": None,
             "pdm_url": next((i["drawing_url"] for i in items if i["drawing_url"]), None)}
        if rev is not None:
            h.update(rev_seq=rev.dwg_rev_seq, attach_group_seq=rev.attach_group_seq, rev_no=rev.rev_no,
                     rev_status=rev.status, change_summary=rev.change_summary, effective_from=rev.effective_from,
                     sec_grade=rev.sec_grade, data_origin=rev.data_origin, sheet_count=rev.sheet_count,
                     registered_by_nm=who.get(rev.registered_by), approved_by_nm=who.get(rev.approved_by),
                     approved_at=rev.approved_at, obsoleted_at=rev.obsoleted_at)
        rev_rows = [{"dwg_rev_seq": r.dwg_rev_seq, "rev_no": r.rev_no, "status": r.status,
                     "effective_from": r.effective_from, "sec_grade": r.sec_grade, "data_origin": r.data_origin,
                     "sheet_count": r.sheet_count, "change_summary": r.change_summary,
                     "registered_by_nm": who.get(r.registered_by), "approved_by_nm": who.get(r.approved_by),
                     "approved_at": r.approved_at, "obsoleted_at": r.obsoleted_at} for r in revs]
        return {"head": h, "sheets": {"revs": {"rows": rev_rows}, "items": {"rows": items}}}

    # ---------------------------------------------------------------- 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = head or {}
        errs = Errors()
        is_new = not head.get("dwg_seq")
        if is_new:
            dwg = ds.dwg_create(head.get("drawing_no"), head.get("title"), erp_pjt_no=head.get("erp_pjt_no"),
                                remark=head.get("remark"), session=s)
            rev = ds.rev_create(ds.KIND_DWG, dwg.dwg_seq, rev_no=head.get("rev_no"),
                                change_summary=head.get("change_summary") or "", effective_from=head.get("effective_from"),
                                sec_grade=head.get("sec_grade"), data_origin=head.get("data_origin"),
                                attach_group_seq=head.get("attach_group_seq"), grade_reason=head.get("grade_reason"),
                                session=s)
            if head.get("sheet_count"):
                rev.sheet_count = int(head["sheet_count"])
        else:
            dwg = s.get(MdDrawing, int(head["dwg_seq"]))
            if dwg is None:
                raise NotFound("도면이 없습니다. 다시 조회하십시오.")
            check_updated_at(dwg, head.get("updated_at"))
            apply(dwg, head, [f for f in HEAD if f.name in ("title", "erp_pjt_no", "remark")], is_new=False)
            rev = s.get(MdDrawingRev, int(head["rev_seq"])) if head.get("rev_seq") else None
            if rev is not None and rev.dwg_seq != dwg.dwg_seq:
                raise Invalid("이 도면의 개정이 아닙니다.")
            if rev is not None:
                self._apply_rev(s, rev, head)
            elif head.get("rev_no"):  # [ERP 도면번호 가져오기]로 만든 도면의 첫 개정
                rev = ds.rev_create(ds.KIND_DWG, dwg.dwg_seq, rev_no=head["rev_no"],
                                    change_summary=head.get("change_summary") or "",
                                    effective_from=head.get("effective_from"), sec_grade=head.get("sec_grade"),
                                    data_origin=head.get("data_origin"), attach_group_seq=head.get("attach_group_seq"),
                                    grade_reason=head.get("grade_reason"), session=s)
        s.flush()
        save_rows(s, MdDrawingItem, sheets.get("items", []), parent={"dwg_seq": dwg.dwg_seq}, fields=ITEM_COLS,
                  block="items", serl=None, key=["item_seq"], validate=lambda r, i, e: self._check_item(s, dwg, r, i, e))
        s.flush()
        if rev is not None and code_name(rev.status, session=s) == "작성":  # 연결 품목이 바뀌면 등급 하한도 달라진다
            ds.check_rev_grade(s, ds.KIND_DWG, dwg.dwg_seq, rev, grade_reason=head.get("grade_reason"))
        errs.raise_if_any()
        s.flush()
        return {"key": {"dwg_seq": dwg.dwg_seq}, "message": f"저장했습니다. 도면번호 {dwg.drawing_no}"}

    @staticmethod
    def _apply_rev(s, rev: MdDrawingRev, head: dict) -> None:
        changed = any(name in head and (head[name] or None) != (getattr(rev, name) or None) for name in REV_FIELD_NAMES)
        if not changed:
            return
        if code_name(rev.status, session=s) != "작성":
            raise Conflict("작성 상태의 개정만 고칠 수 있습니다. [신규 개정]으로 새 개정을 만드십시오.")
        rev.change_summary = head.get("change_summary") or ""
        if head.get("effective_from"):
            rev.effective_from = head["effective_from"]
        rev.sec_grade, rev.data_origin = head["sec_grade"], head["data_origin"]
        if head.get("sheet_count"):
            rev.sheet_count = int(head["sheet_count"])
        if rev.attach_group_seq:
            att.attach_raise_grade(rev.attach_group_seq, rev.sec_grade, session=s)

    @staticmethod
    def _check_item(s, dwg: MdDrawing, row: dict, i: int, errs: Errors) -> None:
        if s.get(MdItem, int(row["item_seq"])) is None:
            errs.add("items", i, "item_seq", "없는 품목입니다.")
        elif row.get("_state") == "A" and s.get(MdDrawingItem, (dwg.dwg_seq, int(row["item_seq"]))) is not None:
            errs.add("items", i, "item_seq", "이미 연결된 품목입니다.")

    # ---------------------------------------------------------------- 삭제
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        dwg = ctx.session.get(MdDrawing, int(key["dwg_seq"]))
        if dwg is None:
            raise NotFound("도면이 없습니다.")
        no = dwg.drawing_no
        ds.doc_delete(ds.KIND_DWG, dwg.dwg_seq, session=ctx.session)
        return {"message": f"도면 {no}를 삭제했습니다."}

    # ---------------------------------------------------------------- 처리 버튼
    def _dwg(self, ctx: ScreenContext, key: dict | None) -> MdDrawing:
        d = ctx.session.get(MdDrawing, int((key or {}).get("dwg_seq") or 0))
        if d is None:
            raise NotFound("도면이 없습니다.")
        return d

    @staticmethod
    def _open(dwg: MdDrawing, message: str) -> dict:
        return {"message": message, "open": {"program_id": PID, "key": {"dwg_seq": dwg.dwg_seq}}}

    def action_new_rev(self, ctx: ScreenContext, key, rows, params) -> dict:
        dwg = self._dwg(ctx, key)
        if not dwg.use_yn:
            raise Conflict("폐지된 도면입니다.")
        rev = ds.rev_create(ds.KIND_DWG, dwg.dwg_seq, rev_no=params["rev_no"],
                            change_summary=params.get("change_summary") or "", effective_from=params.get("effective_from"),
                            session=ctx.session)
        return self._open(dwg, f"Rev.{rev.rev_no} 개정을 만들었습니다(작성).")

    def action_approve(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        dwg = self._dwg(ctx, key)
        rev = working_rev(s, dwg)
        if rev is None or code_name(rev.status, session=s) != "작성":
            raise Conflict("승인할 '작성' 상태의 개정이 없습니다.")
        ds.rev_approve(ds.KIND_DWG, rev.dwg_rev_seq, ctx.user, session=s)
        return self._open(dwg, f"Rev.{rev.rev_no}를 승인했습니다({code_name(rev.status, session=s)}).")

    def action_obsolete(self, ctx: ScreenContext, key, rows, params) -> dict:
        dwg = self._dwg(ctx, key)
        ds.doc_obsolete(ds.KIND_DWG, dwg.dwg_seq, ctx.user, session=ctx.session)
        return self._open(dwg, f"도면 {dwg.drawing_no}를 폐지했습니다.")

    def action_view(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        dwg = self._dwg(ctx, key)
        rev = working_rev(s, dwg)
        files = att.attach_list(rev.attach_group_seq, session=s) if rev else []
        if not files:
            raise Invalid("볼 파일이 없습니다. 도면 파일을 먼저 올리십시오.")
        f = files[0]
        return {"message": "도면을 엽니다.",
                "open_url": f"/api/v1/mes/sy/attach/{f['attach_group_seq']}/{f['serl']}?program_id={PID}"}

    def action_import_erp(self, ctx: ScreenContext, key, rows, params) -> dict:
        """ERP 품목의 도면번호 중 아직 등록되지 않은 것: 도면 행과 품목 연결을 만든다(개정·파일은 사람이 만든다)."""
        s = ctx.session
        known = set(s.scalars(select(MdDrawing.drawing_no)))
        by_no: dict[str, list[MdItem]] = {}
        for it in s.scalars(select(MdItem).where(MdItem.drawing_no.is_not(None)).order_by(MdItem.item_no)):
            no = (it.drawing_no or "").strip()
            if no and no not in known:
                by_no.setdefault(no, []).append(it)
        links = 0
        for no, items in by_no.items():
            d = ds.dwg_create(no, items[0].item_name, erp_pjt_no=items[0].erp_pjt_no, session=s)
            for it in items:
                s.add(MdDrawingItem(dwg_seq=d.dwg_seq, item_seq=it.item_seq))
                links += 1
        s.flush()
        return {"message": f"도면 {len(by_no)}건과 품목 연결 {links}건을 만들었습니다. 도면 파일은 각 도면에서 올리십시오."}
