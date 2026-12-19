"""IF-PMS-08 품질 갈래 수신 (설계서 05 7.1·7.3절, 연동 계약 4.2절): 검사 결과 `mf_insp`, 공정 부적합 `mf_ncr`, 상태 이력 `mf_ncr_log`.

본문(PMS가 정한 모양, `plant/pms/연동-요청.md`): `{kind: "quality", batch_id?, pjt_no, sec_grade?, data_origin?, rows: [행…]}`. 행은 `row_type`이 둘이다.
- `insp`: `insp_no`(필수), `task_key`(받은 작업 키), `unit_no`, `proc_name`, `judge`(합격·불합격·보류), `insp_date`, `insp_party`, `report_no`, `repair_rev`, `ncr_no`.
- `ncr`: `ncr_no`(필수), `found_insp_no`, `task_key`, `unit_no`, `proc_name`, `disp_kind`(처리유형 이름), `status`(상태 이름), `issue_date`, `content`, `target_desc`,
  `defect_type`, `defect_cause`, `repair_rev`, `qty`, `rework_wo_no`, `closed_date`, `notice_no`(통지 순번), `sec_grade`·`data_origin`(정수 1~4·1~3).
검사 줄을 먼저, 부적합 줄을 나중에 처리한다. 수신 한 건이 한 트랜잭션이고 행 하나가 틀려도 나머지는 처리한다(행마다 세이브포인트).

**순서(연동 계약 6절 "순서")**: ERP는 본문 머리에 배치 번호 `batch_id`(`QC{YYYYMMDD}-{대기열 건 순번}`, 자재 본문의 `PU{YYYYMMDD}-{실행 순번}`과 같은 꼴)를 싣는다.
이미 반영한 줄들(`mf_insp`·`mf_ncr`의 `last_batch_id`)의 가장 큰 배치 번호보다 **작은** 번호의 본문은 옛 것이 뒤늦게 온 것이라 통째로 건너뛴다(`skipped`와 경고).
같은 번호는 덮어쓴다(같은 건 다시 받기). 번호가 없거나 이 모양이 아니면 순서를 알 수 없으니 거르지 않고, 예전 방식으로 본다. 예전 방식은 부적합 줄마다 통지 순번(`notice_no`, 부적합마다 따로 센다)을 쓴다.
① 부적합 줄이 있는데 **모두** 이미 처리한 순번보다 작으면 그 본문은 옛 것이 뒤늦게 온 것이라 통째로(검사 줄도) 건너뛴다(`skipped`와 경고).
② 부적합 줄이 하나도 없는 본문은 순번으로 새것인지 옛것인지 가릴 수 없다. 이미 통지 순번을 받은 부적합이 있는데 줄이 있는 그런 본문이면 그 본문이 부적합이
생기기 전의 옛 본문일 수 있으므로, 검사·부적합을 `ERP에서 없어짐`으로 바꾸지 않는다(경고). 빈 `rows`는 ERP가 마지막 줄을 취소한 것이라 그대로 전부 가린다.
(② 는 배치 번호로 새것임을 안 본문에는 적용하지 않는다: 이미 반영한 배치보다 새것이면 줄이 없는 것은 ERP가 취소한 것이다.)
옛 본문이 본문에 없는 부적합을 "ERP에서 없어짐"으로 가려 이슈를 닫았다가 다음 본문이 다시 여는 일을 막는다.

본문의 `rows`는 그 프로젝트의 **지금 살아 있는 검사·부적합 줄 전부**다(ERP `qc/interfaces/pms_quality.py` `build_payload`. 바뀐 줄만 오지 않는다).
그래서 본문에 없는 그 프로젝트의 검사·부적합 줄은 ERP에서 취소된 것이다: `is_gone`을 켠다(7.3절 6, 자재 7.4절 4와 같은 방식. 지우지 않는다).
빈 `rows`면 전부 켠다. 줄 하나라도 처리하지 못했으면(오류) 그 수신에서는 켜지 않는다 — 어느 줄이 빠진 것인지 믿을 수 없다.
"""

from __future__ import annotations

import re
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code_name

