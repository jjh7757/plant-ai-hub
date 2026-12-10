"""알림 규칙 seed 도우미와 01이 소유한 규칙 행 (그룹웨어 01 7.12절 "01이 seed하는 규칙", 6.8절).

02~04는 자기 seed에서 `add_nt_rule`을 부른다(ORDER 400 이상, 이 파일이 먼저 돈다):

```python
from gw.modules.nt.seed.s200_rules import add_nt_rule

add_nt_rule(s, "AP-REQUEST", "결재요청", "03", timing="즉시", importance="보통", mail_group="단독", screen=True, mail=True,
            roles=["결재자", "대결자"], recipient_desc="현재 결재 차례인 결재자(대결자)",
            title="(전자결재) 결재요청", head="[결재요청] {drafter_name} - {doc_title}",
            lines=[("문서 종류", "{form_name}"), ("문서 제목", "{doc_title}"), ("기안자", "{drafter_label}")],
            link="/approval/docs/{doc_id}", subject="[결재요청] {doc_title}",
            params={"drafter_name": "기안자 이름", "doc_title": "문서 제목", "form_name": "양식 이름",
                    "drafter_label": "기안자 이름 직급(부서)", "doc_id": "결재 문서 ID"},
            remind=True, remind_checker="ap_remind_check")
```

- `roles`: 구성표(`nt_rule_role`)의 기본 행. 역할 이름(1525) 또는 `(역할, 화면, 메일)`. 이름만 주면 규칙의 `screen`·`mail`을 따른다.
  `allowed_roles`를 따로 주지 않으면 `roles`가 곧 허용 역할이다(허용 역할을 더 넓게 두고 구성표 기본은 좁게 하려면 `allowed_roles`를 준다).
- `params`: 자리표시자 목록(이름 → 설명). 틀(`title`·`head`·`lines`·`link`·`subject`)이 쓰는 `{이름}`은 모두 여기 있어야 한다
  (`company`·`base_url`은 엔진이 채워 주므로 적지 않아도 된다). 틀에 없는 이름을 쓰면 `ValueError`.
- 규칙코드 머리는 담당 문서의 영역이다: `SY-`·`IF-` = 01, `AL-`·`FM-` = 02, `AP-` = 03, `EX-` = 04.
- 이미 있는 규칙이면 정의(이름·시점·틀·허용 역할·리마인더 설정)를 고치되, 화면에서 바꾼 `사용`·`화면`·`메일`·`중요도`·`수신자가 끌 수 있음`과
  이미 있는 구성표 행은 그대로 둔다. 없는 구성표 행만 더한다.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence

from sqlalchemy import select

from plant_common.codes import code

from ...sy.seed.s100_codes import _set, seed_helper
from ..cards import BUILTIN, PLACEHOLDER
from ..models import NtRule, NtRuleRole

ORDER = 200

PREFIX_DOC = {"SY": "01", "IF": "01", "AL": "02", "FM": "02", "AP": "03", "EX": "04"}
ALL_ROLES = ("본인", "기안자", "결재자", "협조자", "수신자", "열람자", "원결재자", "대결자", "결재관리자", "시스템관리자", "보안감사")


@seed_helper
def add_nt_rule(s, rule_cd: str, name: str, owner_doc: str, *, timing: str = "즉시", importance: str = "보통",
                mail_group: str = "단독", screen: bool = True, mail: bool = False, mandatory: bool = False,
                optout: bool | None = None, roles: Sequence[str | tuple[str, bool, bool]] = (),
                allowed_roles: Sequence[str] | None = None, recipient_desc: str = "", extractor: str | None = None,
                title: str, head: str = "", lines: Iterable[tuple[str, str]] = (), button: str = "자세히 보기",
                link: str = "/me/inbox", subject: str = "", params: dict[str, str] | str | None = None,
                remind: bool = False, remind_first_days: int | None = None, remind_interval_days: int | None = None,
                remind_max: int | None = None, remind_escalate_role: str | None = None, remind_checker: str | None = None,
                sort_no: int = 0, phase: int = 1, use: bool = True) -> NtRule:
    """알림 규칙 한 줄(`nt_rule`)과 구성표 기본 행(`nt_rule_role`). 값 뜻은 6.8절. `timing` 1521, `importance` 1522, `mail_group` 1523
    (이름). `mandatory`면 끌 수 없다(`optout` 기본 거짓), 아니면 `optout` 기본 참(수신자가 끌 수 있음)."""
    head_cd = rule_cd.split("-", 1)[0]
    if PREFIX_DOC.get(head_cd) != owner_doc:
        raise ValueError(f"규칙코드 {rule_cd}의 머리는 담당 문서 {PREFIX_DOC.get(head_cd)}의 영역입니다(owner_doc={owner_doc}).")
    lines = list(lines)
    role_rows = [(r, None, None) if isinstance(r, str) else (r[0], r[1], r[2]) for r in roles]
    allowed = list(allowed_roles) if allowed_roles is not None else [r[0] for r in role_rows]
    bad = [r for r in allowed if r not in ALL_ROLES] + [r[0] for r in role_rows if r[0] not in ALL_ROLES]
    if bad:
        raise ValueError(f"{rule_cd}: 수신 역할(1525)이 아닙니다: {bad}")
    outside = [r[0] for r in role_rows if r[0] not in allowed]
    if outside:
        raise ValueError(f"{rule_cd}: 구성표 기본 역할 {outside}이(가) 허용 역할에 없습니다.")
    if isinstance(params, str):
        param_desc = params
        names = set(PLACEHOLDER.findall(params))
    else:
        param_desc = ", ".join(f"{{{k}}} {v}" for k, v in (params or {}).items())
        names = set((params or {}).keys())
    used = set()
    for tpl in [title, head, link, subject] + [v for _, v in lines]:
        used.update(PLACEHOLDER.findall(tpl or ""))
    unknown = used - names - set(BUILTIN)
    if unknown and names:
        raise ValueError(f"{rule_cd}: 틀이 쓰는 자리표시자 {sorted(unknown)}가 자리표시자 목록(params)에 없습니다.")
    card_lines = json.dumps([{"label": lb, "value_tpl": v} for lb, v in lines], ensure_ascii=False)
    r = s.scalars(select(NtRule).where(NtRule.rule_cd == rule_cd)).first()
    fresh = r is None
    if fresh:
        r = NtRule(rule_cd=rule_cd, screen_yn=screen, mail_yn=mail, mandatory_yn=mandatory,
                   optout_yn=(not mandatory) if optout is None else optout, use_yn=use,
                   importance=code("1522", importance, session=s))
        s.add(r)
    _set(r, rule_name=name, owner_doc=owner_doc, timing=code("1521", timing, session=s),
         mail_group=code("1523", mail_group, session=s),
         allowed_roles=",".join(code("1525", x, session=s) for x in allowed), recipient_desc=recipient_desc or name,
         extractor=extractor, card_title_tpl=title, card_head_tpl=head, card_lines=card_lines, button_label=button,
         link_tpl=link, mail_subject_tpl=subject or title, param_desc=param_desc, remind_yn=remind,
         remind_first_days=remind_first_days, remind_interval_days=remind_interval_days, remind_max=remind_max,
         remind_escalate_role=code("1525", remind_escalate_role, session=s) if remind_escalate_role else None,
         remind_checker=remind_checker, sort_no=sort_no, phase=phase)
    s.flush()
    for role, sc, ml in role_rows:
        rc = code("1525", role, session=s)
        if s.get(NtRuleRole, (r.rule_seq, rc)) is None:
            s.add(NtRuleRole(rule_seq=r.rule_seq, role_cd=rc, screen_yn=r.screen_yn if sc is None else sc,
                             mail_yn=r.mail_yn if ml is None else ml))
    s.flush()
    return r


# ---------------------------------------------------------------- 01이 소유한 규칙 16개 (7.12절 표)

ORG = {"emp_no": "사번", "emp_name": "이름"}


def rules_01() -> list[dict]:
    """(7.12절 표의 순서 그대로). 구성표 기본: 표의 수신 역할 × 화면·메일."""
    return [
        dict(rule_cd="SY-ACCOUNT-NEW", name="계정 생성 안내(비밀번호 설정 링크)", importance="보통", screen=False, mail=True,
             mandatory=True, roles=["본인"], recipient_desc="새 계정의 본인",
             title="(계정) 비밀번호 설정 안내", head="계정이 만들어졌습니다. 메일의 링크로 비밀번호를 설정하십시오.",
             link="/login", subject="[{company}] 비밀번호 설정 링크", params={}, sort_no=10),
        dict(rule_cd="SY-PW-LINK", name="비밀번호 설정 링크(찾기·초기화)", importance="보통", screen=False, mail=True,
             mandatory=True, roles=["본인"], recipient_desc="비밀번호 설정 링크를 요청한 본인",
             title="(계정) 비밀번호 설정 링크", head="비밀번호 설정 링크를 보냈습니다.",
             link="/login", subject="[{company}] 비밀번호 설정 링크", params={}, sort_no=11),
        dict(rule_cd="SY-ACCOUNT-NOMAIL", name="이메일 없는 새 계정", importance="보통", screen=True, mail=False,
             roles=["시스템관리자"], recipient_desc="시스템관리자",
             title="(계정) 이메일 없는 새 계정", head="[이메일 없음] {emp_name}({emp_no}) 계정에 설정 링크를 보낼 수 없습니다",
             lines=[("사번", "{emp_no}"), ("이름", "{emp_name}"), ("처리", "사용자관리에서 [임시 비밀번호 발급]을 쓰십시오")],
             link="/settings/01-07", subject="이메일 없는 새 계정 {emp_no}", params=ORG, sort_no=12),
        dict(rule_cd="SY-ACCOUNT-LOCKED", name="계정 잠김", importance="높음", screen=True, mail=True,
             roles=["시스템관리자", "본인"], recipient_desc="시스템관리자, 잠긴 본인",
             title="(계정) 계정 잠김", head="[계정 잠김] {user_id} {name} 님의 계정이 잠겼습니다",
             lines=[("사용자ID", "{user_id}"), ("이름", "{name}"), ("잠긴 일시", "{locked_at}"), ("사유", "{reason}")],
             link="/settings/01-07", subject="[{company}] 계정 잠김 {user_id}",
             params={"user_id": "사용자ID", "name": "이름", "locked_at": "잠긴 일시", "reason": "사유"}, sort_no=13),
        dict(rule_cd="SY-MFA-CODE", name="2단계 인증번호", importance="긴급", screen=False, mail=True, mandatory=True,
             roles=["본인"], recipient_desc="로그인하는 본인(알림함에는 넣지 않는다)",
             title="(보안) 2단계 인증번호", head="인증번호를 메일로 보냈습니다.", link="/login",
             subject="[{company}] 로그인 인증번호", params={}, sort_no=14),
        dict(rule_cd="SY-AUTH-ADMIN", name="관리 그룹 구성원·등급 자격·인증키 변경", importance="높음", screen=True, mail=True,
             mandatory=True, roles=["보안감사"], recipient_desc="보안감사",
             title="(보안) 관리 권한·인증키 변경", head="[{op}] {target}",
             lines=[("변경", "{op}"), ("대상", "{target}"), ("상세", "{detail}"), ("한 사람", "{by_name}"), ("사유", "{reason}")],
             link="/settings/01-24", subject="[{company}] 관리 권한·인증키 변경 {op}",
             params={"op": "변경 종류", "target": "대상", "detail": "상세", "by_name": "한 사람", "reason": "사유"},
             sort_no=15),
        dict(rule_cd="SY-AUTH-REVIEW", name="관리 그룹 구성원의 부서이동(권한검토)", importance="보통", screen=True, mail=False,
             roles=["시스템관리자", "보안감사"], recipient_desc="시스템관리자, 보안감사",
             title="(보안) 권한검토 대상", head="[권한검토] {emp_name}({emp_no})",
             lines=[("사번", "{emp_no}"), ("이름", "{emp_name}"), ("사유", "{reason}")],
             link="/settings/01-07", subject="권한검토 {emp_no}",
             params={**ORG, "reason": "권한검토 사유"}, sort_no=16),
        dict(rule_cd="SY-POLICY-CHANGE", name="로그인 정책·보관 기간을 약하게 바꿈", importance="높음", screen=True, mail=True,
             mandatory=True, roles=["보안감사"], recipient_desc="보안감사",
             title="(보안) 정책 완화", head="[정책 완화] {item}",
             lines=[("항목", "{item}"), ("바뀐 값", "{change}"), ("한 사람", "{by_name}"), ("사유", "{reason}")],
             link="/settings/01-11", subject="[{company}] 정책 완화 {item}",
             params={"item": "항목", "change": "바뀐 값", "by_name": "한 사람", "reason": "사유"}, sort_no=17),
        dict(rule_cd="SY-LEAVER-LINES", name="퇴직·휴직자가 결재선에 걸린 진행 문서", importance="높음", screen=True, mail=True,
             roles=["결재관리자", "기안자"], recipient_desc="결재관리자, 문서 기안자",
             title="(결재) 결재선에 걸린 퇴직·휴직자", head="[{kind}] {emp_name}({emp_no})이(가) 진행 문서의 결재선에 있습니다",
             lines=[("사번", "{emp_no}"), ("이름", "{emp_name}"), ("구분", "{kind}")],
             link="/settings/01-12", subject="[{company}] 결재선에 걸린 {kind}자 {emp_no}",
             params={**ORG, "kind": "퇴직 또는 휴직"}, sort_no=18),
        dict(rule_cd="SY-REMIND-LIMIT", name="리마인더를 다 써도 처리되지 않은 알림", importance="높음", mail_group="일일 알림 메일",
             screen=True, mail=True, roles=["결재관리자"], recipient_desc="결재관리자(리마인더 규칙의 확인 역할)",
             title="(알림) 리마인더를 다 썼습니다", head="[처리 지연] {orig_title}",
             lines=[("원 알림", "{orig_head}"), ("받는 사람", "{recipient_name}"), ("다시 알린 횟수", "{remind_count}")],
             link="/dashboard", subject="리마인더 소진 {orig_title}",
             params={"orig_title": "원 알림의 카드 제목", "orig_head": "원 알림의 머리 줄", "recipient_name": "받는 사람",
                     "remind_count": "다시 알린 횟수"}, sort_no=19),
        dict(rule_cd="SY-MAIL-FAIL", name="알림 메일 발송 실패", importance="보통", screen=True, mail=False,
             roles=["시스템관리자"], recipient_desc="시스템관리자",
             title="(알림) 메일 발송 실패", head="[메일 실패] {subject}",
             lines=[("받는 주소", "{to_addr}"), ("제목", "{subject}"), ("오류", "{error}")],
             link="/settings/01-17", subject="메일 발송 실패",
             params={"to_addr": "받는 주소(가림)", "subject": "메일 제목", "error": "오류"}, sort_no=20),
        dict(rule_cd="IF-FAILED", name="연동 실패", importance="높음", screen=True, mail=True, mandatory=True,
             roles=["시스템관리자", "결재관리자"], recipient_desc="시스템관리자(IF-GW-03이면 결재관리자도)",
             title="(연동) 연동 실패", head="[연동 실패] {if_no} {if_key}",
             lines=[("인터페이스", "{if_no}"), ("연동 키", "{if_key}"), ("오류", "{error}"), ("뒤 순번 대기", "{waiting_later}건")],
             link="/settings/01-21", subject="[{company}] 연동 실패 {if_no} {if_key}",
             params={"if_no": "인터페이스 번호", "if_key": "연동 키", "error": "오류", "waiting_later": "뒤 순번 대기 건수"},
             sort_no=21),
        dict(rule_cd="IF-HOLD-AGED", name="하루 넘은 보류 수신", timing="일일", importance="보통",
             mail_group="일일 알림 메일", screen=True, mail=True, roles=["시스템관리자"], recipient_desc="시스템관리자",
             extractor="hold_aged_targets", title="(연동) 오래된 보류 수신", head="[보류 {hours}시간] {if_no} {if_key}",
             lines=[("인터페이스", "{if_no}"), ("연동 키", "{if_key}"), ("사유", "{hold_reason}"), ("보류 시간", "{hours}시간")],
             link="/settings/01-21", subject="오래된 보류 수신 {if_no}",
             params={"if_no": "인터페이스 번호", "if_key": "연동 키", "hold_reason": "보류 사유", "hours": "보류된 시간"},
             sort_no=22),
        dict(rule_cd="IF-ORG-MISSING", name="조직 미수신", importance="높음", screen=True, mail=True, mandatory=True,
             roles=["시스템관리자"], recipient_desc="시스템관리자",
             title="(연동) 조직 미수신", head="[조직 미수신] {since}부터 ERP 조직이 오지 않았습니다",
             lines=[("마지막 수신", "{since}")], link="/settings/01-12", subject="[{company}] 조직 미수신",
             params={"since": "마지막 수신 일시"}, sort_no=23),
        dict(rule_cd="IF-ORG-WARN", name="조직 수신 경고", importance="보통", screen=True, mail=False,
             roles=["시스템관리자"], recipient_desc="시스템관리자",
             title="(연동) 조직 수신 경고", head="[조직 경고] {warning}", lines=[("내용", "{warning}")],
             link="/settings/01-12", subject="조직 수신 경고", params={"warning": "경고 내용"}, sort_no=24),
        dict(rule_cd="IF-KEY-EXPIRE", name="인증키 만료 30일 전", timing="일일", importance="높음",
             mail_group="일일 알림 메일", screen=True, mail=True, mandatory=True, roles=["시스템관리자"],
             recipient_desc="시스템관리자", title="(연동) 인증키 만료 예정", head="[키 만료 {days_left}일 전] {account_id}",
             lines=[("연동 계정", "{account_id}"), ("유효종료일", "{valid_to}"), ("남은 날", "{days_left}일")],
             link="/settings/01-19", subject="인증키 만료 예정 {account_id}",
             params={"account_id": "연동 계정ID", "valid_to": "유효종료일", "days_left": "남은 날"}, sort_no=25),
    ]


def run(s) -> None:
    for spec in rules_01():
        spec = dict(spec)
        add_nt_rule(s, spec.pop("rule_cd"), spec.pop("name"), "01", **spec)
