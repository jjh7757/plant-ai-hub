"""01-15 품목정보조회 (MES 01 5.15절, 7.2·9.6절, 6.6절 `md_item`·`md_bom`·`md_item_routing`·`md_item_proc_wc`).

- 위 시트 `item`(품목, `select_query`)의 행을 고르면 `key={item_seq}`, `from="item"`으로 다시 조회해 아래 탭의 시트(BOM·공정흐름·도면·표준류)만 준다.
  [공정흐름] 탭은 위 `routing`(품목별공정흐름유형, `select_query`) → 가운데 `rstep`(공정 순서) → 아래 `ipwc`(제품별공정별워크센터)이고, `routing`의 행을 고르면
  `key={item_seq, routing_seq}`, `from="routing"`으로 `rstep`·`ipwc`만 다시 준다.
- ERP 칸은 모두 회색이다. 고치는 것은 **품목 약호**뿐(영문 대문자·숫자 2~10자). 이음이 이미 있는 품목의 약호는 바꿀 수 없다 — 04 `joint_count(item_seq)` > 0이면 409
  (`admin_services.joint_count`가 04를 부르는 자리이고 04가 아직 없으면 0이다).
- **등급 가림**(7.2절): `grade_ceiling`(등급 상한)보다 등급이 높은 품목은 품명·규격·도면번호를 `***`로 가리고 엑셀에서 뺀다. BOM의 자품명·규격도 같다.
  가린 품목은 약호도 못 고친다(403). 품명 조건으로 가려진 값을 짐작하지 못하게 품명 조건은 상한 안의 품목만 맞춘다.
- [보기]는 개정의 열람 판정(`can_view_doc`)을 거친 뒤 P01-04 뷰어 주소를 `open_url`로 준다.
- 약호 안내(5.15절 "품목 약호 칸 옆에 이 안내를 띄운다")는 화면 틀에 칸별 안내 속성이 없어 시트 이름에 적었다.
"""

from __future__ import annotations

import re

from sqlalchemy import select

from plant_common.codes import code_name
from plant_common.errors import Conflict, Errors, Forbidden, Invalid, NotFound
from plant_common.screen import Action, F, Jump, Screen, ScreenContext, Sheet, Tab, check_updated_at, screen

from ...sy.services import can_view_doc, grade_ceiling, grade_level
from ..admin_services import joint_count
from ..doc_services import doc_open_url
from ..models import (
    MdBom, MdDrawing, MdDrawingItem, MdDrawingRev, MdItem, MdItemProcWc, MdItemRouting, MdProc, MdRouting, MdRoutingStep,
    MdStdDoc, MdStdDocRev, MdStdDocScope, MdWorkcenter,
)

PID = "01-15"
ABBR = re.compile(r"^[A-Z0-9]{2,10}$")
MASK = "***"
# 엑셀 시트 이름으로도 쓰이므로 `: / \ ? * [ ]` 글자는 넣지 않는다
ABBR_NOTE = ("품목 (약호는 영문 대문자·숫자 2~10자. 이음번호의 일련번호는 약호와 이음유형마다 이어 세므로 "
             "호기마다 1부터 시작하려면 약호에 호기를 담으십시오. 예 1호기 HPEV1)")

ITEM_COLS = [
    F("item_seq", "품목", "int", hidden=True),
    F("masked", "등급 가림", "check", hidden=True, readonly=True),
    F("item_no", "품번", readonly=True, width=170),
    F("item_name", "품명", readonly=True, width=200),
    F("spec", "규격", readonly=True, width=160),
    F("asset_name", "품목자산분류", readonly=True, width=90),
    F("item_class_name", "품목소분류", readonly=True, width=110),
    F("base_unit_name", "기준단위", readonly=True, width=60),
    F("proc_type", "조달구분", "code", major="1107", readonly=True, width=80),
    F("is_lot", "Lot관리", "check", readonly=True, width=60),
    F("material", "재질", readonly=True, width=100),
    F("drawing_no", "도면번호", readonly=True, width=150),
    F("item_status", "품목상태", "code", major="1105", readonly=True, width=70),
    F("erp_pjt_no", "프로젝트번호", readonly=True, width=120),
    F("pjt_item_kind", "프로젝트품목구분", "code", major="1114", readonly=True, width=100),
    F("unit_order", "호기순번", "int", readonly=True, width=60),
    F("sec_grade", "등급", "code", major="1511", readonly=True, width=70),
    F("data_origin", "출처", "code", major="1512", readonly=True, width=80),
    F("item_abbr", "품목 약호", required=True, width=90),
    F("erp_changed_at", "최종 수신일시", "datetime", readonly=True, width=140),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]
