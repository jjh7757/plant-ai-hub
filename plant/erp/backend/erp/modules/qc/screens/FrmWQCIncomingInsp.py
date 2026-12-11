"""수입검사입력 (ERP 04 5.5.2절, 6.5절 `qc_incoming_insp`) — 머리 + 검사 시트 + 아래 탭 "검사항목".

- **저장이 곧 검사 확정**이다. 저장하면 설정과 관계없이 같은 트랜잭션에서 03의 구매입고 생성 처리(`pu.services.create_purchase_in`, 03 7.6절)를 부른다:
  입력은 납품 행 키(검사의뢰의 원천 `PUDELV`), 이 행의 `insp_seq`·`serl`, 합격수량, 불합격수량, Lot, 검사일(입고일)이다. 03이 `PU_AUTO_IN_PASS`에 따라 입고를 만들거나
  납품 행에 합격·불합격수량만 남긴다. 04는 `pu_delv_row`에 직접 쓰지 않는다. 돌려받은 입고 행 키(`InRowKey.ref`, 없으면 빈 값)를 `pu_in_ref`에 남긴다.
  그 호출이 막히면(수불마감·프로젝트마감·납품수량 초과) 같은 트랜잭션이라 검사 저장도 되돌려진다.
- 검사 확정 뒤에는 수정·삭제하지 않는다. 확정 취소(03 입고 삭제를 먼저 부르는 처리)는 2차라 1차에서는 막는다(11절): 기존 문서의 저장·행삭제·삭제는 409.
- Lot 관리 품목은 합격수량이 있으면 용해번호·자재성적서번호를 넣고 `성적서대조확인`을 체크해야 저장된다. 용해번호·자재성적서번호의 기본값은 Lot의 값이다
  (비어 있는 Lot 값은 입력한 값으로 채우고, 이미 다른 값이 있으면 막는다 — `lg.services.register_lot`의 규칙).
- **성적서 첨부(행 첨부)**: 자재성적서(MTR) 파일은 Lot(`lg_lot.attach_group_seq`)에 둔다. 시트에서 Lot 행을 고르고 `성적서첨부` 탭에서 올린다
  (공용 화면 틀의 행 첨부, 규격 2.5절). 올린 묶음은 저장 버튼과 무관하게 그 Lot에 바로 걸린다 — 성적서는 검사 판정이 아니라 Lot의 서류이기 때문이다.
  검사 확정 뒤에도 더 올릴 수 있다(성적서는 납품 때 자재와 함께 오지만 늦게 오기도 한다). 지우기는 확정 전에만 된다(확정의 근거를 지우지 못하게, ERP 01 5.0절 정신).
  파일 등급은 그 Lot의 검사의뢰가 속한 프로젝트·품목의 등급 이상이다(개요 4.6절). 그 Lot가 자재출고되면 IF-MES-09 `files`에 실린다(`pj/interfaces/mes_material_issue.py`).
- 검사항목 탭: 검사의뢰마다 검사항목(검사종류 수입검사 항목), 기준값, 측정값, 항목판정을 `item_results` JSON으로 남긴다.
- 검사의뢰의 검사수량(누계)·검사구분을 같은 트랜잭션에서 갱신한다(6.5절).
- 설계서에 없어 정한 것: 합격수량 + 불합격수량 = 검사수량, 검사수량은 검사의뢰의 남은 수량 이하, 판정은 합격·불합격(합격이면 불합격수량 0, 불합격이면 불합격수량 > 0),
  머리 `특이사항`은 비고가 빈 행의 비고에 같이 남김(칸이 없다), 문서 키 `insp_seq`는 최대 + 1.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors, Forbidden, Invalid, NotFound
from plant_common.numbering import next_no
from plant_common import attach as attachmod
from plant_common.screen import F, Head, RowAttach, Screen, ScreenContext, Sheet, Tab, screen

from ....lookups import fill_help
from ...da.models import DaItem
from ...lg.models import LgLot
from ...lg.services import register_lot
from ...pd.req_services import project_visible
from ...pu.services import create_purchase_in
from .. import insp_services as isv
from ..models import QcIncomingInsp, QcInspItem, QcInspReq

HEAD = [
    F("insp_seq", "수입검사", "int", hidden=True),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit"),
    F("insp_date", "검사일", "date", required=True, default="today"),
    F("insp_no", "수입검사번호", key_edit=True),  # 자동 채번. 자동생성이 꺼진 설정에서만 새 문서에 넣는다
    F("insp_dept_seq", "검사부서", "help", help="dept", required=True, default="my_dept"),
    F("inspector_seq", "검사자", "help", help="emp", required=True, default="my_emp", help_ctx=["insp_dept_seq"]),
    F("remark", "특이사항", "textarea", width=6),
]
HELP_MAP = {"insp_req_seq": "insp_req_seq", "insp_req_no": "insp_req_no", "item_seq": "item_seq", "item_no": "item_no", "item_nm": "item_nm",
            "spec": "spec", "req_qty": "req_qty", "src_no": "src_no", "cust_nm": "cust_nm", "lot_seq": "lot_seq", "lot_no": "lot_no",
            "heat_no": "heat_no", "mill_cert_no": "mill_cert_no", "attach_group_seq": "attach_group_seq", "mtr_file_count": "mtr_file_count"}
ITEM_COLS = [
    F("insp_req_seq", "검사의뢰번호", "help", help="qc_insp_req", required=True, key_edit=True, help_ctx=["biz_unit_seq"],
      help_params={"insp_kind": "수입검사"}, help_map=HELP_MAP, width=130),
    F("src_no", "납품번호", readonly=True, width=150),
    F("cust_nm", "거래처", readonly=True, width=130),
    F("item_nm", "품명", readonly=True, width=170),
    F("item_no", "품번", readonly=True, width=120),
    F("spec", "규격", readonly=True, width=120),
    F("req_qty", "의뢰수량", "qty", readonly=True, width=90),
    F("insp_qty", "검사수량", "qty", required=True, width=90),
    F("pass_qty", "합격수량", "qty", required=True, width=90),
    F("fail_qty", "불합격수량", "qty", width=90),
    F("judge", "판정", "code", major="6034", required=True, width=80),
    F("lot_no", "LotNo", readonly=True, width=110),
    F("heat_no", "용해번호", width=110),
    F("mill_cert_no", "자재성적서번호", width=130),
    F("mtr_checked", "성적서대조확인", "check", width=90),
    F("mtr_file_count", "성적서파일", "int", readonly=True, width=80),
    F("attach_group_seq", "성적서첨부묶음", "int", readonly=True, hidden=True),
    F("defect_type_seq", "불량유형", "help", help="defect_type", width=110),
    F("defect_cause_seq", "불량원인", "help", help="defect_cause", width=110),
    F("remark", "비고", width=160),
    F("serl", "순번", "int", hidden=True),
    F("item_seq", "품목", "int", hidden=True),
    F("lot_seq", "Lot", "int", hidden=True),
    F("pu_in_ref", "입고 행 키", readonly=True, hidden=True),
]
RESULT_COLS = [
    F("insp_req_seq", "검사의뢰번호", "help", help="qc_insp_req", required=True, key_edit=True, help_ctx=["biz_unit_seq"],
      help_params={"insp_kind": "수입검사"}, help_map={"insp_req_seq": "insp_req_seq", "insp_req_no": "insp_req_no"}, width=130),
    F("insp_item_seq", "검사항목", "help", help="insp_item", required=True, key_edit=True, help_params={"insp_kind": "수입검사"},
      help_map={"insp_item_seq": "insp_item_seq", "insp_item_cd": "insp_item_cd", "insp_item_nm": "insp_item_nm", "std_value": "std_value"}, width=170),
    F("std_value", "기준값", readonly=True, width=100),
    F("result_value", "측정값", width=100),
    F("item_judge", "항목판정", "code", major="6034", width=90),
]
SAVED = ("insp_date", "insp_dept_seq", "inspector_seq", "biz_unit_seq")


@screen("FrmWQCIncomingInsp")
class IncomingInspScreen(Screen):
    name = "수입검사입력"
    kind = "입력"
    cond = [F("insp_no", "수입검사번호"), F("insp_date_from", "검사일(부터)", "date"), F("insp_date_to", "검사일(까지)", "date"),
            F("insp_req_no", "검사의뢰번호")]
    head = Head(key=["insp_seq"], fields=HEAD)
    sheets = [Sheet(id="items", label="수입검사", key=["insp_seq", "serl"], columns=ITEM_COLS),
              Sheet(id="results", label="검사항목", key=["insp_req_seq", "insp_item_seq"], columns=RESULT_COLS)]
    tabs = [Tab(id="results", label="검사항목", blocks=["results"])]
    row_attach = RowAttach(sheet="items", key="lot_seq", label="성적서첨부", table="lg_lot", key_col="lot_seq")

    # ------------------------------------------------------------ 성적서 첨부(행 첨부 규칙)
    def row_attach_check(self, s, user, row: dict, op: str) -> None:
        """Lot 행 단위 검사. `op`는 read·add·delete. 수입검사 의뢰가 있는 Lot에만, 그 의뢰의 프로젝트 권한이 있을 때만."""
        reqs = isv.lot_incoming_reqs(s, row["lot_seq"])
        if not reqs:
            raise Forbidden("수입검사 의뢰가 없는 Lot입니다. 성적서는 수입검사 대상 Lot에만 올립니다.")
        if (vis := project_visible(s, user, QcInspReq.pjt_seq)) is not None:
            ok = set(s.scalars(select(QcInspReq.insp_req_seq).where(vis, QcInspReq.insp_req_seq.in_([r.insp_req_seq for r in reqs]))))
            if len(ok) != len(reqs):
                raise Forbidden("프로젝트 권한이 없는 Lot입니다.")
        if op == "delete" and isv.lot_inspected(s, reqs):
            raise Conflict("검사가 확정된 Lot의 성적서는 지울 수 없습니다. 늦게 온 성적서는 더 올릴 수 있습니다.")

    def row_attach_grade(self, s, row: dict) -> int | None:
        """파일 등급의 하한: 그 Lot의 검사의뢰가 속한 프로젝트·품목의 등급 중 높은 쪽(개요 4.6절)."""
        return isv.lot_grade_floor(s, row["lot_seq"])

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        first = None
        if key and key.get("insp_seq"):
            first = s.scalars(select(QcIncomingInsp).where(QcIncomingInsp.insp_seq == int(key["insp_seq"]))).first()
            if first is not None:
                isv.assert_insp_doc_access(s, ctx.user, QcIncomingInsp, first.insp_seq)  # 7.1 권한 없는 행이 있으면 머리째 막는다
        else:
            q = select(QcIncomingInsp).order_by(QcIncomingInsp.insp_date.desc(), QcIncomingInsp.insp_seq.desc(), QcIncomingInsp.serl)
            if cond.get("insp_no"):
                q = q.where(QcIncomingInsp.insp_no == str(cond["insp_no"]).strip())
            if cond.get("insp_date_from"):
                q = q.where(QcIncomingInsp.insp_date >= cond["insp_date_from"])
            if cond.get("insp_date_to"):
                q = q.where(QcIncomingInsp.insp_date <= cond["insp_date_to"])
            if cond.get("insp_req_no"):
                q = q.where(QcIncomingInsp.insp_req_seq.in_(select(QcInspReq.insp_req_seq).where(QcInspReq.insp_req_no == cond["insp_req_no"].strip())))
            if (dv := isv.insp_doc_visible(s, ctx.user, QcIncomingInsp)) is not None:
                q = q.where(dv)
            first = s.scalars(q.limit(1)).first()
        if first is None:
            return {"head": None, "sheets": {"items": {"rows": []}, "results": {"rows": []}}}
        docs = list(s.scalars(select(QcIncomingInsp).where(QcIncomingInsp.insp_seq == first.insp_seq).order_by(QcIncomingInsp.serl)))
        head = {f.name: getattr(first, f.name, None) for f in HEAD}
        head["remark"] = isv.common_remark(docs)
        for f, k in (("biz_unit_seq", "biz_unit"), ("insp_dept_seq", "dept"), ("inspector_seq", "emp")):
            fill_help(s, [head], f, k)
        reqs = {r.insp_req_seq: r for r in s.scalars(select(QcInspReq).where(QcInspReq.insp_req_seq.in_({d.insp_req_seq for d in docs} - {None} or [-1])))}
        disp = {r["insp_req_seq"]: r for r in isv.req_rows(s, list(reqs.values()))}
        rows, results = [], []
        for d in docs:
            row = {c.name: getattr(d, c.name, None) for c in ITEM_COLS}
            r = disp.get(d.insp_req_seq, {})
            for k in ("src_no", "cust_nm", "item_nm", "item_no", "spec", "req_qty", "lot_no"):
                row[k] = r.get(k)
            lot = s.get(LgLot, d.lot_seq) if d.lot_seq else None
            row["heat_no"], row["mill_cert_no"] = (lot.heat_no, lot.mill_cert_no) if lot else (None, None)
            row["attach_group_seq"] = lot.attach_group_seq if lot else None
            row["mtr_file_count"] = len(attachmod.list_files(lot.attach_group_seq, session=s)) if lot else 0
            row["insp_req_no"] = r.get("insp_req_no")
            rows.append(row)
            results += isv.results_rows(s, d.insp_req_seq, d.item_results)
        fill_help(s, rows, "defect_type_seq", "defect_type")
        fill_help(s, rows, "defect_cause_seq", "defect_cause")
        if (vis := project_visible(s, ctx.user, QcInspReq.pjt_seq)) is not None:
            ok = set(s.scalars(select(QcInspReq.insp_req_seq).where(vis, QcInspReq.insp_req_seq.in_([d.insp_req_seq for d in docs] or [-1]))))
            rows = [r for r in rows if r["insp_req_seq"] in ok]
            results = [r for r in results if r["insp_req_seq"] in ok]
        return {"head": head, "sheets": {"items": {"rows": rows}, "results": {"rows": results}}}

    # ------------------------------------------------------------ 저장 = 검사 확정
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        head = dict(head or {})
        isv.assert_new_doc_only(head, sheets)
        rows = isv.new_row_check([dict(r) for r in sheets.get("items", [])])
        res_rows = [dict(r) for r in sheets.get("results", [])]
        errs = Errors()
        reqs: dict[int, QcInspReq] = {}
        seen_req: set[int] = set()
        for i, row in enumerate(rows):
            req = s.get(QcInspReq, row.get("insp_req_seq")) if row.get("insp_req_seq") else None
            if req is None:
                errs.add("items", i, "insp_req_seq", "없는 검사의뢰입니다.")
                continue
            if req.insp_kind != code("6031", "수입검사", session=s) or req.src_kind != "PUDELV":
                errs.add("items", i, "insp_req_seq", f"검사의뢰 {req.insp_req_no}은(는) 수입검사 의뢰가 아닙니다.")
                continue
            if req.biz_unit_seq != head.get("biz_unit_seq"):
                errs.add("items", i, "insp_req_seq", f"검사의뢰 {req.insp_req_no}의 사업단위가 머리의 사업단위와 다릅니다.")
            if req.insp_req_seq in seen_req:
                errs.add("items", i, "insp_req_seq", "같은 검사의뢰가 이 문서에 두 번 있습니다.")
            seen_req.add(req.insp_req_seq)
            reqs[i] = req
        errs.raise_if_any()
        if head.get("insp_date") and any(r.req_date and head["insp_date"] < r.req_date for r in reqs.values()):
            errs.add("head", None, "insp_date", "검사일은 검사의뢰일보다 앞설 수 없습니다.")
        if (vis := project_visible(s, ctx.user, QcInspReq.pjt_seq)) is not None:
            ok = set(s.scalars(select(QcInspReq.insp_req_seq).where(vis, QcInspReq.insp_req_seq.in_(list(seen_req)))))
            for i, r in reqs.items():
                if r.insp_req_seq not in ok:
                    errs.add("items", i, "insp_req_seq", "프로젝트 권한이 없는 검사의뢰입니다.")
        qtys: dict[int, tuple] = {}
        for i, row in enumerate(rows):
            req = reqs[i]
            qtys[i] = isv.check_qty_and_judge(s, row, i, req, errs)
            self._check_lot_cert(s, row, i, req, qtys[i][1], errs)
        results = isv.results_by_req(s, res_rows, seen_req, "is_incoming", errs)
        errs.raise_if_any()

        no = next_no("QC_INCOMING", head["insp_date"], session=s)
        if no is None:  # 자동생성이 꺼진 설정: 사람이 넣은 번호의 중복만 본다
            no = (head.get("insp_no") or "").strip()
            if not no:
                errs.add("head", None, "insp_no", "수입검사번호를 넣으십시오(자동 채번이 꺼져 있습니다).")
            elif s.scalars(select(QcIncomingInsp.insp_seq).where(QcIncomingInsp.insp_no == no).limit(1)).first() is not None:
                errs.add("head", None, "insp_no", f"수입검사번호 {no}가 이미 있습니다.")
            errs.raise_if_any()
        insp_seq = isv.next_insp_seq(s, QcIncomingInsp)
        saved: list[QcIncomingInsp] = []
        for i, row in enumerate(rows, start=0):
            req = reqs[i]
            insp, ok_q, fail_q = qtys[i]
            serl = i + 1
            lot = s.get(LgLot, req.lot_seq) if req.lot_seq else None
            if lot is not None and (row.get("heat_no") or row.get("mill_cert_no")):
                register_lot(s, item_seq=lot.item_seq, lot_no=lot.lot_no, src_kind=lot.src_kind or "PUDELV", src_seq=lot.src_seq or 0,
                             heat_no=row.get("heat_no"), mill_cert_no=row.get("mill_cert_no"))
            obj = QcIncomingInsp(
                insp_seq=insp_seq, serl=serl, insp_no=no, insp_date=head["insp_date"], insp_dept_seq=head["insp_dept_seq"],
                inspector_seq=head["inspector_seq"], insp_req_seq=req.insp_req_seq, item_seq=req.item_seq, insp_qty=insp, pass_qty=ok_q,
                fail_qty=fail_q, judge=row["judge"], lot_seq=req.lot_seq, mtr_checked=bool(row.get("mtr_checked")),
                defect_type_seq=row.get("defect_type_seq") or None, defect_cause_seq=row.get("defect_cause_seq") or None,
                item_results=results.get(req.insp_req_seq), remark=row.get("remark") or head.get("remark") or None,
                biz_unit_seq=head["biz_unit_seq"])
            s.add(obj)
            s.flush()
            # 03 구매입고 생성 처리: 합격·불합격수량을 납품 행에 쌓고 설정에 따라 구매입고를 만든다. 막히면 예외로 이 저장 전체가 되돌려진다
            key = create_purchase_in(s, delv_seq=req.src_seq, delv_serl=req.src_serl, insp_seq=insp_seq, insp_serl=serl, pass_qty=ok_q,
                                     fail_qty=fail_q, lot_seq=req.lot_seq, in_date=head["insp_date"])
            obj.pu_in_ref = key.ref if key is not None else None
            isv.refresh_req_after_insp(s, req, insp, [code_name(row["judge"], session=s)])
            saved.append(obj)
        s.flush()
        return {"key": {"insp_seq": insp_seq}, "message": f"저장했습니다(검사 확정). 수입검사번호 {no}"}

    @staticmethod
    def _check_lot_cert(s, row: dict, i: int, req: QcInspReq, ok_q, errs: Errors) -> None:
        """Lot 관리 품목: 합격수량이 있으면 용해번호·자재성적서번호·성적서대조확인이 있어야 한다(5.5.2절)."""
        item = s.get(DaItem, req.item_seq)
        if not (item and item.is_lot):
            return
        lot = s.get(LgLot, req.lot_seq) if req.lot_seq else None
        if lot is None:
            errs.add("items", i, "insp_req_seq", "Lot 관리 품목인데 납품 행에 Lot이 없습니다. 납품입력에서 LotNo를 넣으십시오.")
            return
        heat = (row.get("heat_no") or lot.heat_no or "").strip()
        cert = (row.get("mill_cert_no") or lot.mill_cert_no or "").strip()
        if lot.heat_no and row.get("heat_no") and row["heat_no"].strip() != lot.heat_no:
            errs.add("items", i, "heat_no", f"Lot {lot.lot_no}의 용해번호는 이미 {lot.heat_no}로 등록되어 있어 바꿀 수 없습니다.")
        if lot.mill_cert_no and row.get("mill_cert_no") and row["mill_cert_no"].strip() != lot.mill_cert_no:
            errs.add("items", i, "mill_cert_no", f"Lot {lot.lot_no}의 자재성적서번호는 이미 {lot.mill_cert_no}로 등록되어 있어 바꿀 수 없습니다.")
        if ok_q > 0:
            if not heat:
                errs.add("items", i, "heat_no", "Lot 관리 품목은 용해번호를 넣어야 합격으로 저장됩니다.")
            if not cert:
                errs.add("items", i, "mill_cert_no", "Lot 관리 품목은 자재성적서번호를 넣어야 합격으로 저장됩니다.")
            if not row.get("mtr_checked"):
                errs.add("items", i, "mtr_checked", "Lot 관리 품목은 성적서대조확인을 체크해야 합격으로 저장됩니다.")

    # ------------------------------------------------------------ 삭제
    def delete(self, ctx: ScreenContext, key: dict) -> dict:
        raise Conflict(isv.lock_msg())
