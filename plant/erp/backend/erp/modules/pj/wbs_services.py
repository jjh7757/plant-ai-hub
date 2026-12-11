"""WBS와 진척보고 처리 (ERP 02 5.3절 S25·S26, 6.4절, 7.5절, 9절 IF-PMS-04·05, 연동 계약 4.2절).

PMS가 원천이고 ERP는 받아서 보여 준다. 화면(`FrmWPJWbs`·`FrmWPJProgress`)과 수신 처리(`interfaces/pms_wbs.py`·`pms_progress.py`)가 같이 쓴다.

| 처리 | 함수 |
|---|---|
| IF-PMS-04 받은 묶음으로 WBS 덮어쓰기(통지와 [WBS가져오기]가 같다) | `receive_wbs` |
| [WBS가져오기]: PMS에 최근 기준선을 묻고 받는다 | `pull_wbs` |
| IF-PMS-05 진척 통지 반영 | `receive_progress` |
| 7.5절 표시 계산(상위 작업 가중평균, 달성률) | `compute_display`, `project_rates` |

## IF-PMS-04·05 본문의 JSON 키 (연동 계약이 항목만 정하고 키는 정하지 않아 정했다 — PMS 설계서의 이름을 따랐다)

IF-PMS-04 (통지 `POST /if/v1/erp/pms-wbs`, 요청 응답 `GET /if/v1/pms/projects/{프로젝트번호}/wbs`가 같은 모양):
`{erp_pjt_no, baseline_no, tasks: [{task_key, parent_key, wbs_no, task_name, task_type, task_flag, plan_from, plan_to, plan_days, weight, plan_mh, erp_unit_no, dept_cd}]}`

IF-PMS-05 (`POST /if/v1/erp/pms-progress`, PMS 03 7.13절 견본 그대로):
`{erp_pjt_no, period_no, report_date, reporter_emp_no, close_yn, pjt_rate, current_stage, rows: [{task_key, plan_rate, rate, done_yn, act_from, act_to}]}`
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from urllib.parse import quote

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.audit import change_history, log_change
from plant_common.codes import code
from plant_common.errors import Conflict, Invalid, NotFound
from plant_common.integration import accounts
from plant_common.integration.client import IfClient, failure_note
from plant_common.integration.iflog import result_value, write_if_log
from plant_common.system import cfg

from ...db import Base
from ..da.models import DaDept
from ..hr.models import HrEmp
from .models import PjProgressReport, PjProgressReportRow, PjReportPeriod, PjUnit, PjWbs

PMS_WBS, PMS_PROGRESS = "IF-PMS-04", "IF-PMS-05"
WBS_LOG_KIND = "WBS가져오기"
ZERO = Decimal(0)
HUNDRED = Decimal(100)


def q2(v) -> Decimal | None:
    """백분율은 소수 둘째 자리에서 반올림한다(7.5절)."""
    return None if v is None else Decimal(v).quantize(Decimal("0.01"), ROUND_HALF_UP)


def _date(v) -> date | None:
    if v in (None, ""):
        return None
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        raise Invalid(f"날짜 형식이 맞지 않습니다: {v}") from None


def _dec(v, name: str) -> Decimal | None:
    if v in (None, ""):
        return None
    try:
        return Decimal(str(v))
    except Exception:  # noqa: BLE001
        raise Invalid(f"{name} 값이 숫자가 아닙니다: {v}") from None


def _rate(v, name: str) -> Decimal | None:
    """진척률·계획진척률: 0~100."""
    d = _dec(v, name)
    if d is not None and not (Decimal(0) <= d <= HUNDRED):
        raise Invalid(f"{name}은(는) 0~100이어야 합니다: {v}")
    return d


def _int(v, name: str) -> int | None:
    d = _dec(v, name)
    return None if d is None else int(d)


def order_key(order: str | None) -> tuple:
    """`1.2.10`을 숫자 순서로 센다(문자열 순서면 `1.10`이 `1.2`보다 앞선다)."""
    parts = []
    for p in (order or "").split("."):
        parts.append((0, int(p), "") if p.isdigit() else (1, 0, p))
    return tuple(parts)


def project_by_no(s: Session, pjt_no: str | None):
    from .models import PjProject

    if not pjt_no:
        raise Invalid("프로젝트번호(erp_pjt_no)가 없습니다.")
    p = s.scalars(select(PjProject).where(PjProject.pjt_no == pjt_no, PjProject.is_current == True)).first()  # noqa: E712
    if p is None:
        raise NotFound(f"프로젝트 {pjt_no}가 ERP에 없습니다.")
    return p


def wbs_list(s: Session, pjt_seq: int, *, with_deleted: bool = True) -> list[PjWbs]:
    rows = list(s.scalars(select(PjWbs).where(PjWbs.pjt_seq == pjt_seq)))
    if not with_deleted:
        rows = [w for w in rows if not w.is_deleted]
    return sorted(rows, key=lambda w: (order_key(w.wbs_order), w.wbs_seq))


def depth_of(w: PjWbs) -> int:
    return len((w.wbs_order or "").split(".")) - 1 if w.wbs_order else 0


# ---------------------------------------------------------------- IF-PMS-04 (S25)


@dataclass
class WbsResult:
    received: int = 0
    added: int = 0
    changed: int = 0
    marked: int = 0  # 삭제됨 표시(ERP 문서가 참조 중)
    removed: int = 0  # 참조가 없어 지운 작업
    baseline_no: str | None = None
    warnings: list[str] = field(default_factory=list)
    skipped: bool = False  # 옛 기준선의 늦은 통지라 반영하지 않았다

    def text(self) -> str:
        return (f"받은 {self.received}건(추가 {self.added}, 바뀜 {self.changed}), 삭제 표시 {self.marked}건, 지운 작업 {self.removed}건"
                + (f", 기준계획 {self.baseline_no}" if self.baseline_no else ""))


def wbs_referenced(s: Session, pjt_seq: int, wbs_key: str) -> bool:
    """다른 ERP 문서가 이 작업 키(`wbs_key`)를 가리키는가. `wbs_key` 칸을 가진 모든 테이블을 읽는다(다른 모듈 테이블은 읽기만 한다)."""
    for t in Base.metadata.tables.values():
        if t.name == "pj_wbs" or "wbs_key" not in t.c:
            continue
        q = select(func.count()).select_from(t).where(t.c.wbs_key == wbs_key)
        if "pjt_seq" in t.c:
            q = q.where(t.c.pjt_seq == pjt_seq)
        if int(s.scalar(q) or 0) > 0:
            return True
    return False


_TRACKED = ("parent_key", "wbs_order", "wbs_name", "task_type", "task_flag", "unit_seq", "unit_no_recv", "plan_from", "plan_to",
            "plan_days", "weight", "plan_mh", "dept_seq", "is_leaf", "is_deleted", "baseline_no")


def baseline_order(no: str | None) -> int | None:
    """기준 계획 번호(`BL00`·`BL01`…, PMS 기준선 번호)의 순서 값. 끝의 숫자다. 읽을 수 없으면 None."""
    if not no:
        return None
    digits = ""
    for ch in reversed(str(no).strip()):
        if not ch.isdigit():
            break
        digits = ch + digits
    return int(digits) if digits else None


def current_baseline(s: Session, pjt_seq: int) -> str | None:
    """ERP가 지금 가진 기준 계획 번호: 가장 나중에 받은(`recv_at`) 작업들의 기준 계획 번호(S25 머리와 같다)."""
    recv = s.scalar(select(func.max(PjWbs.recv_at)).where(PjWbs.pjt_seq == pjt_seq))
    if recv is None:
        return None
    return s.scalars(select(PjWbs.baseline_no).where(PjWbs.pjt_seq == pjt_seq, PjWbs.recv_at == recv)).first()


def is_older_baseline(incoming: str | None, current: str | None) -> bool:
    """받은 기준 계획이 ERP가 가진 것보다 옛 것인가(번호의 순서 값이 작다). 어느 쪽이든 번호를 읽을 수 없으면 옛 것으로 보지 않는다
    (반영한다: 받은 것을 버리는 쪽은 근거가 분명할 때만). 같은 번호는 덮어쓴다(같은 기준선의 재전송)."""
    a, b = baseline_order(incoming), baseline_order(current)
    return a is not None and b is not None and a < b


def receive_wbs(s: Session, payload: dict, *, via: str = "통지") -> WbsResult:
    """IF-PMS-04 (9절): 받은 묶음으로 (프로젝트, 작업 키)별로 덮어쓴다. 묶음에 없는 작업은 ERP 문서가 가리키지 않으면 지우고 가리키면 삭제됨으로만 표시한다.

    `via`는 기록에 남길 경로(`통지`·`가져오기`). 호기는 받은 호기번호(`erp_unit_no`)로 이 프로젝트의 `pj_unit`과 맞춘다. 맞는 호기가 없으면 비우고 경고에 적는다.
    """
    if not isinstance(payload, dict):
        raise Invalid("본문이 올바르지 않습니다.")
    p = project_by_no(s, payload.get("erp_pjt_no"))
    tasks = payload.get("tasks")
    if not isinstance(tasks, list):
        raise Invalid("작업 목록(tasks)이 없습니다.")
    baseline = (payload.get("baseline_no") or None)
    baseline = str(baseline)[:20] if baseline else None
    res = WbsResult(received=len(tasks), baseline_no=baseline)
    if via == "통지":
        cur = current_baseline(s, p.pjt_seq)
        if is_older_baseline(baseline, cur):
            # 연동 계약 6절 "순서": 재시도로 옛 기준선의 통지가 늦게 오면 새 WBS를 덮지 않는다. [WBS가져오기]는 늘 PMS의 최신이라 보지 않는다.
            res.skipped = True
            res.warnings.append(f"옛 기준 계획 {baseline}의 통지라 반영하지 않았습니다(ERP는 {cur}).")
            return res
    now = clock.now()
    units = {u.unit_no: u.unit_seq for u in s.scalars(select(PjUnit).where(PjUnit.pjt_seq == p.pjt_seq)) if u.unit_no}
    depts = {d.dept_cd: d.dept_seq for d in s.scalars(select(DaDept))}
    existing = {w.wbs_key: w for w in s.scalars(select(PjWbs).where(PjWbs.pjt_seq == p.pjt_seq))}
    seen: set[str] = set()
    parents: set[str] = set()
    parsed: list[tuple[str, dict]] = []
    for i, t in enumerate(tasks, start=1):
        if not isinstance(t, dict) or not t.get("task_key"):
            raise Invalid(f"{i}번째 작업에 작업 키(task_key)가 없습니다.")
        key = str(t["task_key"])[:36]
        if key in seen:
            raise Invalid(f"작업 키 {key}가 묶음에 두 번 있습니다.")
        seen.add(key)
        if t.get("parent_key"):
            parents.add(str(t["parent_key"])[:36])
        unit_no = (t.get("erp_unit_no") or "").strip() or None
        unit_seq = None
        if unit_no:
            unit_seq = units.get(unit_no)
            if unit_seq is None:
                res.warnings.append(f"작업 {t.get('wbs_no') or key}: 호기번호 {unit_no}에 맞는 호기가 이 프로젝트에 없어 비웠습니다.")
        dept_cd = (t.get("dept_cd") or "").strip() or None
        dept_seq = depts.get(dept_cd) if dept_cd else None
        if dept_cd and dept_seq is None:
            res.warnings.append(f"작업 {t.get('wbs_no') or key}: 부서코드 {dept_cd}가 ERP에 없어 책임부서를 비웠습니다.")
        flag = (t.get("task_flag") or "").strip() or None
        parsed.append((key, {
            "parent_key": (str(t["parent_key"])[:36] if t.get("parent_key") else None), "wbs_order": (t.get("wbs_no") or None),
            "wbs_name": (t.get("task_name") or None), "task_type": (t.get("task_type") or None), "task_flag": flag,
            "unit_seq": unit_seq, "unit_no_recv": unit_no, "plan_from": _date(t.get("plan_from")), "plan_to": _date(t.get("plan_to")),
            "plan_days": _int(t.get("plan_days"), "기간"), "weight": _dec(t.get("weight"), "가중치"),
            "plan_mh": _dec(t.get("plan_mh"), "계획공수"), "dept_seq": dept_seq, "is_deleted": False, "baseline_no": baseline}))
    for key, vals in parsed:
        vals["is_leaf"] = key not in parents
        w = existing.get(key)
        if w is None:
            s.add(PjWbs(pjt_seq=p.pjt_seq, wbs_key=key, recv_at=now, **vals))
            res.added += 1
            continue
        diff = False
        for k in _TRACKED:
            old = getattr(w, k)
            new = vals[k]
            if (Decimal(old) != Decimal(new)) if isinstance(new, Decimal) and old is not None else old != new:
                diff = True
            setattr(w, k, new)
        w.recv_at = now
        res.changed += 1 if diff else 0
    s.flush()
    for key, w in existing.items():
        if key in seen:
            continue
        if wbs_referenced(s, p.pjt_seq, key):
            if not w.is_deleted:
                res.marked += 1
            w.is_deleted = True
            w.recv_at = now
        else:
            s.delete(w)
            res.removed += 1
    s.flush()
    log_change("pj_wbs", p.pjt_seq, WBS_LOG_KIND, {"via": [None, via], "received": [None, res.received], "added": [None, res.added],
                                                  "changed": [None, res.changed], "marked": [None, res.marked],
                                                  "removed": [None, res.removed], "baseline_no": [None, baseline]}, session=s)
    return res


def last_import(s: Session, pjt_seq: int) -> dict | None:
    """S25 접는 영역 "마지막 가져오기 결과". 변경 기록(`WBS가져오기`)의 가장 최근 줄."""
    for h in change_history(["pj_wbs"], str(pjt_seq), session=s, limit=20):
        if h["work_kind"] == WBS_LOG_KIND:
            c = h["changes"]
            return {"at": h["created_at"], "via": c["via"][1], "received": c["received"][1], "added": c["added"][1],
                    "changed": c["changed"][1], "marked": c["marked"][1], "removed": c["removed"][1]}
    return None


def import_text(info: dict | None) -> str | None:
    if info is None:
        return None
    return (f"{info['at']:%Y-%m-%d %H:%M} {info['via']}: 받은 건수 {info['received']}, 바뀐 건수 {info['added'] + info['changed']}"
            f"(추가 {info['added']}, 바뀜 {info['changed']}), 삭제 표시 {info['marked']}, 지운 작업 {info['removed']}")


def pull_wbs(s: Session, pjt_no: str, *, pjt_seq: int) -> WbsResult:
    """[WBS가져오기]: PMS의 가장 최근 기준선을 `GET /if/v1/pms/projects/{프로젝트번호}/wbs`로 받아 `receive_wbs`로 덮어쓴다 (9절).

    대기열을 거치지 않는 동기 호출이다. 연동 기록(`if_log`)은 업무 처리가 되돌려져도 남게 따로 쓴다.
    """
    c = cfg()
    acct = accounts.send_account_for(s, "PMS")
    if acct is None or PMS_WBS not in accounts.allowed_ifs(acct):
        raise Conflict("PMS로 보낼 연동 계정(보냄)이 없거나 IF-PMS-04가 허용되지 않아 WBS를 가져오지 못했습니다.")
    ab = c.b("if_account")
    client = IfClient(base_url=ab.get(acct, "base_url") or "", account_id=ab.get(acct, "account_id"),
                      sign_key=accounts.sign_key_for_send(acct))
    started = clock.now_ms()
    resp = client.request("GET", f"/if/v1/pms/projects/{quote(pjt_no, safe='')}/wbs")
    used_at = clock.now()
    ok = resp.ok and isinstance(resp.body, dict)
    detail = None if ok else (resp.error if resp.status is None
                              else failure_note(resp, f"HTTP {resp.status} " + (_reason(resp.body) or (resp.text or "")[:300])))
    write_if_log(own_session=True, direction=accounts.direction_code("보냄"), if_no=PMS_WBS,
                 peer_system=code(c.major("peer_system"), "PMS"), if_key=pjt_no, request_id=resp.request_id,
                 account_id=ab.get(acct, "account_id"), started_at=started, http_status=resp.status, elapsed_ms=resp.elapsed_ms,
                 agent_result=result_value("성공" if ok else "실패"), agent_detail=detail,
                 body=f"(WBS 요청 {pjt_no})", body_is_summary=False)
    # 주 세션의 쓰기(계정 사용 시각, 받은 WBS 반영)는 위 기록을 커밋한 뒤에 한다. 기록보다 먼저 주 세션이 DB에 쓰면
    # SQLite 파일 DB에서 기록 세션이 그 쓰기 잠금에 막힌다(`database is locked`).
    ab.set(acct, "last_used_at", used_at)
    if not ok:
        if resp.status == 404:
            raise Conflict("PMS에 이 프로젝트의 기준 계획이 없습니다. PMS에서 초기계획을 저장하십시오.")
        if resp.status is None or resp.status >= 500:
            raise Conflict(f"PMS에 연결하지 못했거나 PMS 오류로 WBS를 가져오지 못했습니다({detail}).")
        raise Conflict(f"PMS가 WBS 요청을 거절했습니다: {_reason(resp.body) or resp.status}")
    body = dict(resp.body)
    if not body.get("erp_pjt_no"):
        body["erp_pjt_no"] = pjt_no
    if body["erp_pjt_no"] != pjt_no:
        raise Conflict(f"PMS가 다른 프로젝트({body['erp_pjt_no']})의 WBS를 돌려줬습니다.")
    return receive_wbs(s, body, via="가져오기")


def _reason(body) -> str | None:
    if isinstance(body, dict):
        errs = body.get("errors") or []
        texts = [(e.get("message") or e.get("code")) if isinstance(e, dict) else str(e) for e in errs]
        return "; ".join(t for t in texts if t) or body.get("message")
    return None


# ---------------------------------------------------------------- 7.5절 표시 계산 (S26)


def computed_plan_rate(w: PjWbs, report_date: date | None) -> Decimal | None:
    """작업 계획진척률이 비었을 때 ERP 계산: (보고일 − 계획시작일 + 1) ÷ 일정소요일수 × 100, 0~100으로 자른다."""
    if report_date is None or w.plan_from is None or not w.plan_days:
        return None
    v = Decimal((report_date - w.plan_from).days + 1) / Decimal(w.plan_days) * HUNDRED
    return q2(min(max(v, ZERO), HUNDRED))


def achievement(prog: Decimal | None, plan: Decimal | None) -> Decimal | None:
    """달성률 = 진척률 ÷ 계획진척률 × 100. 계획진척률이 0이거나 없으면 비운다."""
    if prog is None or plan is None or Decimal(plan) == 0:
        return None
    return q2(Decimal(prog) / Decimal(plan) * HUNDRED)


def _wavg(items: list[tuple[Decimal | None, Decimal]]) -> Decimal | None:
    """실적가중치 가중평균. 가중치가 모두 0이면 단순 평균. 값이 없는 항목은 0으로 센다."""
    if not items:
        return None
    total_w = sum((w for _, w in items), ZERO)
    if total_w == 0:
        return sum((Decimal(v or 0) for v, _ in items), ZERO) / len(items)
    return sum((Decimal(v or 0) * w for v, w in items), ZERO) / total_w


def compute_display(wbs: list[PjWbs], rows: dict[str, PjProgressReportRow], report_date: date | None) -> dict[str, dict]:
    """작업 키 → `{plan, prog, achv, done, is_summary, depth}`. 삭제됨 작업은 뺀다(7.5절).

    - 최하위 작업: 받은 값. 계획진척률이 비어 있으면 날짜로 계산하고, 진척률이 100이면 완료여부를 켠다. 달성률은 ERP가 계산한다.
    - 상위 작업: 바로 아래 작업 값의 실적가중치 가중평균(요약 행의 가중치는 PMS가 하위 말단 기간의 합으로 보낸다). 소수 둘째 자리에서 반올림한다.
    """
    live = [w for w in wbs if not w.is_deleted]
    kids: dict[str | None, list[PjWbs]] = {}
    keys = {w.wbs_key for w in live}
    for w in live:
        kids.setdefault(w.parent_key if w.parent_key in keys else None, []).append(w)
    out: dict[str, dict] = {}
    raw: dict[str, tuple[Decimal | None, Decimal | None]] = {}

    def walk(w: PjWbs) -> tuple[Decimal | None, Decimal | None]:
        ch = kids.get(w.wbs_key, [])
        r = rows.get(w.wbs_key)
        if not ch:
            plan = Decimal(r.plan_rate) if r is not None and r.plan_rate is not None else computed_plan_rate(w, report_date)
            prog = Decimal(r.prog_rate) if r is not None and r.prog_rate is not None else None
            done = bool(r.is_done) if r is not None else False
            out[w.wbs_key] = {"plan": plan, "prog": prog, "done": done or (prog is not None and prog >= HUNDRED), "is_summary": False}
            raw[w.wbs_key] = (plan, prog)
            return plan, prog
        vals = [walk(c) for c in ch]
        wts = [Decimal(c.weight or 0) for c in ch]
        plan = _wavg([(v[0], wt) for v, wt in zip(vals, wts)])
        prog = _wavg([(v[1], wt) for v, wt in zip(vals, wts)])
        raw[w.wbs_key] = (plan, prog)
        out[w.wbs_key] = {"plan": q2(plan), "prog": q2(prog), "done": prog is not None and q2(prog) >= HUNDRED, "is_summary": True}
        return plan, prog

    for w in kids.get(None, []):
        walk(w)
    for w in live:
        o = out[w.wbs_key]
        o["achv"] = achievement(o["prog"], o["plan"])
        o["depth"] = depth_of(w)
    return out


def project_rates(wbs: list[PjWbs], rows: dict[str, PjProgressReportRow], report_date: date | None,
                  sent_prog: Decimal | None) -> tuple[Decimal | None, Decimal | None, Decimal | None]:
    """프로젝트 계획진척률(최하위 작업 계획진척률의 실적가중치 가중평균), 진척률(PMS가 보낸 값, 없으면 같은 식), 달성률(진척률 ÷ 계획진척률 × 100)."""
    live = [w for w in wbs if not w.is_deleted]
    parent_keys = {w.parent_key for w in live if w.parent_key}
    leaves = [w for w in live if w.wbs_key not in parent_keys]
    plans, progs = [], []
    for w in leaves:
        r = rows.get(w.wbs_key)
        plan = Decimal(r.plan_rate) if r is not None and r.plan_rate is not None else computed_plan_rate(w, report_date)
        prog = Decimal(r.prog_rate) if r is not None and r.prog_rate is not None else None
        plans.append((plan, Decimal(w.weight or 0)))
        progs.append((prog, Decimal(w.weight or 0)))
    plan = q2(_wavg(plans))
    prog = q2(sent_prog) if sent_prog is not None else q2(_wavg(progs))
    return plan, prog, achievement(prog, plan)


# ---------------------------------------------------------------- IF-PMS-05 (S26)


@dataclass
class ProgressResult:
    report_seq: int
    rows: int
    warnings: list[str] = field(default_factory=list)


def receive_progress(s: Session, payload: dict) -> ProgressResult:
    """IF-PMS-05 (9절): (프로젝트, 보고차수)의 머리와 (보고서, 작업 키)별 줄을 덮어쓴다.

    보고차수가 `pj_report_period`에 없으면 실패(422)로 응답한다(담당자가 S08로 만든 뒤 PMS가 다시 보낸다). 같은 차수를 다시 받으면 같은 작업 키의 줄을 덮어쓰고
    이번에 안 온 줄은 그대로 둔다(즉시 통지는 바뀐 줄만 온다).

    마감 통지(`close_yn` 참)가 그 차수의 최종 값이다(연동 계약 4.2절): 받으면 그 보고차수를 마감으로 표시하고, 그 뒤에 늦게 온 즉시 통지는
    값을 덮지 않고 200으로 받되 경고를 돌려준다. 마감 통지는 다시 와도(재전송) 덮는다.
    """
    if not isinstance(payload, dict):
        raise Invalid("본문이 올바르지 않습니다.")
    p = project_by_no(s, payload.get("erp_pjt_no"))
    name = (payload.get("period_no") or "").strip()
    if not name:
        raise Invalid("보고차수(period_no)가 없습니다.")
    period = s.scalars(select(PjReportPeriod).where(PjReportPeriod.biz_unit_seq == p.biz_unit_seq, PjReportPeriod.period_name == name,
                                                    PjReportPeriod.period_kind_cd == code("7013", "주차", session=s))).first()
    if period is None:
        raise Invalid(f"보고차수 {name}가 ERP에 없습니다. WBS진척보고주기생성에서 만든 뒤 다시 보내십시오.", code="no_report_period")
    rows_in = payload.get("rows") or []
    if not isinstance(rows_in, list):
        raise Invalid("작업 목록(rows)이 올바르지 않습니다.")
    now = clock.now()
    warnings: list[str] = []
    closing = payload.get("close_yn") is True or str(payload.get("close_yn")).lower() in ("true", "1", "y")
    for what, v in [("프로젝트 진척률", payload.get("pjt_rate"))] + [
            (f"{i}번째 줄 {n}", r.get(k)) for i, r in enumerate(rows_in, start=1) if isinstance(r, dict)
            for n, k in (("계획진척률", "plan_rate"), ("진척률", "rate"))]:
        _rate(v, what)  # 범위를 먼저 모두 본다(일부만 반영하지 않는다)
    rep = s.scalars(select(PjProgressReport).where(PjProgressReport.pjt_seq == p.pjt_seq, PjProgressReport.period_seq == period.period_seq)).first()
    if rep is not None and rep.is_closed and not closing:
        return ProgressResult(report_seq=rep.report_seq, rows=0, warnings=[
            f"보고차수 {name}는 이미 마감 통지를 받았습니다. 마감 통지가 최종 값이라 이 즉시 통지는 반영하지 않았습니다."])
    if rep is None:
        rep = PjProgressReport(pjt_seq=p.pjt_seq, period_seq=period.period_seq, biz_unit_seq=p.biz_unit_seq)
        s.add(rep)
    rep.report_date = _date(payload.get("report_date")) or rep.report_date or clock.today()
    emp_no = (payload.get("reporter_emp_no") or "").strip()
    if emp_no:
        e = s.scalars(select(HrEmp).where(HrEmp.emp_no == emp_no)).first()
        rep.reporter_emp_seq = e.emp_seq if e else None
        if e is None:
            warnings.append(f"보고자 사번 {emp_no}가 ERP에 없어 보고자를 비웠습니다.")
    if payload.get("current_stage") is not None:
        rep.current_stage = str(payload["current_stage"])[:100] or None
    rep.recv_at = now
    if closing:
        rep.is_closed = True
    s.flush()
    wbs = {w.wbs_key: w for w in s.scalars(select(PjWbs).where(PjWbs.pjt_seq == p.pjt_seq))}
    have = {r.wbs_key: r for r in s.scalars(select(PjProgressReportRow).where(PjProgressReportRow.report_seq == rep.report_seq))}
    next_serl = int(s.scalar(select(func.max(PjProgressReportRow.serl)).where(PjProgressReportRow.report_seq == rep.report_seq)) or 0) + 1
    seen: set[str] = set()
    for i, r in enumerate(rows_in, start=1):
        if not isinstance(r, dict) or not r.get("task_key"):
            raise Invalid(f"{i}번째 줄에 작업 키(task_key)가 없습니다.")
        key = str(r["task_key"])[:36]
        if key in seen:
            raise Invalid(f"작업 키 {key}가 한 번 더 있습니다.")
        seen.add(key)
        w = wbs.get(key)
        if w is None:
            warnings.append(f"작업 키 {key}가 ERP WBS에 없습니다(WBS를 먼저 받으십시오).")
        plan = q2(_dec(r.get("plan_rate"), "계획진척률"))
        if plan is None and w is not None:
            plan = computed_plan_rate(w, rep.report_date)
        prog = q2(_dec(r.get("rate"), "진척률"))
        row = have.get(key)
        if row is None:
            row = PjProgressReportRow(report_seq=rep.report_seq, serl=next_serl, wbs_key=key)
            next_serl += 1
            s.add(row)
        row.plan_rate, row.prog_rate = plan, prog
        row.achv_rate = achievement(prog, plan)
        row.is_done = bool(r.get("done_yn")) or (prog is not None and prog >= HUNDRED)  # 진척률 100이면 완료여부를 켠다(7.5절)
        row.act_from, row.act_to = _date(r.get("act_from")), _date(r.get("act_to"))
    s.flush()
    all_rows = {r.wbs_key: r for r in s.scalars(select(PjProgressReportRow).where(PjProgressReportRow.report_seq == rep.report_seq))}
    plan, prog, achv = project_rates(list(wbs.values()), all_rows, rep.report_date, _dec(payload.get("pjt_rate"), "프로젝트 진척률"))
    rep.plan_rate, rep.prog_rate, rep.achv_rate = plan, prog, achv
    s.flush()
    return ProgressResult(report_seq=rep.report_seq, rows=len(rows_in), warnings=warnings)


def latest_wbs_row(s: Session, pjt_seq: int, wbs_key: str) -> PjProgressReportRow | None:
    """그 작업(WBS)이 들어 있는 가장 최근 진척보고의 줄(보고일·받은 시각·보고서 번호 순). 한 번도 보고되지 않았으면 `None`.
    즉시 통지는 바뀐 줄만 오므로 작업마다 보고서가 다를 수 있다."""
    q = (select(PjProgressReportRow).join(PjProgressReport, PjProgressReport.report_seq == PjProgressReportRow.report_seq)
         .where(PjProgressReport.pjt_seq == pjt_seq, PjProgressReportRow.wbs_key == wbs_key)
         .order_by(PjProgressReport.report_date.desc(), PjProgressReport.recv_at.desc(), PjProgressReport.report_seq.desc()))
    return s.scalars(q).first()


def wbs_done_by_pms(s: Session, pjt_seq: int, wbs_key: str) -> PjWbs | None:
    """PMS가 마지막으로 보낸 진척에서 그 작업이 완료(완료 여부 또는 진척률 100)면 그 WBS 줄을, 아니면 `None`(삭제된 작업도 `None`)."""
    w = s.scalars(select(PjWbs).where(PjWbs.pjt_seq == pjt_seq, PjWbs.wbs_key == wbs_key)).first()
    if w is None or w.is_deleted:
        return None
    r = latest_wbs_row(s, pjt_seq, wbs_key)
    if r is None:
        return None
    return w if (r.is_done or (r.prog_rate is not None and Decimal(r.prog_rate) >= HUNDRED)) else None


def report_rows(s: Session, report_seq: int) -> dict[str, PjProgressReportRow]:
    return {r.wbs_key: r for r in s.scalars(select(PjProgressReportRow).where(PjProgressReportRow.report_seq == report_seq))}
