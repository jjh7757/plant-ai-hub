"""05 생산계획 ITP 시연 자료 (개요 10.2절): 2026-12-17 `ITP-202612150001`~`0003` 확정(공인검사원 문해성 검토), 3호기 `ITP-202701060001`.

02의 `wo_can_start`는 05 `hold_check`를 부르고 ITP가 확정 전이면 작업 시작을 막는다. 그래서 "규칙을 끄지 않고 막히지 않게 선행 자료를 만든다":
05의 처리(`itp_create`·`itp_submit`·`itp_approve`·`itp_ai_review`·`itp_owner_approve`)를 부르기만 한다(05 파일은 만들지 않는다).
ORDER가 705인 이유: 05의 기준 seed(권한 `QI.ITP.EDIT`·ITP 템플릿)가 ORDER 700이라 그 뒤여야 처리가 돌아간다.
용접 흐름(`wd/seed/s690_demo.py`)은 이 파일 뒤(ORDER 720)에 돈다. 시각은 설계서의 시각으로 얼려 두므로 시각 순서와 무관하다.
외부입회자(공인검사원 문해성·발주처 한도경)와 공인검사기관 거래처 `누리검사기술(주)`는 05·01 seed에 없어 여기서 넣는다(거래처만 직접).
"""

from __future__ import annotations

from mes.demo_util import close_outbox, freeze_at, principal, unfreeze
from plant_common.codes import code

ORDER = 705
DEMO = True


def run(s):
    for plan_no, when in (("202612150001", "2026-12-17 13:00"), ("202612150002", "2026-12-17 13:10"),
                          ("202612150003", "2026-12-17 13:20"), ("202701060001", "2027-01-08 09:00")):
        confirm_itp(s, plan_no, when)
    close_outbox(s)
    unfreeze()


def confirm_itp(s, plan_no: str, when: str):
    """ITP를 템플릿(공정흐름유형별 유효 템플릿)으로 만들어 확정까지: 최유진 작성·검토 요청 -> 강태민 승인 -> 공인검사원 문해성 검토 기록
    -> (A 포인트가 있으면) 발주처 한도경 승인 기록. 서명본 파일은 자리표시 PDF 한 장."""
    from datetime import date

    from plant_common.context import use

    from mes.demo_util import pdf, user_seq
    from mes.modules.qi import cert_services as cert
    from mes.modules.qi import itp_services as its
    from mes.modules.qi.common import Actor
    from mes.modules.sy import attach_services as att

    freeze_at(when)
    d = date.fromisoformat(when[:10])
    ins, qa = principal(s, "210044"), principal(s, "090014")

    def a(p):
        return Actor(who=p, user_seq=p.user_seq)

    def signed():
        return att.attach_put(None, [("ITP 서명본.pdf", pdf())], "사내", "자사", "05", "qi_itp", None, session=s)[0]

    with use(user_seq=ins.user_seq, actor_kind="user", actor_label="seed(견본 최유진)"):
        itp = its.itp_create(plan_no, actor=a(ins), session=s)
        its.itp_submit(itp.itp_seq, actor=a(ins), session=s)
    its.itp_approve(itp.itp_seq, actor=a(qa), session=s)
    if its.status_name(itp, s) == "공인검사원검토":
        w = _witness(s, "문해성", "누리검사기술(주)", "공인검사원")
        its.itp_ai_review(itp.itp_seq, w, d, "hold point 지정", signed(), actor=a(ins), session=s)
    if its.status_name(itp, s) == "발주처승인대기":
        w = _witness(s, "한도경", "청솔에너지(주)", "발주처")
        its.itp_owner_approve(itp.itp_seq, w, d, signed(), actor=a(ins), session=s)
    assert its.status_name(itp, s) == "확정", its.status_name(itp, s)


def _witness(s, name: str, cust_name: str, party: str) -> int:
    from sqlalchemy import select

    from mes.modules.md.models import MdCust
    from mes.modules.md.seed.s200_org import biz_reg_no
    from mes.modules.md.seedkit import as_erp, received
    from mes.modules.qi import cert_services as cert
    from mes.modules.qi.models import QiWitness

    w = s.scalar(select(QiWitness.witness_seq).where(QiWitness.witness_name == name))
    if w:
        return w
    c = s.scalar(select(MdCust.cust_seq).where(MdCust.cust_name == cust_name))
    # 코드·사업자번호·분류·종류는 ERP 시연 거래처(`erp/modules/da/seed/s510_cust.py`)의 값이다. 누리검사기술(주)는 ERP에 거래처분류가 없다
    cd, prefix, klass, kind = {"누리검사기술(주)": ("C00005", "999990065", None, "구매처"),
                               "청솔에너지(주)": ("C00001", "999990021", "발전사", "매출처")}[cust_name]
    if c is None:  # 공인검사기관·발주처는 01 기준정보 seed에 없다 -> ERP 수신본 모양으로 직접 넣는다
        with as_erp(s):
            row = MdCust(**received(cust_cd=cd, cust_name=cust_name, biz_reg_no=biz_reg_no(prefix),
                                    cust_class=code("1102", klass, session=s) if klass else None, cust_kinds=code("1101", kind, session=s),
                                    trade_status=code("1104", "거래중", session=s)))
            s.add(row)
            s.flush()
            c = row.cust_seq
    return cert.witness_save({"witness_name": name, "cust_seq": c, "insp_party": code("6032", party, session=s),
                              "cert_text": "공인검사원" if party == "공인검사원" else "발주처 품질감독"}, session=s).witness_seq
