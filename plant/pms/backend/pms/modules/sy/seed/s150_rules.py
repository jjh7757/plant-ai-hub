"""알림 규칙 (PMS 01 7.8절 "01이 seed하는 규칙" 12개) + 다른 문서가 자기 seed에서 부를 `add_rule`.

- 01의 즉시 규칙은 메일 묶음이 모두 `단독`, 일일 규칙은 `일일 알림 메일`이다.
- 문구 틀(`title_tpl`·`line_tpl`·`link_tpl`)은 설계서가 정하지 않아 이 파일이 정했다. 자리표시자는 `{이름}`이고 `param_desc`에 적었다.
  `link_tpl`은 `01.site.base_url` 뒤에 붙는 상대 주소다.
- **임시 비밀번호는 알림 기록에 남기지 않는다**(7.10절 "비밀번호는 어느 기록에도 넣지 않는다"). `SY-ACCOUNT-NEW`·`SY-PW-RESET`의 줄 틀에는
  비밀번호 자리표시자가 없다. 메일 본문에만 싣는 방식은 메일 발송을 만드는 일에서 정한다.
- 일일 규칙의 `extractor`는 그 규칙의 대상 추출 처리 이름이다(다음 일에서 `@nt_extractor(규칙코드)`로 등록한다).

```python
from pms.modules.sy.seed.s150_rules import add_rule
add_rule(s, "WK-OVERRUN-2W", "Over-run 2주 이상", "03", "즉시", "긴급", "단독", mail=True, screen=True, mandatory=True,
         recipient_desc="그 프로젝트 PM", title_tpl="…", line_tpl="…", link_tpl="…", param_desc="…", sort_no=1)
```
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common.codes import code

from ..models import NtRule

ORDER = 150


def add_rule(s, rule_cd: str, name: str, owner_doc: str, timing: str, importance: str, mail_group: str, *,
             mail: bool = True, screen: bool = True, mandatory: bool = False, optout: bool = False,
             recipient_desc: str = "", extractor: str | None = None, title_tpl: str = "", line_tpl: str = "",
             block_tpl: str | None = None, link_tpl: str = "", param_desc: str = "", sort_no: int = 0, phase: int = 1,
             use_yn: bool = True) -> NtRule:
    """알림 규칙 한 줄을 넣는다(멱등: 같은 규칙코드가 있으면 그것을 돌려준다).
    `timing`은 발송 시점(1101), `importance`는 중요도(1102), `mail_group`은 메일 묶음(1103)의 이름이다."""
    row = s.scalars(select(NtRule).where(NtRule.rule_cd == rule_cd)).first()
    if row is not None:
        return row
    row = NtRule(rule_cd=rule_cd, rule_name=name, owner_doc=owner_doc, timing_cd=code("1101", timing, session=s),
                 importance_cd=code("1102", importance, session=s), mail_group_cd=code("1103", mail_group, session=s),
                 mail_yn=mail, screen_yn=screen, mandatory_yn=mandatory, optout_yn=optout, recipient_desc=recipient_desc,
                 extractor=extractor, title_tpl=title_tpl, line_tpl=line_tpl, block_tpl=block_tpl, link_tpl=link_tpl,
                 param_desc=param_desc, sort_no=sort_no, phase=phase, use_yn=use_yn)
    s.add(row)
    s.flush()
    return row


IMM, DAILY = ("즉시", "단독"), ("일일", "일일 알림 메일")

# (규칙코드, 알림 이름, 시점·메일묶음, 중요도, 수신자, 메일, 화면, 필수, 추출 처리, 제목 틀, 줄 틀, 링크 틀, 값 이름)
RULES = [
    ("SY-ACCOUNT-NEW", "계정 생성 안내(임시 비밀번호)", IMM, "보통", "본인", True, False, True, None,
     "[{site_name}] 계정이 만들어졌습니다",
     "{user_name}님의 계정이 만들어졌습니다. 임시 비밀번호는 메일로만 안내하며 72시간 안에 바꿔야 합니다.",
     "/", "site_name, user_name, login_id"),
    ("SY-PW-RESET", "비밀번호 초기화 안내", IMM, "보통", "본인", True, False, True, None,
     "[{site_name}] 비밀번호가 초기화되었습니다",
     "{user_name}님의 비밀번호가 초기화되었습니다. 임시 비밀번호는 메일로만 안내하며 72시간 안에 바꿔야 합니다.",
     "/", "site_name, user_name, login_id"),
    ("SY-ACCOUNT-LOCKED", "계정 잠김", IMM, "높음", "시스템 관리자 그룹", False, True, False, None,
     "계정이 잠겼습니다", "{user_name}({login_id})님의 계정이 로그인 실패로 잠겼습니다.",
     "/settings/users?user={user_seq}", "user_name, login_id, user_seq"),
    ("SY-ADMIN-CHANGE", "관리자·감사 그룹 또는 대외비 권한 변경", IMM, "높음", "보안감사 그룹", True, True, True, None,
     "관리자 권한이 바뀌었습니다", "{actor_name}님이 {change}을(를) 바꿨습니다: {target_label}",
     "/settings/audit", "actor_name, change, target_label"),
    ("SY-SECRET-DOWNLOAD", "통제기술 프로젝트 엑셀 다운로드", IMM, "높음", "보안감사 그룹", False, True, True, None,
     "통제기술 프로젝트 엑셀 다운로드", "{user_name}님이 통제기술 프로젝트 {pjt_no}의 {menu_name} 화면을 엑셀로 내려받았습니다.",
     "/settings/audit", "user_name, pjt_no, menu_name"),
    ("SY-ROLE-REVIEW", "부서 이동자 권한 검토", DAILY, "보통", "시스템 관리자 그룹", True, True, False, "sy_role_review_targets",
     "부서 이동자 권한 검토", "{user_name}님이 {dept_name}(으)로 옮겼습니다. 권한그룹을 검토하십시오.",
     "/settings/users?user={user_seq}", "user_name, dept_name, user_seq"),
    ("SY-OWNER-GONE", "퇴사·휴직자 담당 미완료 작업", DAILY, "높음", "그 프로젝트 PM", True, True, True, "sy_owner_gone_targets",
     "퇴사·휴직자 담당 작업", "[{pjt_no}] {pjt_name}: 퇴사·휴직한 {user_name}님이 맡은 미완료 작업이 {task_count}건 있습니다.",
     "/projects/{pjt_seq}/tasks", "pjt_no, pjt_name, user_name, task_count, pjt_seq"),
    ("SY-PM-GONE", "PM 퇴사·휴직", IMM, "긴급", "그 프로젝트의 PMO, PMO 권한그룹", True, True, True, None,
     "PM이 퇴사·휴직했습니다", "[{pjt_no}] {pjt_name}: PM {user_name}님이 {reason}했습니다. ERP에서 새 PM을 지정하십시오.",
     "/projects/{pjt_seq}/summary", "pjt_no, pjt_name, user_name, reason, pjt_seq"),
    ("SY-MAIL-FAIL", "알림 메일 발송 실패", IMM, "보통", "시스템 관리자 그룹", False, True, False, None,
     "알림 메일 발송 실패", "{to_addr}로 보내는 알림 메일이 {try_count}회 실패했습니다: {error}",
     "/settings/notifications", "to_addr, try_count, error"),
    ("IF-FAILED", "연동 실패(재시도 끝)", IMM, "높음", "시스템 관리자 그룹", True, True, True, None,
     "연동이 실패했습니다", "{if_no} {if_key} 연동이 {try_count}회 시도 끝에 실패했습니다: {error}",
     "/settings/integration", "if_no, if_key, try_count, error"),
    ("IF-HOLD-AGED", "하루 넘은 보류 수신", DAILY, "보통", "시스템 관리자 그룹", True, True, False, "if_hold_aged_targets",
     "하루 넘은 보류 수신", "{if_no} 보류 수신 {count}건이 하루를 넘겼습니다(사유: {hold_reason}).",
     "/settings/integration", "if_no, count, hold_reason"),
    ("IF-SYNC-MISSING", "사용자·조직 동기화 미수신", DAILY, "높음", "시스템 관리자 그룹", True, True, True, "if_sync_missing_targets",
     "사용자·조직 동기화 미수신", "사용자·조직 동기화(IF-PMS-01)를 {hours}시간 넘게 받지 못했습니다.",
     "/settings/integration", "hours"),
]


def run(s):
    for i, (cd, name, (timing, mail_group), imp, rcpt, mail, screen, mand, extractor, title, line, link, pdesc) in enumerate(RULES, start=1):
        add_rule(s, cd, name, "01", timing, imp, mail_group, mail=mail, screen=screen, mandatory=mand, optout=False,
                 recipient_desc=rcpt, extractor=extractor, title_tpl=title, line_tpl=line, link_tpl=link,
                 param_desc=pdesc, sort_no=i)