from ..sy.models import SyCode
from ..sy.services import config
from .common import TaskIndex, cd, status_name, task_label
from .models import MfInsp, MfNcr, MfNcrLog, MfUnit
from .services import _by_num, _d, _dec, _level

ISSUE_CLOSE_REASON = "NCR 종결로 자동 종료"
ISSUE_REOPEN_REASON = "MES에서 NCR 다시 열림"
ISSUE_GONE_REASON = "ERP에서 NCR이 없어져 자동 종료"
NO_DISP_TITLE = "처리 검토"


class _Codes:
    """받은 글자 → 코드(이름이 같은 소분류, 7.1절 "코드 맞추기"). 못 찾으면 None이고 경고를 모은다."""

    def __init__(self, s: Session) -> None:
        self.s = s
        self.maps: dict[str, dict[str, SyCode]] = {}
        self.warnings: list[str] = []

    def find(self, major: str, text, what: str, key: str) -> str | None:
        if text is None or str(text).strip() == "":
            return None
        if major not in self.maps:
            self.maps[major] = {c.code_name: c for c in self.s.scalars(select(SyCode).where(SyCode.major_cd == major))}
        c = self.maps[major].get(str(text).strip())
        if c is None:
            self.warnings.append(f"{key}: {what} '{text}'에 맞는 코드가 없어 원문만 보입니다")
            return None
        return c.code_cd

    def num(self, major: str, cd_: str | None) -> int:
        row = self.s.get(SyCode, cd_) if cd_ else None
        return int(row.num_val or 0) if row else 0


_BATCH_ORDER = re.compile(r"(\d{8})-(\d+)$")


def batch_order(batch_id: str | None) -> tuple[int, int] | None:
    """배치 번호 `QC20261208-312` → (20261208, 312). 이 모양이 아니면 None(순서를 알 수 없다)."""
    m = _BATCH_ORDER.search(batch_id or "")
    return (int(m.group(1)), int(m.group(2))) if m else None


def last_batch_order(s: Session, project) -> tuple[int, int] | None:
    """그 프로젝트가 이미 반영한 가장 큰 품질 배치 번호(순서를 알 수 있는 것만)."""
    seen = []
    for model in (MfInsp, MfNcr):
        seen += [batch_order(b) for b in s.scalars(select(model.last_batch_id).where(model.pjt_seq == project.pjt_seq, model.last_batch_id.is_not(None)).distinct())]
    seen = [x for x in seen if x is not None]
    return max(seen) if seen else None


def receive(s: Session, *, project, body: dict, if_request_id: str | None) -> dict:
    """품질 갈래. `project`는 02 `pj_project` 행(부른 쪽이 찾았다)."""
    rows = [r for r in (body.get("rows") or []) if isinstance(r, dict)]
    rows.sort(key=lambda r: 0 if r.get("row_type") == "insp" else 1)
    batch_id = str(body.get("batch_id") or "").strip()[:30] or None
    order, last = batch_order(batch_id), last_batch_order(s, project)
    if order is not None and last is not None and order < last:
        return {"result": "ok", "processed": 0, "skipped": len(rows), "errors": [], "gone_cnt": 0,
                "warnings": [f"QC:{project.erp_pjt_no}: 배치 {batch_id}는 이미 반영한 배치보다 옛 것이라 건너뛰었습니다"]}
    idx = TaskIndex(s, [project.pjt_seq])
    codes = _Codes(s)
    ctx = {"s": s, "p": project, "idx": idx, "codes": codes, "rid": if_request_id, "now": clock.now(), "body": body,
           "batch": batch_id if order is not None else None}
    processed = skipped = 0
    errors: list[dict] = []
    ncr_rows = [r for r in rows if r.get("row_type") == "ncr"]
    if ncr_rows and all(_old_notice(s, project, r) for r in ncr_rows):
        return {"result": "ok", "processed": 0, "skipped": len(rows), "errors": [], "gone_cnt": 0,
                "warnings": [f"QC:{project.erp_pjt_no}: 이미 처리한 통지 순번보다 옛 본문이라 건너뛰었습니다"]}
    newer_known = order is not None and last is not None  # 이미 반영한 배치보다 새것임을 안다
    keep_gone = bool(rows) and not ncr_rows and not newer_known and _has_noticed_ncr(s, project)
    for r in rows:
        kind = r.get("row_type")
        key = f"INSP:{r.get('insp_no')}" if kind == "insp" else f"NCR:{r.get('ncr_no')}"
        try:
            with s.begin_nested():
                if kind == "insp":
                    _insp(ctx, r)
                    processed += 1
                elif kind == "ncr":
                    if _ncr(ctx, r):
                        processed += 1
                    else:
                        skipped += 1
                else:
                    raise ValueError("row_type은 insp 또는 ncr이어야 합니다")
        except Exception as e:  # noqa: BLE001  행 하나의 실패가 나머지를 막지 않는다(9.3절)
            errors.append({"key": key, "message": str(e)})
    gone = 0
    if isinstance(body.get("rows"), list):
        if keep_gone:
            codes.warnings.append("부적합 줄이 없는 본문이라 통지 순번으로 새것인지 가릴 수 없어 없는 줄을 'ERP에서 없어짐'으로 바꾸지 않았습니다")
        elif errors:
            codes.warnings.append("처리하지 못한 줄이 있어 본문에 없는 줄을 'ERP에서 없어짐'으로 바꾸지 않았습니다")
        else:
            gone = _hide_gone(ctx, rows)
    return {"result": "partial" if errors else "ok", "processed": processed, "skipped": skipped, "errors": errors, "warnings": codes.warnings,
            "gone_cnt": gone}


