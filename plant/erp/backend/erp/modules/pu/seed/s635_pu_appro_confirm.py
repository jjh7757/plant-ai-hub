"""구매품의 확정권한 (ERP 03 7.9절 확정취소, 01 3.8절 "다른 모듈이 추가").

- 확정대상업무(대분류 1020)에 `구매품의`를 더하고 확정기능사용여부 행을 `사용`으로 넣는다. 구매품의의 확정은 결재 완료로만
  일어나므로(01 4.5절) 전자결재문서설정의 두 문서(`ApprovalReqPMS`·`ApprovalReq`)를 이 업무에 잇는다.
- 확정취소 권한은 구매팀장(구매요청 확정권한과 같은 사람)에게 준다(8.1절 "구매팀장"). 확정권한 자체는 확정취소에만 쓰인다.
"""

from sqlalchemy import func, select

from plant_common.codes import code

from erp.modules.pu.programs import ENV_WRITER_USER_ID
from erp.modules.sy.models import SyApprDocCfg, SyConfirmAuth, SyConfirmUse, SyMinorCode, SyUser

ORDER = 635
TARGET = "구매품의"
MINOR_CD = "1020006"


def run(s):
    nxt = int(s.scalar(select(func.max(SyMinorCode.sort_order)).where(SyMinorCode.major_cd == "1020")) or 0) + 1
    # 소분류코드는 순번 다음(1020005)이 아니라 006이다: 01의 시험(`test_new_1020_minor_gets_row_on_save`)이 005를 "다른 모듈이 더하는 새 소분류"로 쓴다
    s.add(SyMinorCode(minor_cd=MINOR_CD, major_cd="1020", minor_name=TARGET, sort_order=nxt, use_yn=True))
    s.flush()
    cd = code("1020", TARGET, session=s)
    s.add(SyConfirmUse(confirm_target=cd, owner_doc="03", use_yn=True, remark="구매품의 확정은 결재 완료로만(확정취소 권한만 쓴다)"))
    for doc in s.scalars(select(SyApprDocCfg).where(SyApprDocCfg.doc_kind_cd.in_(["ApprovalReqPMS", "ApprovalReq"]))):
        doc.confirm_target = cd
    boss = s.scalars(select(SyUser).where(SyUser.user_id == ENV_WRITER_USER_ID)).first()
    if boss is None:
        raise RuntimeError(f"03 seed: 구매팀장 사용자 {ENV_WRITER_USER_ID}가 없습니다. 01의 인사 시연 seed(hr/seed/s400…)가 먼저 돌아야 합니다.")
    s.add(SyConfirmAuth(confirm_target=cd, user_seq=boss.user_seq, can_confirm=True, can_cancel=True))
    s.flush()
