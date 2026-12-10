"""시연 seed의 03(실적과 지연) 쪽 사건 도우미 (설계서 03 4.6절).

시연 사건은 날짜 순서대로 모든 모듈에 걸쳐 일어나므로 순서는 `rp/seed/s990_demo_timeline.py`가 정한다. 이 파일은 03의 사건을 처리 함수 호출로 옮긴
도우미(`complete_leaf`, `start`, `partial`, `erp_actuals`, `register_overrun`, `catchup_flow`…)를 모아 두고, `run`은 하는 일이 없다.
모두 사람이 한 일은 그 사람의 실행 문맥에서(`demo.as_user`) 03의 처리(`actual.py`·`overrun.py`·`catchup.py`·`erp_actual.py`)를 부른다.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import select

from pms import demo
from pms.modules.pj.models import WbTask

ORDER = 910


def run(s) -> None:
    """하는 일 없음: 사건은 s990 타임라인이 날짜 순서대로 부른다."""
    return None


def _wk():
    from pms.modules.wk import actual, catchup, erp_actual, overrun  # noqa: F401

    return actual, catchup, erp_actual, overrun


def ensure_deliverable(s, t: WbTask, owner_no: str) -> None:
    """작업의 필수 산출물이 아직 없으면 담당자가 등록한다(승인요청 전제 조건, 03 7.2절 3). 지정 종류가 있는 필수 작업만."""
    from pms.modules.gr import deliv
    from pms.modules.gr import services as gr

    info = gr.deliv_required_check(s, task_seqs=[t.task_seq]).get(t.task_seq) or {}
    if not info.get("is_required") or info.get("registered"):
        return
    from pms.modules.gr.models import DvKind

    kind_seq = t.deliv_kind_seq or s.scalar(select(DvKind.kind_seq).where(DvKind.kind_name == "기타"))  # 지정 종류가 없으면 `기타`
    with demo.as_user(s, owner_no) as u:
        doc = deliv.create_doc(s, user_seq=u, pjt_seq=t.pjt_seq, kind_seq=kind_seq, title=f"{t.task_name} 결과 문서", task_seq=t.task_seq)
        deliv.add_file(s, user_seq=u, doc_seq=doc.doc_seq, file_name=f"{t.wbs_no}.pdf", data=f"시연 산출물 {t.wbs_no} {t.task_name}".encode("utf-8"))


def complete_leaf(s, t: WbTask, act_from: date, act_to: date, *, pm_no: str, owner_no: str | None, memo: str | None = None) -> None:
    """말단 작업을 끝났다고 승인한다: 필수 산출물 등록 → PM 입력(`PM 입력` 출처 요청이 바로 승인되는 5.7절 경로)."""
    actual = _wk()[0]
    if owner_no:
        ensure_deliverable(s, t, owner_no)
    if owner_no == pm_no:  # PM이 담당자이면 담당자 경로(작성 → 승인요청 → 본인 승인자라 바로 승인, 7.2절 6)
        with demo.as_user(s, pm_no) as pm:
            actual.save_draft(s, task_seq=t.task_seq, user_seq=pm, act_from=act_from, act_to=act_to, rate=100, memo=memo)
            out = actual.request_approval(s, task_seqs=[t.task_seq], user_seq=pm)
            if out["blocked"] or not out["approved"]:
                raise RuntimeError(f"{t.wbs_no} {t.task_name} 승인 실패: {out}")
        return
    with demo.as_user(s, pm_no) as pm:
        actual.pm_input(s, task_seq=t.task_seq, user_seq=pm, act_from=act_from, act_to=act_to, rate=100, memo=memo)


def partial(s, t: WbTask, act_from: date, rate: int, *, pm_no: str, memo: str | None = None) -> None:
    """진행 중인 말단 작업의 진척을 PM이 입력한다(100% 미만, 실적 완료일 없음)."""
    actual = _wk()[0]
    with demo.as_user(s, pm_no) as pm:
        actual.pm_input(s, task_seq=t.task_seq, user_seq=pm, act_from=act_from, act_to=None, rate=rate, memo=memo)


def start(s, t: WbTask, owner_no: str) -> None:
    """담당자의 `작업시작`(실적 시작일이 오늘로 바로 반영)."""
    actual = _wk()[0]
    with demo.as_user(s, owner_no) as u:
        actual.start_task(s, task_seq=t.task_seq, user_seq=u)


def erp_actuals(s, pjt_no: str, rows: list[dict]) -> object:
    """IF-PMS-06 제작 실적 수신(ERP 본문 모양). 완료율 제안은 승인 요청(`ERP 제작 실적`)이 된다."""
    return demo.receive(s, "IF-PMS-06", {"erp_pjt_no": pjt_no, "sec_grade": 3, "data_origin": 1, "rows": rows})


def approve_request(s, task_seq: int, pm_no: str, text: str | None = None) -> None:
    """PM이 그 작업의 진행중 요청을 승인한다."""
    from sqlalchemy import select as sel

    from pms.modules.wk.models import WkActualReq

    actual = _wk()[0]
    req = s.scalars(sel(WkActualReq).where(WkActualReq.task_seq == task_seq).order_by(WkActualReq.req_seq.desc())).first()
    with demo.as_user(s, pm_no) as pm:
        actual.approve(s, req_seq=req.req_seq, user_seq=pm, text=text)


def register_overrun(s, task_seq: int, owner_no: str, *, days: int, cause: str, cause_text: str, refs: list[dict]):
    overrun = _wk()[3]
    with demo.as_user(s, owner_no) as u:
        return overrun.register(s, task_seq=task_seq, user_seq=u, days=days, cause=cause, cause_text=cause_text, refs=refs)


def confirm_overrun(s, overrun_seq: int, pm_no: str, text: str) -> None:
    overrun = _wk()[3]
    with demo.as_user(s, pm_no) as pm:
        overrun.confirm(s, overrun_seq=overrun_seq, user_seq=pm, text=text)


def tasks(s, pjt_seq: int) -> list[WbTask]:
    return list(s.scalars(select(WbTask).where(WbTask.pjt_seq == pjt_seq).order_by(WbTask.task_seq)))