def _notice_of(row: dict) -> int | None:
    n = row.get("notice_no", row.get("if_seq_no"))
    try:
        return int(n) if n not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _old_notice(s: Session, project, row: dict) -> bool:
    """이 부적합 줄의 통지 순번이 이미 처리한 같은 부적합의 순번보다 작은가."""
    no, notice = str(row.get("ncr_no") or "").strip(), _notice_of(row)
    if not no or notice is None:
        return False
    stored = s.scalar(select(MfNcr.if_seq_no).where(MfNcr.pjt_seq == project.pjt_seq, MfNcr.ncr_no == no))
    return stored is not None and notice < stored


def _has_noticed_ncr(s: Session, project) -> bool:
    """통지 순번을 받은(없어짐이 아닌) 부적합이 이 프로젝트에 있는가."""
    return s.scalar(select(MfNcr.ncr_seq).where(MfNcr.pjt_seq == project.pjt_seq, MfNcr.is_gone.is_(False), MfNcr.if_seq_no.is_not(None)).limit(1)) is not None


def _hide_gone(ctx: dict, rows: list[dict]) -> int:
    """7.3절 6: 본문에 없는 그 프로젝트의 검사·부적합 줄을 `ERP에서 없어짐`으로 바꾼다(빈 본문이면 전부). 바꾼 줄 수를 돌려준다.

    부적합은 미결을 끄고(종결일 = 오늘) 이력 한 줄을 남기며 원천 이슈를 닫는다. 다시 오면 `_insp`·`_ncr`이 표시를 끄고 보통대로 처리한다
    (미결로 다시 오면 이슈가 다시 열린다).
    """
    s, p = ctx["s"], ctx["p"]
    insp_nos = {str(r.get("insp_no") or "").strip() for r in rows if r.get("row_type") == "insp"}
    ncr_nos = {str(r.get("ncr_no") or "").strip() for r in rows if r.get("row_type") == "ncr"}
    n_gone = 0
    for m in s.scalars(select(MfInsp).where(MfInsp.pjt_seq == p.pjt_seq, MfInsp.is_gone.is_(False))):
        if m.insp_no not in insp_nos:
            m.is_gone, m.if_request_id, m.recv_at = True, ctx["rid"], ctx["now"]
            n_gone += 1
    for n in list(s.scalars(select(MfNcr).where(MfNcr.pjt_seq == p.pjt_seq, MfNcr.is_gone.is_(False)))):
        if n.ncr_no in ncr_nos:
            continue
        was_open = bool(n.is_open)
        n.is_gone, n.if_request_id, n.recv_at = True, ctx["rid"], ctx["now"]
        action = None
        if was_open:
            n.is_open = False
            n.closed_date = n.closed_date or clock.today()
            if config("MF_NCR_ISSUE_AUTO", True, session=s):
                from pms.modules.gr import services as gr

                gr.issue_close(s, src_cd="NCR", src_key=str(n.ncr_seq), reason=ISSUE_GONE_REASON)
                action = "CLOSE"
        s.add(MfNcrLog(ncr_seq=n.ncr_seq, status_cd=n.status_cd, disp_kind_cd=n.disp_kind_cd, issue_action=action, if_request_id=ctx["rid"],
                       recv_at=ctx["now"]))
        n_gone += 1
    s.flush()
    return n_gone