BOM_COLS = [
    F("bom_seq", "BOM", "int", hidden=True),
    F("bom_rev", "BOM차수", readonly=True, width=60),
    F("serl", "순번", "int", readonly=True, width=50),
    F("child_name", "자품명", readonly=True, width=200),
    F("child_no", "자품번", readonly=True, width=170),
    F("child_spec", "규격", readonly=True, width=160),
    F("unit_cd", "단위", readonly=True, width=50),
    F("qty_numer", "소요량분자", "qty", readonly=True, width=90),
    F("qty_denom", "소요량분모", "qty", readonly=True, width=90),
    F("valid_from", "적용시작일", "date", readonly=True, width=100),
    F("valid_to", "적용종료일", "date", readonly=True, width=100),
]
ROUTING_COLS = [
    F("item_seq", "품목", "int", hidden=True),
    F("routing_seq", "공정흐름유형", "int", hidden=True),
    F("routing_cd", "유형", readonly=True, width=100),
    F("routing_rev", "차수", readonly=True, width=60),
    F("is_default", "기본", "check", readonly=True, width=50),
]
STEP_COLS = [
    F("step_no", "순서", "int", readonly=True, width=60),
    F("proc_label", "공정", readonly=True, width=160),
    F("is_last", "최종공정", "check", readonly=True, width=70),
]
IPWC_COLS = [
    F("step_no", "순서", "int", readonly=True, width=60),
    F("proc_label", "공정", readonly=True, width=140),
    F("wc_label", "워크센터", readonly=True, width=170),
    F("is_default", "기본", "check", readonly=True, width=50),
    F("proc_item_name", "공정품명", readonly=True, width=200),
    F("proc_item_no", "공정품번", readonly=True, width=170),
    F("std_time_min", "표준작업시간(분)", "int", readonly=True, width=100),
]
DOC_COLS = [
    F("doc_kind_nm", "구분", readonly=True, width=80),
    F("rev_seq", "개정", "int", hidden=True),
    F("doc_no", "문서번호", readonly=True, width=150),
    F("title", "제목", readonly=True, width=240),
    F("rev_no", "Rev", readonly=True, width=50),
    F("sec_grade", "등급", "code", major="1511", readonly=True, width=70),
    F("effective_from", "시행일", "date", readonly=True, width=100),
]


