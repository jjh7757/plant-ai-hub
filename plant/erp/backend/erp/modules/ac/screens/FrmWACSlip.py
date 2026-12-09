"""전표입력 (ERP 05 5.15절) — 프로세스 메뉴 `ACS-001` [회계] 전표.

머리·시트·탭·저장 규칙은 `slip_screen.py`(전표입력(자동전표) 창과 같이 쓴다). 이 화면만의 것:
- 새 전표는 수기분개 유형(일반전표·기초잔액)만 만든다. 자동전표 유형은 원천 화면 [전표처리]가 만든다(4.4절).
- [복사하여저장]: 지금 전표의 머리·행을 새 전표(새 번호, 미승인)로 저장하고 연다. 수기분개 유형만. [자체: 제품 툴바 이름만 있음]
- [승인처리]·[승인취소]: Action권한 `AC.SLIP.APPROVE`(8절). 결재연동 유형은 결재 완료로만 승인된다(5.15절 ④).
- [결재상신]·[결재상태]: 결재 연동 문서 `Slip`(9절 IF-GW-02·05). 본문은 `approvals/slip.py`.
- [변경내역]: `ac_slip`·`ac_slip_row`.
- 조회조건(설계서에 없다): 회계단위, 전표번호. 키 없는 조회는 조건에 맞는 최근 전표 한 건. [자체]
- [출력]은 출력 양식(2차 공용 기능)이 없어 만들지 않았다.
"""

from __future__ import annotations

from plant_common.errors import Conflict
from plant_common.screen import Action, Appr, ChangeLog, F, ScreenContext, screen

from ..services import SlipHeadDraft, SlipRowDraft
from .. import slip_services as ss
from ..slip_screen import ACT_APPROVE, ACT_CANCEL, ACT_ORIGIN, SlipScreenBase


@screen("FrmWACSlip")
class SlipScreen(SlipScreenBase):
    name = "전표입력"
    kind = "입력"
    cond = [F("acc_unit_seq", "회계단위", "help", help="acc_unit"), F("slip_no", "전표번호")]
    actions = [
        Action(id="copy_save", label="복사하여저장", need="rw", scope="doc", ask="이 전표를 복사해 새 전표로 저장하시겠습니까?"),
        ACT_APPROVE, ACT_CANCEL, ACT_ORIGIN,
    ]
    change_log = ChangeLog(tables=["ac_slip", "ac_slip_row"], key="slip_seq")
    appr = Appr(doc_kind_cd="Slip", key="slip_seq")

    def action_copy_save(self, ctx: ScreenContext, key, rows, params) -> dict:
        s = ctx.session
        src = self.get_slip(ctx, key)
        t = ss.slip_type_of(s, src)
        if ss.method_name(t) != "수기분개" or not t.use_yn:
            raise Conflict("복사하여저장은 사용 중인 수기분개 유형의 전표만 할 수 있습니다.")
        src_rows = ss.slip_rows(s, src.slip_seq)
        drafts = []
        for r in src_rows:
            d = SlipRowDraft(serl=r.serl, acct_seq=r.acct_seq, dr_amt=int(r.dr_amt or 0), cr_amt=int(r.cr_amt or 0), summary=r.summary,
                             evidence_cd=r.evidence_cd, own_dept_seq=r.own_dept_seq, cc_seq=r.cc_seq, cost_item_kind=r.cost_item_kind,
                             cost_item_seq=r.cost_item_seq, pjt_seq=r.pjt_seq, unit_seq=r.unit_seq, cust_seq=r.cust_seq,
                             acct_sub_seq=r.acct_sub_seq, mgmt_values={n: getattr(r, f"mgmt{n}_value") for n in range(1, 5)
                                                                       if getattr(r, f"mgmt{n}_value")})
            drafts.append(d)
        errs = ss.validate_rows(s, t, drafts, user=ctx.user)
        errs.raise_if_any()
        sup = ss.is_super(s, ctx.user)
        ss.ensure_open(s, t, src.acc_unit_seq, src.acct_date, op="write", has_cost=ss.has_cost_account(s, drafts), super_user=sup)
        head = SlipHeadDraft(slip_type_seq=t.slip_type_seq, acc_unit_seq=src.acc_unit_seq, slip_unit_seq=src.slip_unit_seq,
                             acct_date=src.acct_date, biz_unit_seq=src.biz_unit_seq, dept_seq=ctx.user.dept_seq or src.dept_seq,
                             emp_seq=ctx.user.emp_seq or src.emp_seq, remark=src.remark)
        new = ss.write_slip(s, head, drafts, t)
        for r, d in zip(ss.slip_rows(s, new.slip_seq), drafts):
            for n in ("currency", "exch_rate", "fc_amt", "due_date"):
                setattr(r, n, getattr(next(x for x in src_rows if x.serl == d.serl), n))
        return {"message": f"전표 {new.slip_no}로 복사해 저장했습니다.", "open": {"program_id": self.program_id, "key": {"slip_seq": new.slip_seq}}}
