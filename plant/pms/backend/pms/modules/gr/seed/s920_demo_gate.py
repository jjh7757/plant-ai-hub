"""시연 seed의 04(게이트와 품질) 쪽 사건 도우미 (설계서 04 4.6절).

사건 순서는 `rp/seed/s990_demo_timeline.py`가 정한다. 이 파일은 게이트 심사(점검 결과 입력 → 보고서 → 심사 요청 → 판정), 조건 이행, 이슈·리스크·산출물 등록을
04의 처리 함수 호출로 옮긴 도우미를 모아 두고, `run`은 하는 일이 없다.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from pms import demo

ORDER = 920


def run(s) -> None:
    """하는 일 없음: 사건은 s990 타임라인이 날짜 순서대로 부른다."""
    return None


def gate(s, pjt_seq: int, gate_code: str):
    from pms.modules.gr.models import GrGate

    return s.scalars(select(GrGate).where(GrGate.pjt_seq == pjt_seq, GrGate.gate_code == gate_code)).one()


def all_pass(s, g, pm_no: str) -> None:
    """점검 항목(작업 행 포함)을 모두 Pass로 입력한다(PM, 04-14 점검 결과 저장과 같은 처리)."""
    from pms.modules.gr import gate_check as C
    from pms.modules.gr.models import GrCheck

    with demo.as_user(s, pm_no) as pm:
        C.refresh(s, g, pm)
        rows = list(s.scalars(select(GrCheck).where(GrCheck.gate_seq == g.gate_seq, GrCheck.review_no == 0)))
        C.save_results(s, gate_seq=g.gate_seq, user_seq=pm, rows=[{"check_seq": r.check_seq, "result_cd": "Pass"} for r in rows])


def upload_report(s, g, user_no: str, file_name: str, text: str) -> None:
    from pms.modules.gr import gate_review as R

    with demo.as_user(s, user_no) as u:
        R.upload_report(s, gate_seq=g.gate_seq, user_seq=u, file_name=file_name, data=text.encode("utf-8"))


def request(s, g, pm_no: str, opinion: str) -> None:
    from pms.modules.gr import gate_review as R

    with demo.as_user(s, pm_no) as pm:
        R.request_review(s, gate_seq=g.gate_seq, user_seq=pm, opinion=opinion)


def decide(s, g, pmo_no: str, decision: str, opinion: str, conditions: list[dict] | None = None) -> None:
    from pms.modules.gr import gate_review as R

    with demo.as_user(s, pmo_no) as u:
        R.decide(s, gate_seq=g.gate_seq, user_seq=u, decision=decision, opinion=opinion, conditions=conditions)


def cond_report(s, cond_seq: int, user_no: str, text: str) -> None:
    from pms.modules.gr import gate_review as R

    with demo.as_user(s, user_no) as u:
        R.cond_report(s, cond_seq=cond_seq, user_seq=u, done_text=text)


def cond_confirm(s, cond_seq: int, user_no: str) -> None:
    from pms.modules.gr import gate_review as R

    with demo.as_user(s, user_no) as u:
        R.cond_confirm(s, cond_seq=cond_seq, user_seq=u)


def register_issue(s, pjt_seq: int, user_no: str, **values) -> dict:
    """[이슈 등록](04-09): 사람이 만든다."""
    from pms.modules.gr import issue

    with demo.as_user(s, user_no) as u:
        return issue.register(s, user_seq=u, pjt_seq=pjt_seq, values=values)


def create_risk(s, pjt_seq: int, user_no: str, **values) -> dict:
    from pms.modules.gr import risk

    with demo.as_user(s, user_no) as u:
        return risk.create(s, user_seq=u, pjt_seq=pjt_seq, values=values)


def reassess_risk(s, risk_seq: int, user_no: str, **values) -> dict:
    from pms.modules.gr import risk

    with demo.as_user(s, user_no) as u:
        return risk.edit(s, risk_seq=risk_seq, user_seq=u, values=values)


def resolve_risk(s, risk_seq: int, user_no: str, text: str) -> dict:
    from pms.modules.gr import risk

    with demo.as_user(s, user_no) as u:
        return risk.resolve(s, risk_seq=risk_seq, user_seq=u, resolve_text=text)


def register_deliverable(s, pjt_seq: int, user_no: str, *, kind: str, title: str, task_seq: int | None, file_name: str, text: str,
                         grade: str | None = None, origin: str | None = None, version_texts: list[str] | None = None) -> int:
    """산출물 글과 파일(첫 버전 + 새 버전들)을 올린다. 반환: 글 번호."""
    from pms.modules.gr import deliv
    from pms.modules.gr.models import DvKind

    kind_seq = s.scalar(select(DvKind.kind_seq).where(DvKind.kind_name == kind))
    with demo.as_user(s, user_no) as u:
        doc = deliv.create_doc(s, user_seq=u, pjt_seq=pjt_seq, kind_seq=kind_seq, title=title, task_seq=task_seq, sec_grade=grade, data_origin=origin)
        res = deliv.add_file(s, user_seq=u, doc_seq=doc.doc_seq, file_name=file_name, data=text.encode("utf-8"))
        for i, vt in enumerate(version_texts or [], start=2):
            deliv.add_file(s, user_seq=u, doc_seq=doc.doc_seq, file_name=file_name, data=vt.encode("utf-8"), file_seq=res["file_seq"], ver_memo=f"v{i}")
        return doc.doc_seq


def evaluate_deliverable(s, doc_seq: int, user_no: str, eval_name: str, opinion: str | None = None) -> None:
    from pms.modules.gr import deliv

    with demo.as_user(s, user_no) as u:
        deliv.evaluate(s, doc_seq=doc_seq, eval_cd=eval_name, evaluator_user_seq=u, opinion=opinion)


def day(y: int, m: int, dd: int) -> date:
    return demo.d(y, m, dd)