# ---------------------------------------------------------------- 검사 줄 (7.3절 1, 4)


def _unit_for(ctx: dict, task, row: dict) -> int | None:
    """호기는 작업의 호기, 작업이 없으면 받은 호기(`unit_no`)."""
    if task is not None and task.unit_seq is not None:
        return task.unit_seq
    no = (row.get("unit_no") or "").strip()
    if not no:
        return None
    u = ctx["s"].scalars(select(MfUnit).where(MfUnit.pjt_seq == ctx["p"].pjt_seq, MfUnit.erp_unit_no == no)).first()
    return u.unit_seq if u else None


def _insp(ctx: dict, row: dict) -> None:
    s, p = ctx["s"], ctx["p"]
    no = str(row.get("insp_no") or "").strip()
    if not no:
        raise ValueError("검사번호가 없습니다")
    recv_key = row.get("task_key") or None
    task = ctx["idx"].get(recv_key)
    m = s.scalars(select(MfInsp).where(MfInsp.pjt_seq == p.pjt_seq, MfInsp.insp_no == no)).first()
    if m is None:
        m = MfInsp(pjt_seq=p.pjt_seq, insp_no=no)
        s.add(m)
    m.recv_task_key = recv_key
    m.task_key = task.task_key if task else None
    m.unit_seq = _unit_for(ctx, task, row)
    m.proc_name = row.get("proc_name")
    m.judge_raw = row.get("judge")
    m.judge_cd = ctx["codes"].find("5002", row.get("judge"), "검사 판정", f"INSP:{no}")
    m.insp_date = _d(row.get("insp_date"))
    m.insp_party = row.get("insp_party")
    m.report_no = row.get("report_no")
    m.repair_rev = row.get("repair_rev")
    m.ncr_no = row.get("ncr_no") or None
    m.is_gone = False  # 다시 오면 끈다(7.3절 6)
    m.last_batch_id = ctx["batch"] or m.last_batch_id
    m.if_request_id = ctx["rid"]
    m.recv_at = ctx["now"]
    s.flush()


# ---------------------------------------------------------------- 부적합 줄 (7.3절 2~3, 5)


def _keep(row: dict, key: str, old):
    """받은 값이 비어 있으면(없음·null·빈 글) 지금 값을 둔다. ERP가 아직 정하지 않은 값(처리유형 등)이 이미 받은 값을 지우지 않게."""
    v = row.get(key)
    return old if v is None or v == "" else v


