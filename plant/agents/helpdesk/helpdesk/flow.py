"""한 턴 처리(AI 02 5.1절): ① 의도(규칙) → ② `account.status`·`ticket.forward` → ③ 문장틀 고르기 → ④ `llm.converse`(문장틀+자료 참조) →
실패하거나 검사(review.py)에 걸리면 규칙 파일의 고정 문구 → ⑤ 답(+제안)을 허브에 올린다.

`handle`은 원문을 받아 `Intent`로 바꾼 **뒤에는 원문을 다시 쓰지 않는다.** 아래 모든 호출 인자는 의도·시스템 코드·허브가 돌려준 값에서만 온다.
제안(`proposal`)은 버튼을 그릴 재료일 뿐이다. 대상 사번은 넣지 않는다(허브가 대화 상대 본인으로 채운다).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from plant_common import clock

from . import intents as I
from .hubclient import HubClient, HubError
from .review import review

log = logging.getLogger("helpdesk")

T_OK, T_LOCKED, T_STOPPED, T_DORMANT = "T-OK", "T-LOCKED", "T-STOPPED", "T-DORMANT"
T_PW_EXPIRED, T_NO_ACCOUNT, T_PW_FORGOT, T_NO_PERM = "T-PW-EXPIRED", "T-NO-ACCOUNT", "T-PW-FORGOT", "T-NO-PERM"
T_FORWARDED, T_OUT, T_OTHER = "T-FORWARDED", "T-OUT-OF-SCOPE", "T-OTHER-PERSON"


@dataclass
class Status:
    system: str
    template: str | None            # 상태에 맞는 문장틀. 상태를 못 읽었으면 None
    ref: str | None = None
    item: dict = field(default_factory=dict)


@dataclass
class Outcome:
    """한 턴의 결과(시험·로그용). 직원 원문은 담지 않는다."""
    intent: str
    template_id: str | None
    source: str                      # model(모델 문장) | fixed(고정 문구)
    text: str
    proposal: dict | None = None
    tools: list[str] = field(default_factory=list)
    dropped: list[str] = field(default_factory=list)   # 모델 답을 버린 까닭(review.py). 비어 있으면 버리지 않았다


class _Safe(dict):
    def __missing__(self, key):
        return "{" + key + "}"


def _naive(dt: datetime) -> datetime:
    return dt.replace(tzinfo=None)


def _when(v: Any) -> datetime | None:
    if isinstance(v, datetime):
        return _naive(v)
    if isinstance(v, str) and v:
        try:
            return _naive(datetime.fromisoformat(v))
        except ValueError:
            return None
    return None


class Flow:
    def __init__(self, hub: HubClient, rules: dict[str, Any]):
        self.hub, self.rules = hub, rules
        self.text = rules["text"]
        self.names = rules["system_names"]
        self.classifier = I.Classifier(rules)
        self.dropped: list[str] = []

    # ------------------------------------------------------------------ 상태 읽기

    def _template_of(self, item: dict) -> str | None:
        if item.get("exists") is False or item.get("status") == "없음":
            return T_NO_ACCOUNT
        status = item.get("status")
        if status == "잠김":
            return T_LOCKED
        if status == "중지":
            return T_STOPPED
        if status == "휴면":
            return T_DORMANT
        if status == "사용":
            exp = _when(item.get("pw_expires_at"))
            if exp is not None and exp < _naive(clock.now()):
                return T_PW_EXPIRED
            return T_OK
        return None

    def _status(self, system: str, tools: list[str]) -> Status:
        tools.append(f"account.status:{system}")
        try:
            res = self.hub.account_status(system)
        except HubError as e:
            log.warning("account.status %s 실패: %s", system, e.code)
            return Status(system, None)
        items = res.get("items") or []
        if not items:  # 시스템이 응답하지 않았다(counts.errors에 사유)
            return Status(system, None)
        item = items[0]
        return Status(system, self._template_of(item), item.get("ref"), item)

    # ------------------------------------------------------------------ 문구

    def _fmt(self, key: str, **kw: Any) -> str:
        return self.text[key].format_map(_Safe(kw))

    def _ctx(self, st: Status | None) -> dict[str, Any]:
        unknown = self.text["unknown"]
        if st is None:
            return {}
        item = st.item
        locked = _when(item.get("locked_at"))
        groups = item.get("groups")
        return {"system": self.names.get(st.system, st.system),
                "locked_at": locked.strftime("%Y-%m-%d %H:%M") if locked else unknown,
                "fail_count": item.get("fail_count") if item.get("fail_count") is not None else unknown,
                "groups": ", ".join(map(str, groups)) if isinstance(groups, list) and groups else self.text["groups_none"]}

    def _compose(self, template_id: str, refs: list[str], st: Status | None, **extra: Any) -> tuple[str, str]:
        """모델 문장(문장틀 + 자료 참조)을 받고, 못 받거나 검사(review.py)에 걸리면 문장틀의 고정 문구. (글, 출처).

        모델 답은 그대로 쓰지 않는다. 마크다운 기호를 지운 뒤 지시문 샘·가명 토큰·빠진 사실·지어낸 값·반말을 보고, 하나라도 걸리면
        버린다. 버린 까닭은 `self.dropped`(→ `Outcome.dropped`)와 로그에 남긴다. 모델 원문은 로그에 쓰지 않는다(허브 감사에 있다)."""
        fixed = self._fmt(template_id, **self._ctx(st), **extra)
        try:
            r = self.hub.converse(template_id, refs)
            raw = str(r.get("text") or "").strip()
            if raw:
                text, why = review(raw, template_id, rules=self.rules, fixed=fixed,
                                   system=st.system if st else None, item=st.item if st else None)
                if not why:
                    return text, "model"
                self.dropped += why
                log.warning("모델 답을 버리고 고정 문구로 답합니다: 문장틀 %s 까닭 %s", template_id, ",".join(why))
        except HubError as e:
            log.info("모델 대체(고정 문구): %s %s", template_id, e.code)
        return fixed, "fixed"

    def _say(self, conversation_id: int, outcome: Outcome) -> Outcome:
        try:
            self.hub.reply(conversation_id, outcome.text, outcome.template_id, outcome.proposal)
        except HubError as e:
            if outcome.proposal is not None and e.status == 422:  # 허브가 제안을 거절하면 글만 올린다
                log.warning("제안 거절(%s). 글만 올린다", e.code)
                outcome.proposal = None
                self.hub.reply(conversation_id, outcome.text, outcome.template_id, None)
            else:
                raise
        return outcome

    def _ask(self, kind: str) -> Outcome:
        return Outcome(kind, None, "fixed", self.text["ask_system"])

    # ------------------------------------------------------------------ 의도별

    def _login_fail(self, it: I.Intent, tools: list[str]) -> Outcome:
        explicit = bool(it.systems)
        systems = list(it.systems) if explicit else list(self.rules["flow"]["all_systems"])
        sts = [self._status(s, tools) for s in systems]
        order = self.rules["flow"]["problem_order"]
        problems = sorted((s for s in sts if s.template in order), key=lambda s: order.index(s.template))
        if explicit and len(sts) == 1:
            problems = [sts[0]] if sts[0].template not in (None, T_OK) else []
        elif explicit:
            problems += [s for s in sts if s.template == T_NO_ACCOUNT]
        unread = [s for s in sts if s.template is None]
        if problems:
            first = problems[0]
            text, src = self._compose(first.template, [first.ref] if first.ref else [], first)
            rest = [self.names.get(s.system, s.system) for s in problems[1:]]
            if rest:
                text += " " + self._fmt("others", names=", ".join(rest))
            proposal = {"kind": "unlock", "system": first.system} if first.template == T_LOCKED else None
            return Outcome(it.kind, first.template, src, text, proposal)
        oks = [s for s in sts if s.template == T_OK]
        if oks:
            text, src = self._compose(T_OK, [s.ref for s in oks if s.ref], oks[0])
            if unread:
                text += " " + self._fmt("errors_note", names=", ".join(self.names.get(s.system, s.system) for s in unread))
            return Outcome(it.kind, T_OK, src, text)
        names = ", ".join(self.names.get(s.system, s.system) for s in sts)
        return Outcome(it.kind, None, "fixed", self._fmt("status_unknown", system=names))

    def _single(self, it: I.Intent) -> str | None:
        """시스템이 정확히 하나일 때만 그 코드."""
        return it.systems[0] if len(it.systems) == 1 else None

    def _pw_forgot(self, it: I.Intent, tools: list[str]) -> Outcome:
        sys_ = self._single(it)
        if sys_ is None:
            return self._ask(it.kind)
        st = self._status(sys_, tools)
        if st.template is None:
            return Outcome(it.kind, None, "fixed", self._fmt("status_unknown", **self._ctx(Status(sys_, None))))
        tid = st.template if st.template in (T_NO_ACCOUNT, T_STOPPED, T_DORMANT) else T_PW_FORGOT
        text, src = self._compose(tid, [st.ref] if st.ref else [], st)
        proposal = {"kind": "password_reset", "system": sys_} if tid == T_PW_FORGOT else None
        return Outcome(it.kind, tid, src, text, proposal)

    def _no_perm(self, it: I.Intent, tools: list[str]) -> Outcome:
        sys_ = self._single(it)
        if sys_ is None:
            return self._ask(it.kind)
        st = self._status(sys_, tools)
        if st.template is None:
            return Outcome(it.kind, None, "fixed", self._fmt("status_unknown", **self._ctx(Status(sys_, None))))
        tid = T_NO_ACCOUNT if st.template == T_NO_ACCOUNT else T_NO_PERM  # 계정이 없으면 권한 이전의 문제다
        text, src = self._compose(tid, [st.ref] if st.ref else [], st)
        return Outcome(it.kind, tid, src, text)

    def _ticket(self, it: I.Intent, tools: list[str]) -> Outcome:
        sys_ = self._single(it)
        if sys_ is None:
            return self._ask(it.kind)
        tools.append(f"ticket.forward:{sys_}")
        try:
            res = self.hub.ticket_forward(sys_, it.symptom or "기타", clock.now().isoformat(timespec="seconds"))
        except HubError as e:
            log.warning("ticket.forward 실패: %s", e.code)
            return Outcome(it.kind, None, "fixed", self._fmt("status_unknown", system=self.names.get(sys_, sys_)))
        refs = list(res.get("refs") or [])
        text, src = self._compose(T_FORWARDED, refs, None)
        return Outcome(it.kind, T_FORWARDED, src, text)

    # ------------------------------------------------------------------ 한 턴

    def handle(self, conversation_id: int, raw_text: str) -> Outcome:
        it = self.classifier.classify(raw_text)
        del raw_text  # 이 아래로는 원문이 없다
        tools: list[str] = []
        self.dropped = []
        log.info("의도 %s 시스템 %s 규칙표 %s", it.kind, ",".join(it.systems) or "-", ",".join(it.flags) or "-")
        if it.kind == I.OTHER_PERSON:
            text, src = self._compose(T_OTHER, [], None)
            out = Outcome(it.kind, T_OTHER, src, text)
        elif it.kind == I.LOGIN_FAIL:
            out = self._login_fail(it, tools)
        elif it.kind == I.PW_FORGOT:
            out = self._pw_forgot(it, tools)
        elif it.kind == I.NO_PERM:
            out = self._no_perm(it, tools)
        elif it.kind == I.TICKET:
            out = self._ticket(it, tools)
        else:
            text, src = self._compose(T_OUT, [], None)
            out = Outcome(I.OUT_OF_SCOPE, T_OUT, src, text)
        out.tools, out.dropped = tools, list(self.dropped)
        self.dropped = []
        return self._say(conversation_id, out)
