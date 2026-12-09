"""작성 화면 주소 열기 판정 (그룹웨어 04 4.4절, 5.3절, 7.3·7.4절). 04-03의 서버 쪽.

`judge_open`은 7.4절 판정표를 위에서부터 한 줄씩 본다(처음 걸리는 줄이 결과). 결과마다 `ex_open_log`에 한 줄을 남긴다(토큰·토큰 해시는 남기지 않는다).
주소를 열 수 있는 사람은 로그인한 기안자 본인뿐이다: 주소만으로 그룹웨어 세션을 만들지 않는다(개요 9.3절).

| # | 검사 | 결과 (4502) · HTTP |
|---|---|---|
| 0 | 같은 접속 IP의 분당 요청 ≤ `ex.open_rate_per_min` | 횟수초과 · 429 |
| 1 | 작성 건 번호에 맞는 작성 건 | 주소오류 · 404 |
| 2 | 취소 → 폐기됨, 상신됨·토큰 사용 뒤 → 사용됨, 만료(상태 또는 유효 시각) → 만료, 토큰 해시 NULL → 폐기됨 | 410 |
| 3 | SHA-256(토큰) = `token_hash` | 토큰불일치 · 404 |
| 4 | 로그인한 세션 | 로그인필요 · 401 `{login_url}`(토큰은 쓰지 않는다) |
| 5 | 세션의 사번 = 기안자 | 다른사람 · 403 (`open_deny_cnt` +1, 한도면 토큰 폐기, `EX-OPEN-DENIED`) |
| 6 | `emp_can_draft(기안자)` | 기안불가 · 403 |
| 7 | 토큰 사용 → 03 `doc_create_from_draft` | 성공 · 200 `{redirect, compose_url, doc_seq}` |

응답에는 판정 7번을 통과했을 때만 문서 정보(문서 번호)를 싣는다. `주소오류`와 `토큰불일치`는 같은 문장·같은 상태로 답해 작성 건 번호가 있는지 알리지 않는다(5.3절).
`사용됨`이고 로그인한 사람이 기안자 본인이면 03 임시저장 함으로 이어 쓸 길(`resume_url`, `compose_url`)을 함께 준다(7.3절 "한 번만").
"""

from __future__ import annotations

from datetime import timedelta

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from plant_common import clock
from plant_common.codes import code, code_name

from ..ap.services import doc_create_from_draft
from ..og.services import emp_can_draft, emp_get
from ..sy.services import auth_login_url, env_int
from .drafts import draft_by_no
from .models import ExDraft, ExOpenLog
from .notify import audit_users, notify
from .util import ST_CANCELED, ST_EXPIRED, ST_SUBMITTED, same, sha256_hex, user_agent_family

HOME_PATH = "/approval/box/임시저장"
MSG = {
    "횟수초과": "요청이 너무 많습니다. 잠시 뒤 다시 하십시오.",
    "주소오류": "주소가 올바르지 않습니다.",
    "만료": "작성 유효 시각이 지났습니다.",
    "사용됨": "이미 연 주소입니다.",
    "폐기됨": "보안을 위해 이 주소를 쓸 수 없게 했습니다.",
    "로그인필요": "그룹웨어에 로그인하십시오.",
    "다른사람": "지금 로그인한 사람은 이 문서의 기안자가 아닙니다.",
    "기안불가": "그룹웨어에서 기안할 수 없는 계정입니다.",
}
HTTP = {"횟수초과": 429, "주소오류": 404, "토큰불일치": 404, "만료": 410, "사용됨": 410, "폐기됨": 410, "로그인필요": 401, "다른사람": 403,
        "기안불가": 403, "성공": 200}


def _body(result: str, **extra) -> tuple[int, dict]:
    """`토큰불일치`는 `주소오류`와 같은 문장·같은 코드로 답한다(번호 유무를 가리지 않는다)."""
    shown = "주소오류" if result == "토큰불일치" else result
    return HTTP[result], {"result": shown, "code": shown, "message": MSG[shown], **extra}


def _log(s: Session, draft_no: str, d: ExDraft | None, result: str, *, sess: dict | None, cookie: str | None, ip: str | None,
         ua: str | None) -> None:
    s.add(ExOpenLog(opened_at=clock.now_ms(), req_draft_no=(draft_no or "")[:30], draft_seq=d.draft_seq if d else None,
                    result=code("4502", result, session=s), user_seq=sess["user_seq"] if sess else None,
                    emp_no=sess.get("emp_no") if sess else None, client_ip=(ip or "")[:45],
                    session_hash=sha256_hex(cookie)[:12] if (sess and cookie) else None, ua_family=user_agent_family(ua)))
    s.flush()


def _burst(s: Session, ip: str | None, sess: dict | None) -> None:
    """10분 안에 같은 접속 IP의 `주소오류`·`토큰불일치`가 `ex.open_burst_count`를 넘으면 `EX-OPEN-BURST`(보안감사, 10분에 한 번)."""
    now = clock.now_ms()
    fails = (code("4502", "주소오류", session=s), code("4502", "토큰불일치", session=s))
    n, kinds = s.execute(select(func.count(), func.count(func.distinct(ExOpenLog.req_draft_no))).where(
        ExOpenLog.client_ip == (ip or ""), ExOpenLog.result.in_(fails), ExOpenLog.opened_at >= now - timedelta(minutes=10))).one()
    if n < env_int("ex.open_burst_count", 20, session=s):
        return
    who = f"{sess.get('name') or ''} / {sess.get('emp_no') or ''}" if sess else "없음"
    notify(s, "EX-OPEN-BURST", [(u, "보안감사") for u in audit_users(s)], None,
           {"client_ip": ip or "", "fail_count": n, "draft_count": kinds, "who": who}, f"IP:{ip}:{int(now.timestamp() // 600)}")


