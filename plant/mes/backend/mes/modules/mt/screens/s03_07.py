"""03-07 자재식별표 (MES 03 5.19절) — 입력·처리 화면. 한 장의 식별표(머리) + 용해번호 대조·피스·투입·송신·04 불출 현황(탭) + 성적서(첨부 탭).

- 새 식별표는 03-06 [식별표 발행] Jump가 채운 새 문서(`init`)의 [저장]으로 발행한다(설계서의 [발행]·[나누어 발행] 버튼이 이 [저장]이다. 12절).
  머리의 `수량`이 한 장의 수량이고, `나눌 수량`(쉼표)을 넣으면 그 수량마다 한 장씩 나누어 발행한다. 합이 미식별 수량 이하여야 한다.
  이미 있는 식별표의 [저장]은 위치만 고친다.
- 버튼(고른 식별표에 한 건씩): [라벨 출력](03-11 PDF, 기능 `MT.RECEIVE`), [대조](기능 `MT.HEAT.VERIFY`: 실물 각인·성적서 용해번호를 직접 넣는다. ERP 값은 미리 채우지
  않는다), [불일치 해제](`MT.MISMATCH.RELEASE`, 사유★), [부적합관리](불일치 식별표에서 05 `ncr_create` 호출, `MT.MISMATCH.RELEASE`), [무효](`MT.TAG.VOID`, 사유★),
  [위치](`MT.RECEIVE`), Jump [절단피스조회](03-08), [자재수령](03-06).
- 성적서 사본이 아직 가져오는 중이거나 실패이면 종이 성적서를 촬영한 파일을 [성적서] 탭(첨부)에 올려야 대조를 저장한다(7.14절).
- 데이터 권한: 읽기 공장·열람 등급(8.3절).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.errors import Conflict, Invalid, NotFound
from plant_common.screen import Action, F, Head, Jump, Screen, ScreenContext, Sheet, Tab, screen

from ...ifm.models import IfOutbox
from ...md.models import MdItem
from ...md.services import md_defect_type
from ...sy import services as _sy
from ...wd.models import WdConsIssue
from ...wd.services import cons_available
from ...nc import services as nc
from .. import tag_services as ts
from ..models import MtIdtag, MtInput, MtIssue, MtPiece
from ..view import tag_rows, worker_name_map
from ._common import like, my_worker, need_func, need_grade, need_read_plant, need_write_plant, plant_cond, run, scope_of

PIECE_COLS = [
    F("piece_seq", "피스", "int", hidden=True),
    F("piece_no", "피스 번호", readonly=True, width=150),
    F("status", "상태", "code", major="3514", readonly=True, width=70),
    F("is_remnant", "잔재", "check", readonly=True, width=50),
    F("length_mm", "길이(mm)", "int", readonly=True, width=80),
    F("qty", "수량", "qty", readonly=True, width=80),
    F("unit_cd", "단위", readonly=True, width=50),
    F("transfer_method", "이기방법", "code", major="3513", readonly=True, width=70),
    F("transfer_mark", "이기 표시", readonly=True, width=200),
    F("verified_at", "이기 확인일시", "datetime", readonly=True, width=140),
    F("location", "위치", readonly=True, width=120),
]
INPUT_COLS = [
    F("input_seq", "투입", "int", hidden=True),
    F("result_no", "실적번호", readonly=True, width=130),
    F("erp_wo_no", "작업지시번호", readonly=True, width=110),
    F("input_kind", "투입구분", "code", major="3515", readonly=True, width=70),
    F("piece_no", "피스", readonly=True, width=150),
    F("qty", "투입수량", "qty", readonly=True, width=90),
    F("input_at", "투입일시", "datetime", readonly=True, width=140),
    F("status", "상태", "code", major="3516", readonly=True, width=60),
]
SEND_COLS = [
    F("outbox_seq", "대기열", "int", hidden=True),
    F("seq_no", "통지 순번", "int", readonly=True, width=70),
    F("state", "상태", "code", major="1516", readonly=True, width=70),
    F("path", "주소", readonly=True, width=180),
    F("try_count", "시도횟수", "int", readonly=True, width=70),
    F("last_error", "마지막오류", readonly=True, width=260),
    F("created_at", "생성일시", "datetime", readonly=True, width=140),
    F("done_at", "완료일시", "datetime", readonly=True, width=140),
]
CONS_COLS = [
    F("cons_issue_seq", "불출", "int", hidden=True),
    F("issued_at", "불출 일시", "datetime", readonly=True, width=140),
    F("welder_nm", "용접사", readonly=True, width=90),
    F("erp_wo_no", "작업지시", readonly=True, width=110),
    F("qty_issued", "불출 수량", "qty", readonly=True, width=90),
    F("qty_returned", "반납 수량", "qty", readonly=True, width=90),
    F("qty_scrapped", "폐기 수량", "qty", readonly=True, width=90),
    F("status", "상태", readonly=True, width=80),
]

VERIFY_FIELDS = ["heat_no", "stamp_heat_no", "cert_heat_no", "verify_result", "verified_by_nm", "verified_at", "mismatch_note",
                 "released_by_nm", "released_at", "release_reason", "ncr_no"]


@screen("03-07")
class IdTagScreen(Screen):
    module = "mt"
    name = "자재식별표"
    kind = "입력"
    buttons = ["new", "query", "save"]
    attach = True
    attach_source = ("mt_issue", "issue_seq")
    cond = [
        plant_cond(),
        F("issued_from", "발행일(부터)", "date"), F("issued_to", "발행일(까지)", "date"),
        F("tag_no", "식별표 번호"), F("status", "상태", "code", major="3511"), F("verify_result", "대조결과", "code", major="3512"),
        F("item_name", "품명"), F("lot_no", "LotNo"), F("heat_no", "용해번호"), F("pjt_no", "프로젝트"), F("unit_no", "호기"),
        F("erp_wo_no", "작업지시번호"),
    ]
    head = Head(key=["tag_seq"], fields=[
        F("tag_seq", "식별표", "int", hidden=True),
        F("issue_seq", "출고 통지", "int", hidden=True),
        F("plant_seq", "공장", "int", hidden=True),
        F("tag_no", "식별표 번호", readonly=True),
        F("erp_out_no", "출고번호", readonly=True),
        F("erp_out_serl", "행", "int", readonly=True),
        F("erp_wo_no", "작업지시번호", readonly=True),
        F("pjt_no", "프로젝트번호", readonly=True),
        F("unit_no", "호기번호", readonly=True),
        F("item_seq", "품번/품명", "help", help="item", readonly=True),
        F("spec", "규격", readonly=True),
        F("lot_no", "LotNo", readonly=True),
        F("heat_no", "용해번호(ERP)", readonly=True),
        F("mill_cert_no", "자재성적서번호", readonly=True),
        F("qty", "수량", "qty", required=True, key_edit=True),
        F("split_qtys", "나눌 수량(쉼표, 나누어 발행)", key_edit=True),
        F("unit_cd", "단위", readonly=True),
        F("used_qty", "사용 수량", "qty", readonly=True),
        F("remain_qty", "남은 수량", "qty", readonly=True),
        F("status", "상태", "code", major="3511", readonly=True),
        F("location", "위치"),
        F("sec_grade", "등급", "code", major="1511", readonly=True),
        F("issued_by_nm", "발행한 사람", readonly=True),
        F("issued_at", "발행일시", "datetime", readonly=True),
        F("print_count", "출력 횟수", "int", readonly=True),
        F("attach_group_seq", "성적서", "int", hidden=True),
        # 용해번호 대조 탭
        F("stamp_heat_no", "실물 각인·표시 값", readonly=True),
        F("cert_heat_no", "성적서의 용해번호", readonly=True),
        F("verify_result", "결과", "code", major="3512", readonly=True),
        F("verified_by_nm", "대조한 사람", readonly=True),
        F("verified_at", "대조일시", "datetime", readonly=True),
        F("mismatch_note", "불일치 메모", readonly=True),
        F("released_by_nm", "해제한 사람", readonly=True),
        F("released_at", "해제일시", "datetime", readonly=True),
        F("release_reason", "해제 사유", readonly=True),
        F("ncr_no", "부적합번호", readonly=True),
        # 04 불출 현황 탭
        F("cons_qty", "불출 가능 수량", "qty", readonly=True),
        F("cons_ok", "불출 가능 여부", readonly=True),
        F("cons_reasons", "막는 사유", readonly=True),
    ])
    sheets = [
        Sheet(id="pieces", label="피스", key=["piece_seq"], columns=PIECE_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="inputs", label="투입", key=["input_seq"], columns=INPUT_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="outbox", label="송신", key=["outbox_seq"], columns=SEND_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="cons", label="04 불출 대장", key=["cons_issue_seq"], columns=CONS_COLS, editable=False, row_add=False, row_delete=False),
    ]
    tabs = [
        Tab(id="verify", label="용해번호 대조", blocks=[], head_fields=VERIFY_FIELDS[1:]),
        Tab(id="pieces", label="피스", blocks=["pieces"]),
        Tab(id="inputs", label="투입", blocks=["inputs"]),
        Tab(id="outbox", label="송신", blocks=["outbox"]),
        Tab(id="cons", label="04 불출 현황", blocks=["cons"], head_fields=["cons_qty", "cons_ok", "cons_reasons"]),
    ]
    actions = [
        Action(id="print", label="라벨 출력", need="read", scope="doc", action_cd="MT.RECEIVE"),
        Action(id="verify", label="대조", need="rw", scope="doc", action_cd="MT.HEAT.VERIFY", params=[
            F("stamp_heat_no", "실물 각인·표시 값", required=True), F("cert_heat_no", "성적서의 용해번호", required=True),
            F("note", "불일치 메모", "textarea")]),
        Action(id="release", label="불일치 해제", need="rw", scope="doc", action_cd="MT.MISMATCH.RELEASE", ask="불일치를 해제하고 다시 대조하게 하시겠습니까?",
               params=[F("reason", "해제 사유", "textarea", required=True)]),
        Action(id="ncr", label="부적합관리", need="rw", scope="doc", action_cd="MT.MISMATCH.RELEASE", params=[
            F("defect_type_cd", "불량유형 코드", required=True), F("content", "부적합 내용", "textarea", required=True)]),
        Action(id="void", label="무효", need="rw", scope="doc", action_cd="MT.TAG.VOID", ask="식별표를 무효로 하시겠습니까?",
               params=[F("reason", "무효 사유", "textarea", required=True)]),
        Action(id="location", label="위치", need="rw", scope="doc", action_cd="MT.RECEIVE", params=[F("location", "위치")]),
    ]
    jumps = [
        Jump(id="to_piece", label="절단피스조회", target="03-08", **{"from": "head"}),
        Jump(id="to_receive", label="자재수령", target="03-06", **{"from": "head"}),
    ]

    # ------------------------------------------------------------ 조회
    def _find(self, ctx: ScreenContext, cond: dict, key: dict | None) -> MtIdtag | None:
        s = ctx.session
        if key and key.get("tag_seq"):
            t = s.get(MtIdtag, int(key["tag_seq"]))
            if t is None:
                raise NotFound("없는 식별표입니다. 다시 조회하십시오.")
            return t
        plant = cond.get("plant_seq")
        if plant is None:
            raise Invalid("공장을 고르십시오.")
        need_read_plant(ctx, plant)
        sc = scope_of(ctx)
        q = select(MtIdtag).where(MtIdtag.plant_seq == plant, MtIdtag.sec_grade.in_(sc.grades or ["-"]))
        if cond.get("issued_from"):
            q = q.where(MtIdtag.issued_at >= cond["issued_from"])
        if cond.get("issued_to"):
            from datetime import datetime, time, timedelta

            q = q.where(MtIdtag.issued_at < datetime.combine(cond["issued_to"] + timedelta(days=1), time.min))
        if cond.get("tag_no"):
            q = q.where(MtIdtag.tag_no.like(like(cond["tag_no"])))
        for col in ("status", "verify_result"):
            if cond.get(col):
                q = q.where(getattr(MtIdtag, col) == cond[col])
        for col in ("lot_no", "heat_no", "pjt_no", "unit_no"):
            if cond.get(col):
                q = q.where(getattr(MtIdtag, col).like(like(cond[col])))
        if cond.get("item_name"):
            q = q.where(MtIdtag.item_seq.in_(select(MdItem.item_seq).where(MdItem.item_name.like(like(cond["item_name"])))))
        if cond.get("erp_wo_no"):
            q = q.where(MtIdtag.issue_seq.in_(select(MtIssue.issue_seq).where(MtIssue.erp_wo_no.like(like(cond["erp_wo_no"])))))
        return s.scalars(q.order_by(MtIdtag.tag_no.desc())).first()

    def _head(self, ctx: ScreenContext, t: MtIdtag) -> dict:
        s = ctx.session
        row = tag_rows(s, [t])[0]
        iss = s.get(MtIssue, t.issue_seq)
        row.update(erp_out_no=iss.erp_out_no if iss else None, erp_out_serl=iss.erp_out_serl if iss else None,
                   erp_wo_no=iss.erp_wo_no if iss else None, attach_group_seq=iss.attach_group_seq if iss else None, split_qtys=None,
                   cons_qty=None, cons_ok=None, cons_reasons=None)
        row["item_seq"] = t.item_seq
        row["item_no"], row["item_nm"] = row.get("item_no"), row.get("item_name")
        if ts.is_consumable(s, t.item_seq):
            try:
                c = cons_available(t.tag_seq, session=s)
                row.update(cons_qty=c.get("qty"), cons_ok="가능" if c.get("ok") else "불가", cons_reasons=" / ".join(c.get("reasons") or []))
            except NotImplementedError:  # 04가 아직 구현하지 않았다
                row.update(cons_ok="(04 미연결)")
        return row

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        t = self._find(ctx, cond, key)
        if t is None:
            return {"head": None, "sheets": {"pieces": {"rows": []}, "inputs": {"rows": []}, "outbox": {"rows": []}, "cons": {"rows": []}}}
        need_read_plant(ctx, t.plant_seq)
        if _sy.grade_level(t.sec_grade, session=s) > scope_of(ctx).level:
            raise Conflict("이 식별표의 등급이 열람 상한을 넘어 볼 수 없습니다.")
        pieces = [{c: getattr(p, c) for c in ("piece_seq", "piece_no", "status", "is_remnant", "length_mm", "qty", "unit_cd", "transfer_method",
                                              "transfer_mark", "verified_at", "location")}
                  for p in s.scalars(select(MtPiece).where(MtPiece.tag_seq == t.tag_seq).order_by(MtPiece.piece_no))]
        inputs = []
        for i in s.scalars(select(MtInput).where(MtInput.tag_seq == t.tag_seq).order_by(MtInput.input_seq)):
            from ...pp.models import PpResult
            from ...wo.models import WoWorkorder

            res, wo = s.get(PpResult, i.result_seq), s.get(WoWorkorder, i.wo_seq)
            p = s.get(MtPiece, i.piece_seq) if i.piece_seq else None
            inputs.append({"input_seq": i.input_seq, "result_no": res.result_no if res else None, "erp_wo_no": wo.erp_wo_no if wo else None,
                           "input_kind": i.input_kind, "piece_no": p.piece_no if p else None, "qty": i.qty, "input_at": i.input_at, "status": i.status})
        outbox = [{"outbox_seq": o.outbox_seq, "seq_no": o.seq_no, "state": o.state, "path": o.path, "try_count": o.try_count,
                   "last_error": o.last_error, "created_at": o.created_at, "done_at": o.done_at}
                  for o in s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-MES-05", IfOutbox.if_key == t.tag_no).order_by(IfOutbox.outbox_seq.desc()))]
        cons = []
        if ts.is_consumable(s, t.item_seq):
            names = worker_name_map(s, {c.welder_seq for c in s.scalars(select(WdConsIssue).where(WdConsIssue.tag_seq == t.tag_seq))})
            from ...wo.models import WoWorkorder as _Wo

            for c in s.scalars(select(WdConsIssue).where(WdConsIssue.tag_seq == t.tag_seq).order_by(WdConsIssue.issued_at.desc())):
                wo = s.get(_Wo, c.wo_seq)
                cons.append({"cons_issue_seq": c.issue_seq, "issued_at": c.issued_at, "welder_nm": names.get(c.welder_seq),
                             "erp_wo_no": wo.erp_wo_no if wo else None, "qty_issued": c.qty_issued, "qty_returned": c.qty_returned,
                             "qty_scrapped": c.qty_scrapped, "status": _sy.code_name(c.status, session=s)})
        return {"head": self._head(ctx, t), "sheets": {"pieces": {"rows": pieces}, "inputs": {"rows": inputs}, "outbox": {"rows": outbox},
                                                       "cons": {"rows": cons}}}

    # ------------------------------------------------------------ 저장 = 발행·위치
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        if not head:
            raise Invalid("저장할 식별표가 없습니다.")
        need_func(ctx, "MT.RECEIVE", "식별표 발행·위치")
        if head.get("_state") == "A" or not head.get("tag_seq"):
            issue_seq = head.get("issue_seq")
            if not issue_seq:
                raise Invalid("출고 통지를 고르십시오. 03-06 자재수령에서 [식별표 발행]을 누르십시오.")
            iss = s.get(MtIssue, int(issue_seq))
            if iss is None:
                raise NotFound("없는 출고 통지입니다.")
            need_write_plant(ctx, iss.plant_seq)
            need_grade(ctx, iss.sec_grade, "이 출고 통지")
            split = [x.strip() for x in str(head.get("split_qtys") or "").split(",") if x.strip()]
            qtys = split or [head.get("qty")]
            made = run(ts.mt_tag_issue, iss.issue_seq, qtys, worker_seq=my_worker(ctx), location=head.get("location"), session=s)
            nos = ", ".join(m["tag_no"] for m in made)
            return {"key": {"tag_seq": made[0]["tag_seq"]}, "message": f"식별표 {len(made)}장을 발행했습니다: {nos}. 라벨을 출력해 실물에 붙이십시오."}
        t = s.get(MtIdtag, int(head["tag_seq"]))
        if t is None:
            raise NotFound("없는 식별표입니다.")
        need_write_plant(ctx, t.plant_seq)
        need_grade(ctx, t.sec_grade, "이 식별표")
        run(ts.mt_set_location, "식별표", t.tag_seq, head.get("location"), session=s)
        return {"key": {"tag_seq": t.tag_seq}, "message": "저장했습니다."}

    # ------------------------------------------------------------ 버튼
    def _tag(self, ctx: ScreenContext, key: dict | None, *, write: bool = True) -> MtIdtag:
        if not key or not key.get("tag_seq"):
            raise Invalid("식별표를 먼저 조회하십시오.")
        t = ctx.session.get(MtIdtag, int(key["tag_seq"]))
        if t is None:
            raise NotFound("없는 식별표입니다.")
        (need_write_plant if write else need_read_plant)(ctx, t.plant_seq)
        need_grade(ctx, t.sec_grade, "이 식별표")
        return t

    def action_print(self, ctx, key, rows, params) -> dict:
        t = self._tag(ctx, key, write=False)
        return {"message": "라벨 PDF를 엽니다.", "open_url": f"/api/v1/mes/mt/labels?kind=tag&no={t.tag_no}"}

    def action_verify(self, ctx, key, rows, params) -> dict:
        t = self._tag(ctx, key)
        r = run(ts.mt_tag_verify, t.tag_seq, params.get("stamp_heat_no"), params.get("cert_heat_no"), worker_seq=my_worker(ctx),
                note=params.get("note"), session=ctx.session)
        return {"message": f"대조 결과: {r['verify_result_name']}. 식별표 상태 {r['status_name']}."}

    def action_release(self, ctx, key, rows, params) -> dict:
        t = self._tag(ctx, key)
        run(ts.mt_tag_release_mismatch, t.tag_seq, params.get("reason"), worker_seq=my_worker(ctx), session=ctx.session)
        return {"message": "불일치를 해제했습니다. 다시 대조하십시오."}

    def action_ncr(self, ctx, key, rows, params) -> dict:
        s = ctx.session
        t = self._tag(ctx, key)
        if _sy.code_name(t.status, session=s) != "불일치":
            raise Conflict("불일치 상태의 식별표에서만 부적합을 발행합니다.")
        dt = md_defect_type(params["defect_type_cd"], session=s)
        if dt is None:
            raise Invalid(f"알 수 없는 불량유형 코드입니다: {params['defect_type_cd']}")
        res = nc.ncr_create(
                {"channel": "관리화면", "wo_seq": t.wo_seq, "result_seq": None, "worker_seq": my_worker(ctx), "term_seq": None,
                 "user_seq": ctx.user.user_seq, "who": ctx.user, "src": "MT_TAG", "src_seq": t.tag_seq, "found_insp_seq": None,
                 "targets": [{"target_kind": "식별표", "tag_seq": t.tag_seq, "target_no": t.tag_no, "qty": t.qty}]},
                {"defect_type_seq": dt.defect_type_seq, "content": params["content"], "found_via": "자재대조", "lot_no": t.lot_no, "qty": t.qty},
                "발행", session=s)
        if res.get("ncr_no"):
            ts.mt_tag_set_ncr(t.tag_seq, res["ncr_no"], session=s)
        return {"message": f"부적합 {res.get('ncr_no') or ''}을(를) 발행했습니다."}

    def action_void(self, ctx, key, rows, params) -> dict:
        t = self._tag(ctx, key)
        r = run(ts.mt_tag_void, t.tag_seq, params.get("reason"), worker_seq=my_worker(ctx), session=ctx.session)
        return {"message": f"무효로 했습니다. {r['notice']}"}

    def action_location(self, ctx, key, rows, params) -> dict:
        t = self._tag(ctx, key)
        run(ts.mt_set_location, "식별표", t.tag_seq, params.get("location"), session=ctx.session)
        return {"message": "위치를 저장했습니다."}

    # ------------------------------------------------------------ Jump
    def jump_to_piece(self, ctx, rows) -> dict:
        t = ctx.session.get(MtIdtag, int(rows[0]["tag_seq"])) if rows and rows[0].get("tag_seq") else None
        if t is None:
            raise Invalid("식별표를 먼저 조회하십시오.")
        return {"program_id": "03-08", "cond": {"plant_seq": t.plant_seq, "tag_no": t.tag_no}}

    def jump_to_receive(self, ctx, rows) -> dict:
        r = rows[0] if rows else {}
        return {"program_id": "03-06", "cond": {"plant_seq": r.get("plant_seq"), "erp_out_no": r.get("erp_out_no")}}
