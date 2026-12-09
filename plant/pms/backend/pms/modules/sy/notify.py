"""알림 엔진의 "넣기" (설계서 01 7.8절). 묶기·메일 발송·배치(`NT.DAILY`, `NT.MAIL.SEND`)·합치기·가림은 다음 일이다.

```python
from pms.modules.sy.services import nt_put, nt_extractor

nt_put("WK-OVERRUN-2W", [pm_user_seq], {"pjt_seq": 7, "ref_table": "wk_overrun", "ref_seq": 3},
       {"pjt_no": "HRS-260302-001", "task_name": "2호기 고압 모듈 용접"}, dedup_key=task_key)

@nt_extractor("WK-DELAY-DAILY")          # 일일·주간 규칙의 대상 추출 처리(NT.DAILY가 부른다)
def delay_targets(base_date): return [(recipients, target, params, dedup_key, importance, merge_key), ...]
```
"""

from __future__ import annotations

import importlib
import json
import re
import uuid
from collections.abc import Callable
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.codes import code
from plant_common.db.engine import current_session

from .models import NtItem, NtRule, NtUserPref, SyUser

# ---------------------------------------------------------------- 대상 추출 처리 등록부

EXTRACTORS: dict[str, Callable[[date], list[tuple]]] = {}


def nt_extractor(rule_cd: str):
    """일일·주간 규칙의 대상 추출 처리를 등록한다. 입력은 기준일, 출력은
    `[(recipients, target, params, dedup_key, importance, merge_key)]`(importance·merge_key는 생략 가능)."""

    def deco(fn):
        if rule_cd in EXTRACTORS and EXTRACTORS[rule_cd].__module__ != fn.__module__:
            raise ValueError(f"알림 규칙 '{rule_cd}'의 대상 추출 처리가 이미 등록되어 있습니다.")
        EXTRACTORS[rule_cd] = fn
        return fn

    return deco


# ---------------------------------------------------------------- 넣기

_PLACEHOLDER = re.compile(r"\{(\w+)\}")


def render(tpl: str | None, values: dict[str, Any]) -> str:
    """틀의 `{자리표시자}`를 값으로 채운다. 값이 없는 자리표시자는 그대로 둔다(빠진 값이 눈에 띄게)."""
    if not tpl:
        return ""

    def sub(m: re.Match) -> str:
        v = values.get(m.group(1))
        return m.group(0) if v is None else str(v)

    return _PLACEHOLDER.sub(sub, tpl)


def _project_grade(s: Session, pjt_seq: int | None) -> str | None:
    """프로젝트 등급 복사. 02의 `pj_project` 모델이 아직 없으면 None(→ `사내`)."""
    if pjt_seq is None:
        return None
    try:
        pm = importlib.import_module("pms.modules.pj.models")
    except ModuleNotFoundError as e:
        if e.name in ("pms.modules.pj", "pms.modules.pj.models"):
            return None
        raise
    model = getattr(pm, "PjProject", None)
    if model is None:
        return None
    pj = s.get(model, pjt_seq)
    return getattr(pj, "sec_grade_cd", None) if pj is not None else None


def _importance(rule: NtRule, given: str | None) -> str:
    """규칙 값을 복사한다. 넣는 쪽이 준 값이 더 높으면(1102는 긴급 < 높음 < 보통 순) 그것을 쓴다."""
    if not given:
        return rule.importance_cd
    cd = given if (len(given) == 7 and given.isdigit()) else code("1102", given)
    return cd if cd < rule.importance_cd else rule.importance_cd


def _created_src(src: str | None) -> str:
    if src:
        return src[:100]
    ctx = ctxmod.current()
    if ctx.user_seq is not None:
        return f"user:{ctx.user_seq}"
    return (ctx.actor_label or "시스템")[:100]