def _ncr(ctx: dict, row: dict) -> bool:
    """부적합 한 줄. 낡은 통지 순번이라 무시했으면 False."""
    s, p, idx, codes = ctx["s"], ctx["p"], ctx["idx"], ctx["codes"]
    no = str(row.get("ncr_no") or "").strip()
    if not no:
        raise ValueError("부적합번호가 없습니다")
    key = f"NCR:{no}"
    notice = row.get("notice_no", row.get("if_seq_no"))
    notice = int(notice) if notice not in (None, "") else None
    n = s.scalars(select(MfNcr).where(MfNcr.pjt_seq == p.pjt_seq, MfNcr.ncr_no == no)).first()
    if n is not None and notice is not None and n.if_seq_no is not None and notice < n.if_seq_no:
        return False  # 이미 처리한 순번보다 작다: 무시(7.1절 "같은 건 다시 받기")
    created = n is None
    was_open = bool(n.is_open) if n else False
    if n is not None and n.is_gone:
        n.is_gone = False  # 없어졌던 부적합이 다시 왔다(7.3절 6). 미결이면 아래에서 이슈가 다시 열린다
    old_status, old_disp = (n.status_raw, n.disp_kind_cd) if n else (None, None)
    old_task = n.task_key if n else None
    if created:
        n = MfNcr(pjt_seq=p.pjt_seq, ncr_no=no, link_src="N", is_open=True, gr_blocker=False,
                  sec_grade=p.sec_grade_cd, data_origin=p.data_origin_cd)
        s.add(n)
    # 값
    recv_key = row.get("task_key") or None
    n.recv_task_key = recv_key
    n.found_insp_no = row.get("found_insp_no") or n.found_insp_no
    n.proc_name = row.get("proc_name") or n.proc_name
    status_text = row.get("status")
    n.status_raw = status_text if status_text not in (None, "") else n.status_raw
    n.status_cd = codes.find("5004", n.status_raw, "부적합 상태", key)
    n.is_open = codes.num("5004", n.status_cd) != 0 if n.status_cd else True  # 모르는 상태값이면 미결(6.7절)
    n.disp_kind_cd = codes.find("5003", row.get("disp_kind"), "처리유형", key) if row.get("disp_kind") else n.disp_kind_cd
    n.issue_date = _d(row.get("issue_date")) or n.issue_date or clock.today()
    n.content = _keep(row, "content", n.content)
    n.target_desc = _keep(row, "target_desc", n.target_desc)
    n.defect_type = _keep(row, "defect_type", n.defect_type)
    n.defect_cause = _keep(row, "defect_cause", n.defect_cause)
    n.repair_rev = _keep(row, "repair_rev", n.repair_rev)
    if row.get("qty") not in (None, ""):
        n.qty = _dec(row.get("qty"))
    n.rework_wo_no = _keep(row, "rework_wo_no", n.rework_wo_no)
    closed = _d(row.get("closed_date"))
    n.closed_date = None if n.is_open else (closed or n.closed_date or clock.today())  # 오지 않으면 종결을 처음 받은 날
    if notice is not None:
        n.if_seq_no = notice
    grade_in = row.get("sec_grade", ctx["body"].get("sec_grade"))
    if grade_in not in (None, ""):
        g = _by_num(s, "1008", grade_in, "사내")
        if created or _level(s, g) >= _level(s, n.sec_grade):  # 받은 등급이 낮으면 지금 등급을 둔다(연동 계약 3절)
            n.sec_grade = g
    origin_in = row.get("data_origin", ctx["body"].get("data_origin"))
    if origin_in not in (None, ""):
        n.data_origin = _by_num(s, "1009", origin_in, "자사")
    n.last_batch_id = ctx["batch"] or n.last_batch_id
    n.if_request_id, n.recv_at = ctx["rid"], ctx["now"]
    # 작업 연결: 수동이면 유지, 아니면 받은 키로 찾아 자동·미연결(7.3절 2)
    if n.link_src != "M":
        task = idx.get(recv_key)
        n.task_key = task.task_key if task else None
        n.link_src = "A" if task else "N"
    task = idx.get(n.task_key)
    if n.link_src != "M" or n.unit_seq is None:
        n.unit_seq = _unit_for(ctx, task, row)
    mod = idx.module_of(task) if task is not None else None
    n.module_seq = mod.module_seq if mod else None
    s.flush()
    # 상태 이력(7.3절 3)
    changed = created or n.status_raw != old_status or n.disp_kind_cd != old_disp
    log = None
    if changed:
        log = MfNcrLog(ncr_seq=n.ncr_seq, status_cd=n.status_cd, disp_kind_cd=n.disp_kind_cd, if_request_id=ctx["rid"], recv_at=ctx["now"])
        s.add(log)
    # 이슈·알림(같은 트랜잭션)
    action = _issue_and_notify(ctx, n, task, created=created, was_open=was_open, disp_changed=n.disp_kind_cd != old_disp,
                               task_changed=n.task_key != old_task)
    if log is not None:
        log.issue_action = action
    s.flush()
    return True