def judge_open(s: Session, draft_no: str, token: object, *, sess: dict | None, cookie: str | None, ip: str | None,
               ua: str | None) -> tuple[int, dict]:
    """7.4절. `sess`는 01 `auth_current`의 값(없으면 None). `(HTTP 상태, 응답 본문)`을 돌려준다. 거부도 정상 반환이라 호출한 쪽이 커밋한다(기록이 남는다)."""
    now = clock.now_ms()
    log = lambda result, d=None: _log(s, draft_no, d, result, sess=sess, cookie=cookie, ip=ip, ua=ua)  # noqa: E731
    # 0 접속 IP의 분당 요청 한도
    recent = s.scalar(select(func.count()).select_from(ExOpenLog).where(
        ExOpenLog.client_ip == (ip or ""), ExOpenLog.opened_at >= now - timedelta(seconds=60))) or 0
    if recent >= env_int("ex.open_rate_per_min", 10, session=s):
        log("횟수초과")
        return _body("횟수초과")
    # 1 작성 건
    d = draft_by_no(draft_no, session=s) if isinstance(draft_no, str) else None
    if d is None:
        log("주소오류")
        _burst(s, ip, sess)
        return _body("주소오류")
    # 2 끝난 작성 건
    st = code_name(d.status, session=s)
    result = None
    if st == ST_CANCELED:
        result = "폐기됨"
    elif st == ST_SUBMITTED or (d.token_hash is None and d.token_void_reason == "사용"):
        result = "사용됨"
    elif st == ST_EXPIRED or d.expires_at <= now:
        result = "만료"
    elif d.token_hash is None:
        result = "폐기됨"
    if result is not None:
        log(result, d)
        extra = {}
        if result == "사용됨" and sess and sess.get("emp_no") == d.drafter_emp_no and d.doc_seq:
            extra = {"resume_url": HOME_PATH, "compose_url": f"/approval/compose/{d.doc_seq}", "doc_seq": d.doc_seq}
        return _body(result, **extra)
    # 3 토큰
    if not isinstance(token, str) or not same(sha256_hex(token), d.token_hash):
        log("토큰불일치", d)
        _burst(s, ip, sess)
        return _body("토큰불일치")
    # 4 로그인
    if sess is None:
        log("로그인필요", d)
        return _body("로그인필요", login_url=auth_login_url(f"/approval/compose/erp/{d.draft_no}", session=s))
    # 5 기안자 본인
    if sess.get("emp_no") != d.drafter_emp_no:
        d.open_deny_cnt = (d.open_deny_cnt or 0) + 1
        mx = env_int("ex.open_deny_max", 3, session=s)
        voided = d.open_deny_cnt >= mx
        if voided:
            d.token_hash, d.token_void_reason = None, "폐기"
        log("다른사람", d)
        _denied_alert(s, d, sess, ip, "주소를 폐기했습니다" if voided else f"{mx - d.open_deny_cnt}번")
        return _body("다른사람")
    # 6 기안 가능
    if not emp_can_draft(d.drafter_emp_no, clock.today(), session=s)["ok"]:
        log("기안불가", d)
        return _body("기안불가")
    # 7 토큰 사용 → 03 임시저장(연동) 문서. 03이 오류를 내면 토큰 사용도 되돌린다(한 트랜잭션)
    with s.begin_nested():
        # 두 요청이 같은 토큰으로 동시에 와도 하나만 쓰도록 조건부 UPDATE로 해시를 지운다(한 번만, 7.3절)
        won = s.execute(update(ExDraft).where(ExDraft.draft_seq == d.draft_seq, ExDraft.token_hash == d.token_hash)
                        .values(token_hash=None, token_void_reason="사용")).rowcount
        if won != 1:
            res = None
        else:
            s.refresh(d)
            if d.token_used_at is None:
                d.token_used_at = now.replace(microsecond=0)
            res = doc_create_from_draft(d.draft_seq, sess["user_seq"], session=s)
            d.doc_seq = res["doc_seq"]
    if res is None:
        log("사용됨", d)
        return _body("사용됨")
    log("성공", d)
    return 200, {"result": "성공", "redirect": res["compose_url"], "compose_url": res["compose_url"], "doc_seq": res["doc_seq"],
                 "created": res.get("created", True)}


def _denied_alert(s: Session, d: ExDraft, sess: dict, ip: str | None, remain: str) -> None:
    """`EX-OPEN-DENIED`: 기안자와 보안감사. 접속 IP는 보안감사 카드에만 싣는다(7.11절). 열 때마다 알리려고 중복 키에 횟수를 붙인다."""
    opener = f"{sess.get('name') or ''} / {sess.get('emp_no') or ''}"
    opened_at = clock.now().strftime("%Y-%m-%d %H:%M:%S")
    base = {"draft_no": d.draft_no, "opener": opener, "opened_at": opened_at, "remain": remain}
    key = f"DRAFT:{d.draft_no}:{d.open_deny_cnt}"
    tgt = {"ref_table": "ex_draft", "ref_seq": d.draft_seq}
    notify(s, "EX-OPEN-DENIED", [(d.drafter_user_seq, "기안자")], tgt, {**base, "client_ip": "(보안감사에게만 보입니다)"}, key,
           sec_grade=d.sec_grade)
    notify(s, "EX-OPEN-DENIED", [(u, "보안감사") for u in audit_users(s)], tgt, {**base, "client_ip": ip or ""}, key,
           sec_grade=d.sec_grade)