def nt_put(rule_cd: str, recipients: list[int] | tuple[int, ...], target: dict | None, params: dict | None,
           dedup_key: str | None, importance: str | None = None, merge_key: str | None = None, *,
           base_date: date | None = None, src: str | None = None, session: Session | None = None) -> list[int]:
    """알림을 넣는다(7.8절 "넣기" 1~6). 만든 `item_seq` 목록을 돌려준다.

    1. 규칙이 `use_yn` 0이면 아무것도 하지 않는다.
    2. 수신자마다: 계정이 `사용`이 아니면 넣지 않는다(기록만 메일 `건너뜀`·화면 끔으로 한 줄. 반환 목록에는 넣지 않는다).
       수신 설정(`nt_user_pref`)이 있고 규칙이 `optout_yn`이면 그 값을 따른다.
    3. (규칙, 수신자, `dedup_key`, 기준일)이 이미 있으면 넣지 않는다(배치를 다시 돌려도 같은 알림이 두 번 생기지 않는다).
       `dedup_key`를 주지 않으면 중복을 거르지 않는다.
    4. 대상 프로젝트의 등급을 `sec_grade_cd`에 복사하고(02의 `pj_project`가 없으면 `사내`), 줄 틀로 `message`, 링크 틀로 `link_url`을 만든다.
    5. 화면 알림은 넣는 즉시 보인다. 메일은 `대기`(메일 묶기는 `NT.MAIL.SEND`·`NT.DAILY`가 한다).
    6. 부르는 쪽의 트랜잭션 안에서 쓴다(커밋하지 않는다). 업무가 되돌려지면 알림도 생기지 않는다.

    `target` = `{pjt_seq, ref_table, ref_seq, task_key}`(모두 선택), `params` = 줄·링크 틀에 채울 값.
    `importance`는 코드값 또는 이름(`"긴급"`), `merge_key`는 합치기 키(`NCR:NCR-2027-0031`, 7.8절).
    """
    s = session or current_session()
    rule = s.scalars(select(NtRule).where(NtRule.rule_cd == rule_cd)).first()
    if rule is None:
        raise LookupError(f"알림 규칙 '{rule_cd}'가 없습니다(01 seed 또는 그 문서의 seed 확인).")
    if not rule.use_yn:
        return []
    target = dict(target or {})
    params = dict(params or {})
    day = base_date or clock.today()
    active = code("1006", "사용", session=s)
    mail_wait, mail_skip, mail_none = (code("1104", n, session=s) for n in ("대기", "건너뜀", "메일없음"))
    grade = _project_grade(s, target.get("pjt_seq")) or code("1008", "사내", session=s)
    importance_cd = _importance(rule, importance)
    values = {**{k: v for k, v in target.items() if v is not None}, **params}
    message = render(rule.line_tpl, values)[:500]
    link = render(rule.link_tpl, values)[:400]
    key = (str(dedup_key)[:100] if dedup_key is not None else uuid.uuid4().hex)
    made: list[int] = []
    seen: set[int] = set()
    for rec in recipients:
        if rec in seen:
            continue
        seen.add(rec)
        user = s.get(SyUser, rec)
        if user is None:
            continue
        exists = s.scalars(select(NtItem.item_seq).where(
            NtItem.rule_seq == rule.rule_seq, NtItem.recipient_seq == rec, NtItem.dedup_key == key,
            NtItem.base_date == day)).first()
        if exists is not None:
            continue  # 3
        inactive = user.acct_status_cd != active
        screen_yn, mail_yn = bool(rule.screen_yn), bool(rule.mail_yn)
        muted = False
        if rule.optout_yn:  # 수신 설정을 따른다(필수 규칙은 끌 수 없으므로 optout_yn이 꺼져 있다)
            pref = s.get(NtUserPref, (rec, rule.rule_seq))
            if pref is not None:
                screen_yn = screen_yn and bool(pref.screen_yn)
                muted = mail_yn and not pref.mail_yn
                mail_yn = mail_yn and bool(pref.mail_yn)
        if inactive:
            screen_yn, status = False, mail_skip  # 2: 기록만 남긴다
        elif not rule.mail_yn:
            status = mail_none  # 규칙이 화면 알림만 쓴다
        elif muted:
            status = mail_skip  # 수신자가 메일을 껐다
        elif not (user.email or "").strip():
            status = mail_none  # 이메일이 비어 있다
        else:
            status = mail_wait
        item = NtItem(
            rule_seq=rule.rule_seq, recipient_seq=rec, base_date=day, dedup_key=key, merge_key=merge_key,
            pjt_seq=target.get("pjt_seq"), ref_table=target.get("ref_table"), ref_seq=target.get("ref_seq"),
            task_key=str(target["task_key"]) if target.get("task_key") else None, sec_grade_cd=grade,
            importance_cd=importance_cd, message=message, params=json.dumps(params, ensure_ascii=False, default=str),
            link_url=link, screen_yn=screen_yn, mail_status_cd=status, is_test=False, created_src=_created_src(src))
        s.add(item)
        s.flush()
        if not inactive:
            made.append(item.item_seq)
    return made