def issue_title(s: Session, n: MfNcr, task) -> str:
    disp = code_name(n.disp_kind_cd, session=s) if n.disp_kind_cd else NO_DISP_TITLE
    t = f"NCR {n.ncr_no} {n.proc_name or ''} {disp}".replace("  ", " ")
    return t + (f" — {task.task_name}" if task is not None and task.task_name else "")


def _issue_and_notify(ctx: dict, n: MfNcr, task, *, created: bool, was_open: bool, disp_changed: bool, task_changed: bool) -> str | None:
    from pms.modules.gr import services as gr
    from pms.modules.gr.models import IsIssue

    s, p = ctx["s"], ctx["p"]
    if not config("MF_NCR_ISSUE_AUTO", True, session=s):
        if n.is_open and (created or not was_open):
            _notify_new(ctx, n, task)
        return None
    action: str | None = None
    if n.is_open and (created or n.issue_seq is None):
        res = gr.issue_create(
            s, pjt_seq=p.pjt_seq, title=issue_title(s, n, task), type_cd=cd(s, "4012", "품질 문제"), severity_cd=cd(s, "4013", "긴급"),
            content=f"{n.content or ''}\n05-05: /projects/{p.pjt_seq}/ncr?ncr={n.ncr_seq}".strip(), task_key=task.task_key if task else None,
            unit_seq=n.unit_seq, raised_by=None, action_user_seq=None, want_date=(n.issue_date or clock.today()) + timedelta(days=14),
            src_cd="NCR", src_key=str(n.ncr_seq), is_gr_blocker=bool(config("is.ncr_gr_blocker", True, session=s)),
            sec_grade=n.sec_grade, data_origin=n.data_origin)
        n.issue_seq = res["issue_seq"]
        n.gr_blocker = bool(s.get(IsIssue, n.issue_seq).is_gr_blocker)
        action = "CREATE"
        _notify_new(ctx, n, task)  # 이슈를 처음 만드는 때 = 미결 NCR을 처음 받은 때(종결로 처음 받았다가 나중에 미결이 된 경우 포함)
    elif n.is_open and not was_open:
        r = gr.issue_reopen(s, src_cd="NCR", src_key=str(n.ncr_seq), reason=ISSUE_REOPEN_REASON)
        if r.get("issue_seq"):
            n.issue_seq = r["issue_seq"]
            n.gr_blocker = bool(s.get(IsIssue, n.issue_seq).is_gr_blocker)
        action = "REOPEN"
    elif not n.is_open and was_open:
        gr.issue_close(s, src_cd="NCR", src_key=str(n.ncr_seq), reason=ISSUE_CLOSE_REASON)
        action = "CLOSE"
    elif n.is_open and (disp_changed or task_changed):
        ch = {"title": issue_title(s, n, task)}
        if task_changed:
            ch["task_seq"] = task.task_seq if task else None
        gr.issue_update(s, src_cd="NCR", src_key=str(n.ncr_seq), changes=ch)
        action = "UPDATE"
    return action


def _notify_new(ctx: dict, n: MfNcr, task) -> None:
    """MF-01(NCR 발행: PM에게, `merge_key` = `NCR:{부적합번호}`)과 미연결이면 MF-06(7.8절). 둘 다 미결 NCR을 처음 받았을 때만."""
    from ..sy.services import nt_put

    s, p = ctx["s"], ctx["p"]
    if not p.pm_user_seq:
        return
    target = {"pjt_seq": p.pjt_seq, "ref_table": "mf_ncr", "ref_seq": n.ncr_seq, "task_key": n.task_key}
    params = {"pjt_no": p.erp_pjt_no, "pjt_name": p.pjt_name, "ncr_no": n.ncr_no, "proc_name": n.proc_name or "",
              "task_name": task_label(task) if task is not None else "작업 미연결", "pjt_seq": p.pjt_seq, "ncr_seq": n.ncr_seq}
    nt_put("MF-01", [p.pm_user_seq], target, params, f"{n.ncr_seq}:issued", merge_key=f"NCR:{n.ncr_no}", session=s)
    if task is None:
        nt_put("MF-06", [p.pm_user_seq], target, params, f"{n.ncr_seq}:unlinked", session=s)
