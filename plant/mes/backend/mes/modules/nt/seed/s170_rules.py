"""알림 규칙 seed (MES 01 7.12절 "01이 seed하는 규칙" 표) + 다른 문서가 규칙을 더하는 도우미 `add_nt_rule`.

ORDER 170: 코드(100)·메뉴(110) 뒤, 02~06의 seed(400~)보다 앞. 다른 문서의 seed는 이 파일의 `add_nt_rule`을 불러 자기 규칙을 더한다.

```python
from mes.modules.nt.seed.s170_rules import add_nt_rule

add_nt_rule(s, "WO-DISPATCHED", "작업지시 배분", "02", timing="즉시", importance="보통", mail_group="단독",
            mail_yn=False, screen_yn=True, pop_yn=True, mandatory_yn=False,
            recipient_desc="배분된 작업반(POP 띠), PRODCTL",
            title_tpl="[MES] 작업지시 {wo_no} 배분", line_tpl="작업지시 {wo_no}({item_name})가 {crew_name}에 배분되었습니다.",
            link_tpl="#/s/02-03?wo_no={wo_no}", param_desc="{wo_no} 작업지시번호, {item_name} 품명, {crew_name} 작업반", sort_no=20)
```
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code

from ...sy.seed.s100_codes import _set, seed_helper
from ..models import NtRule

ORDER = 170

# 사람이 화면(01-24)에서 고치는 값. 이미 있는 규칙을 다시 불러도 고치지 않는다(바꾼 값을 지킨다)
_ADMIN_EDITABLE = ("use_yn", "mail_yn", "screen_yn", "pop_yn", "importance", "optout_yn", "title_tpl", "line_tpl", "link_tpl")


@seed_helper
def add_nt_rule(s, rule_cd: str, rule_name: str, owner_doc: str, *, timing: str = "즉시", importance: str = "보통",
                mail_group: str = "단독", mail_yn: bool = False, screen_yn: bool = True, pop_yn: bool = False,
                mandatory_yn: bool = False, optout_yn: bool | None = None, recipient_desc: str = "",
                extractor: str | None = None, title_tpl: str = "", line_tpl: str = "", link_tpl: str = "",
                param_desc: str = "", sort_no: int = 100, phase: int = 1, use_yn: bool = True) -> NtRule:
    """알림 규칙 한 줄(`nt_rule`). 다른 문서의 seed도 쓴다. 다시 불러도 오류가 없다.

    - `timing` 1522(즉시·일일), `importance` 1523(긴급·높음·보통), `mail_group` 1524(단독·일일 알림 메일) 이름.
    - `optout_yn`(수신자가 끌 수 있음)을 안 주면 필수가 아닐 때 켠다.
    - `extractor`: 일일 규칙이 `@nt_extractor`로 등록한 함수 이름(보이기용). 실제 연결은 규칙코드로 한다.
    - `sort_no`: 메일 안 절 순서(중요도가 같을 때 작은 쪽이 먼저).
    - 이미 있으면 구조(이름·담당 문서·시점·메일 묶음·필수·수신자 설명·자리표시자·순서)는 이 호출의 값으로 고치고,
      01-24에서 사람이 고치는 값(사용·메일·화면·POP·중요도·끌 수 있음·문구 틀)은 그대로 둔다.
    - 머리(`rule_cd`의 앞)는 담당 문서의 영역이다(7.12절). 문구 틀의 `{이름}`은 `param_desc`에 적는다.
    """
    values = dict(rule_name=rule_name, owner_doc=owner_doc, timing=code("1522", timing, session=s),
                  mail_group=code("1524", mail_group, session=s), mandatory_yn=mandatory_yn,
                  recipient_desc=recipient_desc, extractor=extractor, param_desc=param_desc, sort_no=sort_no,
                  phase=phase)
    editable = dict(use_yn=use_yn, mail_yn=mail_yn, screen_yn=screen_yn, pop_yn=pop_yn,
                    importance=code("1523", importance, session=s),
                    optout_yn=(not mandatory_yn) if optout_yn is None else optout_yn, title_tpl=title_tpl,
                    line_tpl=line_tpl, link_tpl=link_tpl)
    r = s.scalars(select(NtRule).where(NtRule.rule_cd == rule_cd)).first()
    if r is None:
        r = NtRule(rule_cd=rule_cd, **values, **editable)
        s.add(r)
    else:
        _set(r, **values)
    s.flush()
    return r


# (규칙코드, 알림 이름, 시점, 중요도, 메일 묶음, 메일, 화면, POP, 필수, 수신자, 추출 처리, 제목 틀, 줄 틀, 링크 틀, 자리표시자 목록)
# 7.12절 표의 시점·중요도·수신자·메일·화면·POP·필수 그대로. 문구·링크·자리표시자는 구현이 정했다(12절).
RULES = [
    ("SY-ACCOUNT-NEW", "계정 생성 안내(임시 비밀번호)", "즉시", "보통", "단독", 1, 0, 0, 1, "본인", None,
     "[MES] 관리 화면 계정이 만들어졌습니다",
     "계정 {user_id}이(가) 만들어졌습니다. 임시 비밀번호는 {temp_password}입니다. 처음 로그인할 때 비밀번호를 바꾸십시오.", "",
     "{user_id} 사용자ID, {temp_password} 임시 비밀번호(메일 본문에만 들어가고 저장된 문구·본문에는 가린다)"),
    ("SY-PW-RESET", "비밀번호 초기화 안내", "즉시", "보통", "단독", 1, 0, 0, 1, "본인", None,
     "[MES] 비밀번호가 초기화되었습니다",
     "계정 {user_id}의 비밀번호가 초기화되었습니다. 임시 비밀번호는 {temp_password}입니다. 처음 로그인할 때 비밀번호를 바꾸십시오.", "",
     "{user_id} 사용자ID, {temp_password} 임시 비밀번호(메일 본문에만 들어가고 저장된 문구·본문에는 가린다)"),
    ("SY-ACCOUNT-LOCKED", "관리 화면 계정 잠김", "즉시", "높음", "단독", 0, 1, 0, 0, "SYSADMIN", None,
     "[MES] 관리 화면 계정 잠김", "계정 {user_id}이(가) 비밀번호를 {fail_count}회 틀려 잠겼습니다.", "#/s/01-07",
     "{user_id} 사용자ID, {fail_count} 실패 횟수"),
    ("SY-PIN-LOCKED", "작업자 PIN 잠김", "즉시", "보통", "단독", 0, 1, 1, 0, "주 작업반(POP 띠), 그 반장", None,
     "[MES] 작업자 PIN 잠김", "{worker_name}({emp_no})의 PIN이 잠겼습니다. 작업자등록에서 잠금을 풀어 주십시오.", "#/s/01-05",
     "{emp_no} 사번, {worker_name} 성명"),
    ("SY-TERM-UNKNOWN", "등록되지 않은 기기의 POP 접근 반복", "즉시", "높음", "단독", 1, 1, 0, 1, "SYSADMIN, AUDIT", None,
     "[MES] 등록되지 않은 기기의 POP 접근", "등록되지 않은 기기({client_ip})가 POP에 {count}회 접근했습니다.", "#/s/01-25",
     "{client_ip} 접속 IP, {count} 시도 횟수"),
    ("SY-TERM-EXPIRE", "단말 키 만료 30일 전", "일일", "보통", "일일 알림 메일", 1, 1, 0, 0, "SYSADMIN", "term_expire",
     "", "단말 {term_no}({term_name})의 키가 {expires_on}에 만료됩니다({days}일 남음).", "#/s/01-06",
     "{term_no} 단말 번호, {term_name} 단말 이름, {expires_on} 만료일, {days} 남은 일수"),
    ("SY-AUTH-ADMIN", "관리자·감사 그룹 구성원, 통제기술 상한 변경", "즉시", "높음", "단독", 1, 1, 0, 1, "AUDIT", None,
     "[MES] 관리자·감사 권한 변경",
     "권한 변경({work}): {group_cd}{kind} {worker_name} {emp_no}{target_cd}", "#/s/01-25",
     "{work} 변경 내용(추가·제외·부여·해제), {group_cd} 그룹, {worker_name} 성명, {emp_no} 사번, {kind} 통제기술 상한 변경 종류, "
     "{target_cd} 상한을 바꾼 대상"),
    ("SY-DOC-REV", "표준류·도면 새 개정 시행", "즉시", "보통", "단독", 0, 0, 1, 0, "적용 범위 작업반", None,
     "", "{title}({doc_no}) Rev {rev_no}가 시행되었습니다.", "",
     "{title} 문서 이름, {doc_no} 문서번호, {rev_no} 개정"),
    ("SY-DOC-DENIED", "문서 열람 거부(등급 초과) 하루 모음", "일일", "보통", "일일 알림 메일", 1, 1, 0, 0, "AUDIT", "doc_denied",
     "", "{date} 문서 열람이 등급 때문에 {count}건 거부되었습니다.", "#/s/01-21", "{date} 날짜, {count} 거부 건수"),
    ("SY-MAIL-FAIL", "알림 메일 발송 실패", "즉시", "보통", "단독", 0, 1, 0, 0, "SYSADMIN", None,
     "", "알림 메일을 보내지 못했습니다: {to_addr} / {subject} ({error})", "#/s/01-24",
     "{to_addr} 받는 주소, {subject} 제목, {error} 마지막 오류"),
    ("IF-FAILED", "연동 실패", "즉시", "높음", "단독", 1, 1, 0, 1, "SYSADMIN, 인터페이스 담당 문서의 그룹", None,
     "[MES] 연동 실패 {if_no}", "연동 {if_no} {if_key}이(가) 실패했습니다: {reason}", "#/s/01-32",
     "{if_no} 인터페이스 번호, {if_key} 연동 키, {reason} 사유"),
    ("IF-HOLD-AGED", "하루 넘은 보류 수신", "일일", "보통", "일일 알림 메일", 1, 1, 0, 0, "SYSADMIN", "hold_aged",
     "", "보류된 수신 {count}건이 {hours}시간을 넘었습니다(가장 오래된 건 {oldest}).", "#/s/01-32",
     "{count} 건수, {hours} 기준 시간, {oldest} 가장 오래된 보류 시각"),
    ("IF-MD-MISSING", "기준정보 미수신", "즉시", "높음", "일일 알림 메일", 1, 1, 0, 1, "SYSADMIN, PRODCTL", None,
     "", "기준정보를 받지 못했습니다: {names}", "#/s/01-34", "{names} 받지 못한 기준정보 묶음 이름(쉼표로)"),
    ("IF-MD-WARN", "기준정보 수신 경고", "즉시", "보통", "단독", 0, 1, 0, 0, "PRODCTL", None,
     "", "기준정보 수신 경고: {message}", "#/s/01-34", "{message} 경고 내용"),
]


def run(s) -> None:
    for i, (cd, name, timing, imp, mg, mail, screen, pop, mand, who, extractor, title, line, link, pdesc) in enumerate(RULES, 1):
        add_nt_rule(s, cd, name, "01", timing=timing, importance=imp, mail_group=mg, mail_yn=bool(mail),
                    screen_yn=bool(screen), pop_yn=bool(pop), mandatory_yn=bool(mand), recipient_desc=who,
                    extractor=extractor, title_tpl=title, line_tpl=line, link_tpl=link, param_desc=pdesc, sort_no=i * 10)