@screen(PID)
class ItemInfoScreen(Screen):
    module = "md"
    name = "품목정보조회"
    kind = "조회"
    buttons = ["query", "save"]
    cond = [
        F("asset_name", "품목자산분류"),
        F("item_name", "품명"),
        F("item_no", "품번"),
        F("erp_pjt_no", "프로젝트번호"),
        F("proc_type", "조달구분", "code", major="1107"),
        F("item_status", "품목상태", "code", major="1105"),
        F("sec_grade", "등급", "code", major="1511"),
    ]
    actions = [Action(id="view", label="보기", need="read", scope="rows")]
    jumps = [Jump(id="to_proc", label="공정정보조회", target="01-16", from_="item"),
             Jump(id="to_dwg", label="도면등록", target="01-20", from_="item")]
    tabs = [Tab(id="bom", label="BOM", blocks=["bom"]),
            Tab(id="flow", label="공정흐름", blocks=["routing", "rstep", "ipwc"]),
            Tab(id="doc", label="도면·표준류", blocks=["doc"])]
    sheets = [
        Sheet(id="item", label=ABBR_NOTE, key=["item_seq"], columns=ITEM_COLS, row_add=False, row_delete=False,
              select_query=True),
        Sheet(id="bom", label="BOM", key=["bom_seq"], columns=BOM_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="routing", label="품목별공정흐름유형", key=["item_seq", "routing_seq"], columns=ROUTING_COLS, editable=False,
              row_add=False, row_delete=False, select_query=True),
        Sheet(id="rstep", label="공정 순서", key=["step_no"], columns=STEP_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="ipwc", label="제품별공정별워크센터", key=["step_no", "wc_label"], columns=IPWC_COLS, editable=False,
              row_add=False, row_delete=False),
        Sheet(id="doc", label="도면·표준류", key=["doc_kind_nm", "rev_seq"], columns=DOC_COLS, editable=False, row_add=False,
              row_delete=False),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        level = self._ceiling(ctx)
        if key and key.get("item_seq"):
            it = s.get(MdItem, int(key["item_seq"]))
            if it is None:
                raise NotFound("없는 품목입니다. 다시 조회하십시오.")
            if ctx.query_from == "routing" and key.get("routing_seq"):
                return {"head": None, "sheets": self._flow(s, it, int(key["routing_seq"]))}
            return {"head": None, "sheets": self._detail(s, it, level)}
        q = select(MdItem).order_by(MdItem.item_no).limit(5000)
        for f, col in (("asset_name", MdItem.asset_name), ("item_name", MdItem.item_name), ("item_no", MdItem.item_no),
                       ("erp_pjt_no", MdItem.erp_pjt_no)):
            v = (cond.get(f) or "").strip()
            if v:
                q = q.where(col.contains(v))
        for f in ("proc_type", "item_status", "sec_grade"):
            if cond.get(f):
                q = q.where(getattr(MdItem, f) == cond[f])
        items = list(s.scalars(q))
        if (cond.get("item_name") or "").strip():
            items = [it for it in items if not self._locked(s, it, level)]
        return {"head": None, "sheets": {"item": {"rows": [self._row(s, it, level) for it in items]}}}

    def excel_rows(self, ctx: ScreenContext, cond: dict) -> dict:
        """엑셀에서는 등급 상한을 넘는 품목을 뺀다(7.2절)."""
        res = self.query(ctx, cond, None)
        res["sheets"]["item"]["rows"] = [r for r in res["sheets"]["item"]["rows"] if not r["masked"]]
        return res

    @staticmethod
    def _ceiling(ctx: ScreenContext) -> int:
        return grade_level(grade_ceiling(ctx.user, session=ctx.session), session=ctx.session)

    @staticmethod
    def _locked(s, it: MdItem, level: int) -> bool:
        return grade_level(it.sec_grade, session=s) > level

    def _row(self, s, it: MdItem, level: int) -> dict:
        masked = self._locked(s, it, level)
        return {"item_seq": it.item_seq, "masked": masked, "item_no": it.item_no,
                "item_name": MASK if masked else it.item_name, "spec": MASK if masked else it.spec,
                "asset_name": it.asset_name, "item_class_name": it.item_class_name, "base_unit_name": it.base_unit_name,
                "proc_type": it.proc_type, "is_lot": it.is_lot, "material": it.material,
                "drawing_no": MASK if masked and it.drawing_no else it.drawing_no, "item_status": it.item_status,
                "erp_pjt_no": it.erp_pjt_no, "pjt_item_kind": it.pjt_item_kind, "unit_order": it.unit_order,
                "sec_grade": it.sec_grade, "data_origin": it.data_origin, "item_abbr": it.item_abbr,
                "erp_changed_at": it.erp_changed_at, "updated_at": it.updated_at}

    def _detail(self, s, it: MdItem, level: int) -> dict:
        routings = list(s.execute(
            select(MdItemRouting, MdRouting).join(MdRouting, MdRouting.routing_seq == MdItemRouting.routing_seq)
            .where(MdItemRouting.item_seq == it.item_seq, MdItemRouting.erp_deleted == False)  # noqa: E712
            .order_by(MdRouting.routing_cd, MdRouting.routing_rev)))
        rrows = [{"item_seq": it.item_seq, "routing_seq": r.routing_seq, "routing_cd": r.routing_cd,
                  "routing_rev": r.routing_rev, "is_default": ir.is_default} for ir, r in routings]
        pick = next((r for r in rrows if r["is_default"]), rrows[0] if rrows else None)
        flow = self._flow(s, it, pick["routing_seq"]) if pick else {"rstep": {"rows": []}, "ipwc": {"rows": []}}
        return {"bom": {"rows": self._bom(s, it, level)}, "routing": {"rows": rrows}, **flow,
                "doc": {"rows": self._docs(s, it)}}

    def _bom(self, s, it: MdItem, level: int) -> list[dict]:
        boms = list(s.scalars(select(MdBom).where(MdBom.parent_item_seq == it.item_seq, MdBom.erp_deleted == False)  # noqa: E712
                              .order_by(MdBom.bom_rev, MdBom.serl)))
        kids = {k.item_seq: k for k in s.scalars(select(MdItem).where(MdItem.item_seq.in_({b.child_item_seq for b in boms} or [-1])))}
        rows = []
        for b in boms:
            k = kids.get(b.child_item_seq)
            masked = k is not None and self._locked(s, k, level)
            rows.append({"bom_seq": b.bom_seq, "bom_rev": b.bom_rev, "serl": b.serl,
                         "child_name": (MASK if masked else k.item_name) if k else None,
                         "child_no": k.item_no if k else None, "child_spec": (MASK if masked else k.spec) if k else None,
                         "unit_cd": b.unit_cd, "qty_numer": b.qty_numer, "qty_denom": b.qty_denom,
                         "valid_from": b.valid_from, "valid_to": b.valid_to})
        return rows

    def _flow(self, s, it: MdItem, routing_seq: int) -> dict:
        procs = {p.proc_seq: p for p in s.scalars(select(MdProc))}
        label = lambda seq: (f"{procs[seq].proc_cd} {procs[seq].proc_name}" if seq in procs else None)  # noqa: E731
        steps = list(s.scalars(select(MdRoutingStep).where(MdRoutingStep.routing_seq == routing_seq,
                                                           MdRoutingStep.erp_deleted == False)  # noqa: E712
                               .order_by(MdRoutingStep.step_no)))
        step_proc = {st.step_no: st.proc_seq for st in steps}
        wcs = {w.wc_seq: w for w in s.scalars(select(MdWorkcenter))}
        ip = list(s.scalars(select(MdItemProcWc).where(
            MdItemProcWc.item_seq == it.item_seq, MdItemProcWc.routing_seq == routing_seq,
            MdItemProcWc.erp_deleted == False).order_by(MdItemProcWc.step_no, MdItemProcWc.wc_seq)))  # noqa: E712
        return {
            "rstep": {"rows": [{"step_no": st.step_no, "proc_label": label(st.proc_seq), "is_last": st.is_last} for st in steps]},
            "ipwc": {"rows": [{"step_no": x.step_no, "proc_label": label(step_proc.get(x.step_no)),
                               "wc_label": f"{wcs[x.wc_seq].wc_cd} {wcs[x.wc_seq].wc_name}" if x.wc_seq in wcs else None,
                               "is_default": x.is_default, "proc_item_name": x.proc_item_name,
                               "proc_item_no": x.proc_item_no, "std_time_min": x.std_time_min} for x in ip]},
        }

    def _docs(self, s, it: MdItem) -> list[dict]:
        """이 품목에 걸린 도면(유효 Rev)과 적용 범위에 이 품목이 든 표준류(유효 Rev)."""
        rows = []
        for d, rev in s.execute(select(MdDrawing, MdDrawingRev).join(MdDrawingRev, MdDrawingRev.dwg_rev_seq == MdDrawing.current_rev_seq)
                                .join(MdDrawingItem, MdDrawingItem.dwg_seq == MdDrawing.dwg_seq)
                                .where(MdDrawingItem.item_seq == it.item_seq, MdDrawing.use_yn == True)  # noqa: E712
                                .order_by(MdDrawing.drawing_no)):
            rows.append({"doc_kind_nm": "도면", "rev_seq": rev.dwg_rev_seq, "doc_no": d.drawing_no, "title": d.title,
                         "rev_no": rev.rev_no, "sec_grade": rev.sec_grade, "effective_from": rev.effective_from})
        scoped = select(MdStdDocScope.doc_seq).where(MdStdDocScope.item_seq == it.item_seq)
        for d, rev in s.execute(select(MdStdDoc, MdStdDocRev).join(MdStdDocRev, MdStdDocRev.doc_rev_seq == MdStdDoc.current_rev_seq)
                                .where(MdStdDoc.doc_seq.in_(scoped), MdStdDoc.use_yn == True)  # noqa: E712
                                .order_by(MdStdDoc.doc_no)):
            rows.append({"doc_kind_nm": code_name(d.doc_kind, session=s), "rev_seq": rev.doc_rev_seq, "doc_no": d.doc_no,
                         "title": d.title, "rev_no": rev.rev_no, "sec_grade": rev.sec_grade,
                         "effective_from": rev.effective_from})
        return rows

    # ---------- [보기] ----------
    def action_view(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        r = next((x for x in rows if x.get("rev_seq")), None)
        if r is None:
            raise Invalid("열 문서를 [도면·표준류] 탭에서 고르십시오.")
        kind = r.get("doc_kind_nm") or ""
        if kind not in ("도면", "작업표준서", "검사기준서"):
            raise Invalid("문서 종류를 알 수 없습니다. 다시 조회하십시오.")
        rev = s.get(MdDrawingRev, r["rev_seq"]) if kind == "도면" else s.get(MdStdDocRev, r["rev_seq"])
        if rev is None:
            raise Conflict("없는 개정입니다. 다시 조회하십시오.")
        v = can_view_doc(ctx.user, rev.sec_grade, "관리화면", kind, session=s)
        if v.result == "거부":
            raise Forbidden(f"이 문서를 열 수 없습니다({v.reason}).")
        return {"message": "문서 뷰어를 엽니다.", "open_url": doc_open_url(kind, r["rev_seq"], f"품목정보조회 {r.get('doc_no') or ''}".strip(),
                                                                       session=s)}

    # ---------- 저장 (MES 칸만) ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        level = self._ceiling(ctx)
        errs = Errors()
        plan: list[tuple[MdItem, str]] = []
        for i, r in enumerate(sheets.get("item", [])):
            st = r.get("_state")
            if st in ("A", "D"):
                errs.add("item", i, None, "품목은 ERP 품목 수신(IF-MES-01)으로만 생깁니다. 추가·삭제할 수 없습니다.")
                continue
            if st != "U":
                continue
            it = s.get(MdItem, r.get("item_seq")) if r.get("item_seq") else None
            if it is None:
                errs.add("item", i, "item_no", "없는 품목입니다. 다시 조회하십시오.")
                continue
            if self._locked(s, it, level):
                raise Forbidden("열람 등급 상한을 넘는 품목은 고칠 수 없습니다.")
            check_updated_at(it, r.get("updated_at"))
            abbr = (r.get("item_abbr") or "").strip()
            if not ABBR.match(abbr):
                errs.add("item", i, "item_abbr", "품목 약호는 영문 대문자·숫자 2~10자입니다.")
            plan.append((it, abbr))
        errs.raise_if_any()
        n = 0
        for it, abbr in plan:
            if abbr == it.item_abbr:
                continue
            if joint_count(it.item_seq) > 0:
                raise Conflict(f"{it.item_no}은(는) 이음이 이미 있어 품목 약호를 바꿀 수 없습니다(이음번호가 약호를 씁니다).")
            it.item_abbr = abbr
            n += 1
        s.flush()
        return {"key": None, "message": f"저장했습니다(품목 약호 {n}건)."}

    # ---------- Jump ----------
    def jump_to_proc(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        return {"program_id": "01-16", "cond": {}}

    def jump_to_dwg(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else {}
        return {"program_id": "01-20", "cond": {"item_seq": r["item_seq"]} if r.get("item_seq") else {}}
