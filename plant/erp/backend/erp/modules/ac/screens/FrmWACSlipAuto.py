"""전표입력(자동전표) 창 (ERP 05 5.16절, 4.4절) — 업무 화면의 [전표처리]가 띄우는 팝업.

전표입력과 같은 머리·시트·합계·탭을 쓴다(`slip_screen.py`). 버튼: 저장, 행삭제, 삭제, [승인처리]/[승인취소], [변경내역],
[결재상신]·[결재상태](결재연동 유형, 9절). [출력]은 만들지 않았다(전표입력과 같은 이유).

여는 법: 업무 화면의 [전표처리]가 `{"open": {"program_id": "FrmWACSlipAuto", "key": {"origin_kind": "PUSETTLE", "origin_seq": 5}}}`를
돌려준다. 키가 `{"slip_seq": …}`이면 그 전표를 연다.
- 원천에 전표가 있으면 그 전표를 보인다.
- 없으면 원천 모듈이 `register_slip_origin(..., build_request=)`로 등록한 요청으로 분개를 미리 만들어 보인다
  (`create_auto_slip(preview=True)`, 저장 전이라 전표번호가 비어 있다).
- [저장]: 서버가 같은 요청으로 분개를 다시 만들고 창에서 바꾼 행(적요·증빙·관리항목 등)만 얹어 `create_auto_slip(draft=…)`로
  저장한다. 계정금액 변경불가면 계정과목·차변·대변, 회계일 변경불가면 회계일을 바꿀 수 없다(서버가 거절한다). 자동승인 유형은
  저장과 함께 승인된다.
- 시스템분개 유형은 원천 처리 화면이 창 없이 저장하므로 이 창에서는 저장하지 않고 읽기만 한다(5.16절).
"""

from __future__ import annotations

from dataclasses import replace

from plant_common.errors import Conflict, Errors
from plant_common.screen import Appr, ChangeLog, ScreenContext, screen

from ....lookups import fill_help
from .. import services
from .. import slip_services as ss
from ..models import AcAccount, AcMgmtItemValue, AcSlip
from ..services import SlipDraft, SlipRowDraft
from ..slip_screen import ACT_APPROVE, ACT_CANCEL, ACT_ORIGIN, ROW_COLS, SlipScreenBase, _changed_rows

ROW_EDIT = [c.name for c in ROW_COLS if not c.readonly and c.name not in ("slip_seq", "serl")]


