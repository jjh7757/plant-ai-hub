"""Over-run 등록 창(03-03, 설계서 03 5.3절)의 입력 창·처리 연결. 03-01·03-07·03-08이 같이 쓴다(구현 안내 2절: 값을 묻는 작은 창은 `Action(params=[…])`).

- 항목: 추가 필요 기간(일) · 예상 완료일(둘 중 하나를 넣으면 서버가 다른 하나를 계산) · 원인 구분 · 원인 내용 · 관련 근거 셋(`NCR 번호`·`조달 품명`·`이슈 번호`, 쉼표로 여럿).
  05의 선택 창 부품(05-14)이 생기기 전까지 근거는 번호·품명을 글로 받아 서버가 05 `list_ncr`·`list_mat`·04 이슈에서 찾는다(03 12절). 못 찾으면 422.
- 작업·현재 계획완료일·원인 패널(미결 NCR·경고 자재)·이전 등록은 읽기 항목이라 입력 창이 아니라 03-07(원인 패널·Over-run 탭)과 03-08(원인·Over-run 탭)에 있다.
- `OverrunMixin`을 화면 클래스의 첫 부모로 두면 `overrun`(등록)·`overrun_cancel`(등록 취소) 처리가 붙고, 화면은 `overrun_actions(scope)`를 `actions`에 더한다.
"""

from __future__ import annotations

import re

from sqlalchemy import select

from plant_common.errors import FieldError, Invalid
from plant_common.screen import Action, F, ScreenContext

from . import overrun
from .common import task_by_seq
from .models import WkOverrun

PARAMS = [
    F("overrun_days", "추가 필요 기간(일)", "int"),
    F("expect_finish", "예상 완료일", "date"),
    F("cause_cd", "원인 구분", "code", major="3060", required=True),
    F("cause_text", "원인 내용", "textarea", required=True),
    F("ref_ncr", "관련 근거 — NCR 번호(쉼표로 여럿)", "text"),
    F("ref_mat", "관련 근거 — 조달 품명 또는 품목번호(쉼표로 여럿)", "text"),
    F("ref_issue", "관련 근거 — 이슈 번호(I-001, 쉼표로 여럿)", "text"),
]
ASK_NOTE = "저장하면 바로 유효하고 예상 일정·납기 여유에 들어갑니다. WBS 계획은 바뀌지 않습니다."


def overrun_actions(scope: str) -> list[Action]:
    return [Action(id="overrun", label="Over-run 등록", need="rw", scope=scope, params=PARAMS),
            Action(id="overrun_cancel", label="Over-run 등록 취소", need="rw", scope=scope,
                   ask="내가 등록한 Over-run(확인 전)을 취소하시겠습니까?")]


def _tokens(v) -> list[str]:
    return [x.strip() for x in re.split(r"[,;\n]", str(v or "")) if x.strip()]


def parse_refs(s, pjt_seq: int, params: dict) -> list[dict]:
    """입력 창의 글 → `[{ref_type, ref_seq, ref_label}]`. 못 찾은 번호는 422(칸 오류)."""
    out: list[dict] = []

    def bad(field: str, what: str):
        raise Invalid(f"{what}을(를) 찾을 수 없습니다.", [FieldError("params", None, field, f"{what}을(를) 찾을 수 없습니다.")])

    ncrs = _tokens(params.get("ref_ncr"))
    if ncrs:
        from pms.modules.mf import services as mf

        rows = mf.list_ncr(s, pjt_seq=pjt_seq, status="all") or []
        by = {str(r.get("ncr_no", "")).lower(): r for r in rows}
        for t in ncrs:
            r = by.get(t.lower())
            if r is None:
                bad("ref_ncr", f"NCR '{t}'")
            out.append({"ref_type": "NCR", "ref_seq": r["ncr_seq"], "ref_label": f"{r.get('ncr_no')} {r.get('content') or ''}".strip()[:200]})
    mats = _tokens(params.get("ref_mat"))
    if mats:
        from pms.modules.mf import services as mf

        rows = mf.list_mat(s, pjt_seq=pjt_seq, alert="all") or []
        for t in mats:
            r = next((x for x in rows if t in (str(x.get("item_name") or ""), str(x.get("item_no") or ""))), None)
            if r is None:
                bad("ref_mat", f"조달 '{t}'")
            out.append({"ref_type": "조달", "ref_seq": r["mat_seq"], "ref_label": str(r.get("item_name") or r.get("item_no") or "")[:200]})
    issues = _tokens(params.get("ref_issue"))
    if issues:
        from pms.modules.gr.models import IsIssue

        for t in issues:
            m = re.fullmatch(r"(?:I-)?0*(\d+)", t, flags=re.I)
            i = s.scalars(select(IsIssue).where(IsIssue.pjt_seq == pjt_seq, IsIssue.issue_no == int(m.group(1)))).first() if m else None
            if i is None:
                bad("ref_issue", f"이슈 '{t}'")
            out.append({"ref_type": "이슈", "ref_seq": i.issue_seq, "ref_label": f"I-{i.issue_no:03d} {i.title}"[:200]})
    return out


def task_seq_of(key: dict | None, rows: list[dict]) -> int:
    if rows:
        if len(rows) != 1:
            raise Invalid("작업 한 줄을 고르십시오.")
        if rows[0].get("task_seq"):
            return int(rows[0]["task_seq"])
    if (key or {}).get("task_seq"):
        return int(key["task_seq"])
    raise Invalid("작업 한 줄을 고르십시오.")


class OverrunMixin:
    """화면 클래스의 첫 부모. `action_overrun`·`action_overrun_cancel`을 붙인다."""

    def action_overrun(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        seq = task_seq_of(key, rows)
        t = task_by_seq(s, seq)
        o = overrun.register(s, task_seq=seq, user_seq=ctx.user.user_seq, days=params.get("overrun_days"), expect_finish=params.get("expect_finish"),
                             cause=params.get("cause_cd"), cause_text=params.get("cause_text"), refs=parse_refs(s, t.pjt_seq, params))
        msg = f"Over-run +{o.overrun_days}일(예상 완료 {o.expect_finish})을 등록했습니다." + (" PM에게 알렸습니다." if o.alert_yn else "")
        if o.plan_finish < overrun.today():
            msg += f" 계획완료일({o.plan_finish:%m-%d})이 지났습니다. 추가 필요 기간은 계획완료일부터 셉니다."
        return {"message": msg, "result": {"overrun_seq": o.overrun_seq, "overrun_days": o.overrun_days, "expect_finish": o.expect_finish,
                                           "alerted": bool(o.alert_yn)}}

    def action_overrun_cancel(self, ctx: ScreenContext, key, rows: list[dict], params: dict) -> dict:
        s = ctx.session
        seq = task_seq_of(key, rows)
        mine = s.scalars(select(WkOverrun).where(WkOverrun.task_seq == seq, WkOverrun.reg_by == ctx.user.user_seq,
                                                 WkOverrun.status_cd == overrun.cd(s, "3070", "등록")).order_by(WkOverrun.overrun_seq.desc())).first()
        if mine is None:
            raise Invalid("취소할 수 있는 내 Over-run(등록 상태)이 없습니다.")
        overrun.cancel(s, overrun_seq=mine.overrun_seq, user_seq=ctx.user.user_seq)
        return {"message": "Over-run 등록을 취소했습니다.", "result": {"overrun_seq": mine.overrun_seq}}
