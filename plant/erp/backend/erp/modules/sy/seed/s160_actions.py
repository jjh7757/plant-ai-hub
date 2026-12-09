"""Action권한과 특별권한 (ERP 01 3.7절).

화면이 아직 등록되지 않은 다른 모듈의 Action은 `program_seq`를 비워 둔다. 그 모듈이 자기 프로그램을 seed한 뒤
`link_action_program(s, action_cd, program_id)`로 잇는다. "사용자: 재무팀장" 부여는 사원·사용자 시연 seed가 넣는다.
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.codes import code

from ..models import SyAction, SyActionAuth, SyProgram
from .s130_groups import group

ORDER = 160

# (코드, 이름, 구분, 프로그램ID 또는 None, 담당 문서, 그룹 부여)
ACTIONS = [
    ("AC.SLIP.APPROVE", "전표 승인처리·승인취소", "버튼", None, "05", ["회계"]),
    ("AC.BIZCLOSE", "업무마감·마감취소", "버튼", None, "05", ["회계"]),
    ("AC.MONTHCLOSE", "회계월마감(전표입력·전표승인)·마감취소", "버튼", None, "05", ["회계"]),
    ("AC.SUPERCLOSE", "회계SuperUser 월마감·마감취소", "버튼", None, "05", []),
    ("AC.SUPERUSER", "회계SuperUser (마감 뒤 전표 수정)", "특별", None, "05", []),
    ("CO.CLOSE.RUN", "원가 결산처리", "버튼", None, "06", ["회계"]),
    ("CO.CLOSE.CANCEL", "원가 결산처리취소", "버튼", None, "06", ["회계"]),
    ("CO.MONTHCLOSE", "제조원가마감·마감취소", "버튼", None, "06", []),
    ("PU.SETTLE.CANCEL", "구매입고정산 정산취소", "버튼", None, "03", ["회계"]),
    ("IF.OUTBOX.RESEND", "연동 재전송·보류·취소", "버튼", "FrmWIFOutbox", "01", ["관리자"]),
    ("SY.APPR.RECONFIRM", "결재 확정재실행", "버튼", "FrmWIFApprLinkList", "01", ["관리자"]),
]


def add_action(s, action_cd: str, name: str, kind: str, program_id: str | None, owner_doc: str,
               groups: list[str]) -> SyAction:
    prog = None
    if program_id:
        prog = s.scalars(select(SyProgram).where(SyProgram.program_id == program_id)).first()
    a = SyAction(action_cd=action_cd, action_name=name, action_kind=code("1026", kind, session=s),
                 program_seq=prog.program_seq if prog else None, owner_doc=owner_doc, use_yn=True)
    s.add(a)
    s.flush()
    for gname in groups:
        serl = int(s.scalar(select(func.max(SyActionAuth.auth_serl)).where(SyActionAuth.action_seq == a.action_seq)) or 0) + 1
        s.add(SyActionAuth(action_seq=a.action_seq, auth_serl=serl, group_seq=group(s, gname).group_seq))
    s.flush()
    return a


def link_action_program(s, action_cd: str, program_id: str) -> None:
    a = s.scalars(select(SyAction).where(SyAction.action_cd == action_cd)).one()
    p = s.scalars(select(SyProgram).where(SyProgram.program_id == program_id)).one()
    a.program_seq = p.program_seq


def run(s):
    for row in ACTIONS:
        add_action(s, *row)