@screen("FrmWACSlipAuto")
class SlipAutoScreen(SlipScreenBase):
    name = "전표입력(자동전표)"
    kind = "입력"
    buttons = ["query", "save", "delete_row", "delete"]
    actions = [ACT_APPROVE, ACT_CANCEL, ACT_ORIGIN]
    change_log = ChangeLog(tables=["ac_slip", "ac_slip_row"], key="slip_seq")
    appr = Appr(doc_kind_cd="Slip", key="slip_seq")

    # ---------------------------------------------------------------- 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("origin_kind") and not key.get("slip_seq"):
            kind, seq = str(key["origin_kind"]), int(key["origin_seq"])
            slip = ss_slip_by_origin(s, kind, seq)
            if slip is not None:
                return self.doc(ctx, slip)
            req = self.request_of(s, kind, seq)
            res = services.create_auto_slip(s, req, preview=True, user_seq=ctx.user.user_seq)
            return self.preview_doc(ctx, req, res.draft)
        return super().query(ctx, cond, key)

    def request_of(self, s, kind: str, seq: int) -> services.AutoSlipRequest:
        h = services.SLIP_ORIGINS.get(kind)
        if h is None or h.build_request is None:
            raise Conflict(f"원천 종류 {kind}의 전표 만들기 요청이 등록되지 않았습니다. 원천 화면의 [전표처리]로 여십시오.")
        return h.build_request(s, seq)

    def preview_doc(self, ctx: ScreenContext, req: services.AutoSlipRequest, d: SlipDraft) -> dict:
        s = ctx.session
        t = ss.slip_type_by_name(s, req.slip_type)
        h = d.head
        head = {"slip_seq": None, "slip_no": None, "acct_slip_no": None, "dept_seq": h.dept_seq, "emp_seq": h.emp_seq,
                "acc_unit_seq": h.acc_unit_seq, "slip_unit_seq": h.slip_unit_seq, "slip_type_seq": t.slip_type_seq,
                "acct_date": h.acct_date, "remark": h.remark, "is_approved": False, "appr_disp": None,
                "origin_program": t.origin_program, "origin_no": ss.origin_no(s, req.origin_kind, req.origin_seq),
                "origin_kind": req.origin_kind, "origin_seq": req.origin_seq, "need_appr": bool(t.need_appr),
                "journal_method_nm": ss.method_name(t), "notices": d.notices}
        for f, kind in (("dept_seq", "dept"), ("emp_seq", "emp"), ("acc_unit_seq", "acc_unit"), ("slip_unit_seq", "ac_slip_unit"),
                        ("slip_type_seq", "ac_slip_type")):
            fill_help(s, [head], f, kind)
        return {"head": head, "sheets": self.sheet_blocks(s, d.rows)}

    # ---------------------------------------------------------------- 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict[str, list[dict]]) -> dict:
        if head is None or head.get("slip_seq"):
            return super().save(ctx, head, sheets)
        if not head.get("origin_kind") or head.get("origin_seq") is None:
            raise Conflict("자동전표는 원천 화면의 [전표처리]로 연 창에서 저장합니다.")
        s = ctx.session
        kind, seq = str(head["origin_kind"]), int(head["origin_seq"])
        if ss_slip_by_origin(s, kind, seq) is not None:
            raise Conflict("이 원천 문서에는 이미 전표가 있습니다. 다시 조회하십시오.")
        req = self.request_of(s, kind, seq)
        t = ss.slip_type_by_name(s, req.slip_type)
        if ss.method_name(t) == "시스템분개":
            raise Conflict(f"전표유형 {t.slip_type_name}은 시스템분개라 원천 처리 화면이 창 없이 저장합니다.")
        base = services.create_auto_slip(s, req, preview=True, user_seq=ctx.user.user_seq).draft
        draft = self.overlay(s, base, head, sheets)
        res = services.create_auto_slip(s, req, draft=draft, user_seq=ctx.user.user_seq)
        msg = f"전표 {res.slip_no}를 저장했습니다." + (f" 승인했습니다(회계전표번호 {res.acct_slip_no})." if res.is_approved else "")
        return {"key": {"slip_seq": res.slip_seq}, "message": " ".join([msg, *res.draft.notices])}

    def overlay(self, s, base: SlipDraft, head: dict, sheets: dict[str, list[dict]]) -> SlipDraft:
        """창에서 바꾼 머리·행을 서버가 다시 만든 분개에 얹는다(바꾸지 않은 행은 서버 값 그대로)."""
        h = replace(base.head)
        for f in ("acct_date", "remark", "dept_seq", "emp_seq"):
            if f in head and head[f] not in ("", None):
                setattr(h, f, head[f])
        rows = {r.serl: replace(r, mgmt_values=dict(r.mgmt_values)) for r in base.rows}
        errs = Errors()
        for i, row in enumerate(_changed_rows(sheets.get("rows"))):
            n, st = row.get("serl"), row.get("_state")
            if st == "D":
                rows.pop(n, None)
                continue
            if st == "A":
                if n in rows:
                    errs.add("rows", i, "serl", f"행번호 {n}이(가) 이미 있습니다.")
                    continue
                rows[n] = SlipRowDraft(serl=n, acct_seq=row.get("acct_seq"))
            r = rows.get(n)
            if r is None:
                errs.add("rows", i, "serl", f"행번호 {n}이(가) 없습니다.")
                continue
            for f in ROW_EDIT:
                if f in row:
                    setattr(r, f, row[f] if row[f] != "" else None)
            r.dr_amt, r.cr_amt = int(r.dr_amt or 0), int(r.cr_amt or 0)
            acct = s.get(AcAccount, r.acct_seq) if r.acct_seq else None
            if r.acct_sub_seq and acct is not None and acct.mgmt1_seq:
                v = s.get(AcMgmtItemValue, (acct.mgmt1_seq, r.acct_sub_seq))
                if v is not None:
                    r.mgmt_values[1] = v.value_name
        for i, row in enumerate(_changed_rows(sheets.get("extra"))):
            # 자동전표 요청에는 통화·환율·외화금액·출납예정일이 없다: 저장한 뒤 이 창이나 전표입력에서 넣는다 [자체]
            errs.add("extra", i, "serl", "추가정보는 전표를 저장한 뒤에 넣으십시오.")
        for i, row in enumerate(_changed_rows(sheets.get("mgmt"))):
            r = rows.get(row.get("serl"))
            n = int(row.get("mgmt_no") or 0)
            if r is None or not (1 <= n <= 4):
                errs.add("mgmt", i, "serl", "관리항목의 행번호·순번이 맞지 않습니다.")
                continue
            v = row.get("mgmt_value")
            if v in (None, ""):
                r.mgmt_values.pop(n, None)
            else:
                r.mgmt_values[n] = str(v)[:100]
        errs.raise_if_any()
        return SlipDraft(head=h, rows=[rows[k] for k in sorted(rows)], notices=list(base.notices))


def ss_slip_by_origin(s, kind: str, seq: int) -> AcSlip | None:
    from sqlalchemy import select

    return s.scalars(select(AcSlip).where(AcSlip.origin_kind == kind, AcSlip.origin_seq == seq)).first()

