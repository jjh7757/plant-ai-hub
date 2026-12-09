"""확정대상업무(3.8절)와 전자결재문서설정(5.43절).

전자결재문서설정 상세(프로그램 행)는 그 화면을 만드는 모듈(02 실행예산, 03 구매품의, 05 전표)이
자기 seed에서 `add_appr_program(s, doc_kind_cd, program_id, seq_ctrl, no_ctrl, head_table)`로 더한다.
지금은 그 프로그램이 없어 상세를 비워 둔다. 2차 행은 사용여부를 끈다.
출력서비스명(본문 만들기 처리 이름)은 설계서에 값이 없어 `{결재문서번호}.body`로 정했다.
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.codes import code

from ..models import SyApprDocCfg, SyApprDocProg, SyConfirmUse, SyProgram

ORDER = 170

CONFIRM = [("프로젝트", "02", True, None), ("프로젝트실행예산", "02", True, None),
           ("프로젝트외주계약", "03", True, None), ("구매요청", "03", False, "저장 즉시 확정(03 3.3절)")]

# (결재문서번호, 결재문서명, 확정명, 그룹웨어 양식, 양식코드, 확정대상업무, 사용, 제목형식)
DOCS = [
    ("ApprovalReqPMS", "(PMS)구매품의", "구매품의확정", "프로젝트 구매품의서(연동)", "ERP_PJT_PUR", None, True,
     "{문서명}_{부서}_{문서번호}"),
    ("PjtBudget", "프로젝트실행예산", "예산확정", "실행예산 품의서(연동)", "ERP_PJT_BGT", "프로젝트실행예산", True,
     "{문서명}_{부서}_{문서번호}"),
    ("Slip", "회계전표", "전표승인", "회계전표(연동)", "ERP_SLIP", None, True, "{문서명}_{부서}_{문서번호}"),
    ("ApprovalReq", "구매품의", "구매품의확정", "구매품의서(연동)", "ERP_PUR", None, False, "구매품의_{품의부서}_{품의번호}"),
    ("PjtOSContract", "프로젝트외주계약", "외주계약확정", "외주계약 품의서(연동)", "ERP_PJT_OSC", "프로젝트외주계약", False,
     "{문서명}_{부서}_{문서번호}"),
]


def add_appr_program(s, doc_kind_cd: str, program_id: str, seq_ctrl: str, no_ctrl: str, head_table: str) -> None:
    cfg = s.scalars(select(SyApprDocCfg).where(SyApprDocCfg.doc_kind_cd == doc_kind_cd)).one()
    prog = s.scalars(select(SyProgram).where(SyProgram.program_id == program_id)).one()
    serl = int(s.scalar(select(func.max(SyApprDocProg.serl)).where(SyApprDocProg.doc_kind_seq == cfg.doc_kind_seq)) or 0) + 1
    s.add(SyApprDocProg(doc_kind_seq=cfg.doc_kind_seq, serl=serl, program_seq=prog.program_seq,
                        seq_ctrl_name=seq_ctrl, no_ctrl_name=no_ctrl, head_table=head_table))
    s.flush()


def run(s):
    for name, owner, use, remark in CONFIRM:
        s.add(SyConfirmUse(confirm_target=code("1020", name, session=s), owner_doc=owner, use_yn=use, remark=remark))
    for i, (cd, name, confirm, form_name, form_cd, target, use, title) in enumerate(DOCS, start=1):
        s.add(SyApprDocCfg(use_yn=use, sort_order=i, doc_kind_cd=cd, doc_kind_name=name, confirm_yn=True,
                           confirm_name=confirm, cancel_check_level=1, progress_yn=False, print_service=f"{cd}.body",
                           gw_form_cd=form_cd, gw_form_name=form_name, title_format=title,
                           confirm_target=code("1020", target, session=s) if target else None))
