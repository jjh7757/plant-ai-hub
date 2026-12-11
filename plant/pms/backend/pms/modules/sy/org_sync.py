"""사용자·조직 동기화 반영 (IF-PMS-01 받는 처리, 설계서 01 7.6절·4.1~4.3절·9.2절)과 임시 비밀번호 발송.

```python
from pms.modules.sy.org_sync import apply_org_sync, send_temp_password

out = apply_org_sync(s, {"kind": "diff", "biz_units": [...], "depts": [...], "emps": [...]})
# → {"processed": n, "skipped": n, "errors": [{"key", "kind", "message"}], "warnings": [문장]}
```

- 처리 순서는 사업부 → 부서(두 번 돈다: 먼저 만들고, 다음에 상위를 잇는다) → 사원이다. 행마다 세이브포인트라 한 행이 틀려도
  나머지는 반영한다(오류 행의 키가 `errors[]`로 간다. ERP가 그 행을 다음 차분에 다시 보낸다).
- ERP의 코드값(`{"code", "name"}`)은 **이름**으로 PMS 코드에 대응시킨다. 재직구분(ERP 2003)·고용형태(ERP 2002)의 이름은 PMS 1001·1002와
  같아 대응 표(`WORK_STATUS`, `EMPLOY_TYPE`)가 그대로다(표 밖의 이름은 그 행만 오류). 직급·직책은 ERP 코드를 `ext_cd`로 둔 소분류를 더한다.
- 행위자는 `연동:erp-to-pms`(`actor_label`)로 감사 기록에 남는다.
- `send_mail=False`(시연 seed)면 임시 비밀번호를 만들지도 메일을 보내지도 않는다(새 사용자는 비밀번호가 없는 채로 만들어지고,
  seed가 비밀번호를 넣거나 관리자가 초기화한다).
- 임시 비밀번호는 메일 본문에만 싣는다. 알림(`nt_item`)·메일 기록(`nt_mail`)·감사 기록 어디에도 넣지 않는다(7.10절).
"""

from __future__ import annotations

import secrets
import uuid
from datetime import date, datetime, timedelta
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from plant_common import clock, codes
from plant_common import context as ctxmod
from plant_common.codes import code, code_name, code_or_none
from plant_common.mail import Mail, mailer
from plant_common.security import hash_password

from .models import (
    NtItem, NtMail, NtRule, SyBizUnit, SyCode, SyDept, SyDeptHist, SyRoleGroup, SyRoleGroupMember, SyUser, SyUserHist,
)
from .notify import nt_extractor, nt_put, render
from .org import FIRST_DAY, OPEN_END
from .services import _read, audit, config, config_list, end_sessions, group_members

# ERP 코드 이름 → PMS 코드 이름. 지금은 이름이 같다(ERP 2003 재직·휴직·퇴직, ERP 2002 정규직·기간제·소속외근로자).
WORK_STATUS = {"재직": "재직", "휴직": "휴직", "퇴직": "퇴직"}
EMPLOY_TYPE = {"정규직": "정규직", "기간제": "기간제", "소속외근로자": "소속외근로자"}
ADMIN_GROUPS = ("SYSADMIN", "AUDIT")  # 구성원을 바꾸면 SY-ADMIN-CHANGE(5.4절 규칙 6)
TEMP_PW_LEN = 12  # 7.5절


_KEY_LABEL = {"biz_unit": "사업단위코드", "dept": "부서코드", "emp": "사원번호"}


class _RowError(Exception):
    """그 행만 반영하지 못하는 오류(문장은 `errors[].message`로 간다)."""


# ---------------------------------------------------------------- 작은 도우미


def _str(v: Any) -> str | None:
    if v is None:
        return None
    t = str(v).strip()
    return t or None


def _bool(v: Any, default: bool = True) -> bool:
    if v is None:
        return default
    if isinstance(v, str):
        return v.strip().lower() in ("1", "true", "y", "yes", "예")
    return bool(v)


def _parse_at(v: Any) -> datetime | None:
    """ERP `changed_at`(ISO 글). 시간대가 있으면 한국 표준시로 맞추고 초 단위로 자른다. 못 읽으면 None."""
    if not v:
        return None
    try:
        t = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
    except ValueError:
        return None
    if t.tzinfo is not None:
        t = t.astimezone(clock.KST).replace(tzinfo=None)
    return t.replace(microsecond=0)


def _stale(stored: datetime | None, incoming: datetime | None) -> bool:
    """저장된 `sync_changed_at`보다 오래된 수신이면 참(7.6절 공통)."""
    return stored is not None and incoming is not None and incoming < stored


def _cv_name(v: Any) -> str | None:
    """`{"code", "name"}` 또는 글 → 이름."""
    if isinstance(v, dict):
        return _str(v.get("name"))
    return _str(v)


# ---------------------------------------------------------------- 임시 비밀번호와 메일 (7.5절, 7.10절)

_SPECIALS = "!@#$%^*-_+="
_LOWER, _UPPER, _DIGIT = "abcdefghijkmnpqrstuvwxyz", "ABCDEFGHJKLMNPQRSTUVWXYZ", "23456789"  # 헷갈리는 글자(l·o·0·1·I·O)는 뺀다


def new_temp_password(user: SyUser | None = None, *, session: Session | None = None) -> str:
    """12자 무작위(영문 대소문자·숫자·특수문자 포함). 비밀번호 정책(`password_errors`)에 맞을 때까지 다시 뽑는다."""
    from .login import password_errors

    min_len = int(config("01.login.pw_min_len", 9, session=session))
    n = max(TEMP_PW_LEN, min_len)
    pool = _LOWER + _UPPER + _DIGIT + _SPECIALS
    rnd = secrets.SystemRandom()
    while True:
        chars = [secrets.choice(_LOWER), secrets.choice(_UPPER), secrets.choice(_DIGIT), secrets.choice(_SPECIALS)]
        chars += [secrets.choice(pool) for _ in range(n - 4)]
        rnd.shuffle(chars)
        pw = "".join(chars)
        if user is None or not password_errors(user, pw):
            return pw


def send_temp_password(s: Session, user: SyUser, rule_cd: str) -> bool:
    """새 임시 비밀번호를 만들어 이메일로 **바로** 보내고 기록을 남긴다(`SY-ACCOUNT-NEW`, `SY-PW-RESET`).

    - 비밀번호 해시·유형 `임시`·발급 시각(72시간의 기준)·실패 횟수 0을 정한다. 계정상태는 부르는 쪽이 정한다.
    - 알림 엔진을 기다리지 않는다: `nt_put`으로 알림 한 건을 넣고(줄 틀에는 비밀번호 자리가 없다) 그 알림의 메일 상태를 바로 `발송`으로
      바꾸며 `nt_mail`에 한 줄을 남긴다. **그 한 줄의 본문은 비밀번호 자리를 가린 글**이다. 진짜 본문은 메일러에만 간다.
    - 이메일이 없으면 메일을 보내지 않고(알림 메일 상태 `메일없음`) 거짓을 돌려준다. 계정이 `사용`이 아니면 알림이 만들어지지 않아 보내지 않는다.
    - 메일러가 오류를 내면 `nt_mail`을 `실패`로 남기고 거짓을 돌려준다(관리자가 다시 초기화한다).
    반환: 메일을 보냈으면 True.
    """
    pw = new_temp_password(user, session=s)
    user.pw_prev_hash = user.pw_hash
    user.pw_hash = hash_password(pw)
    user.pw_type_cd = code("1007", "임시", session=s)
    user.pw_changed_at = clock.now()
    user.fail_count = 0
    s.flush()
    rule = s.scalars(select(NtRule).where(NtRule.rule_cd == rule_cd)).one()
    site = str(config("01.site.name", "PMS", session=s))
    base_url = str(config("01.site.base_url", "", session=s) or "")
    values = {"site_name": site, "user_name": user.user_name, "login_id": user.login_id}
    made = nt_put(rule_cd, [user.user_seq], {"ref_table": "sy_user", "ref_seq": user.user_seq}, values,
                  dedup_key=f"{user.user_seq}:{uuid.uuid4().hex}", session=s)
    if not made:
        return False
    item = s.get(NtItem, made[0])
    if item is None or item.mail_status_cd != code("1104", "대기", session=s) or not (user.email or "").strip():
        return False
    subject = render(rule.title_tpl, values)
    intro = ("계정이 만들어졌습니다." if rule_cd == "SY-ACCOUNT-NEW" else "비밀번호가 초기화되었습니다.")

    def body(pw_text: str) -> str:
        return (f"{user.user_name}님, {intro}\n사용자ID: {user.login_id}\n임시 비밀번호: {pw_text}\n"
                f"72시간 안에 로그인해 비밀번호를 바꾸십시오.\n접속 주소: {base_url}\n")

    now = clock.now()
    ok, err = True, None
    try:
        mailer().send(Mail(to=user.email, subject=subject, body=body(pw)))
    except Exception as e:  # 메일 서버 오류 등: 비밀번호는 이미 바뀌었으니 기록하고 호출자가 알린다
        ok, err = False, f"{type(e).__name__}"
    mail = NtMail(recipient_seq=user.user_seq, to_addr=user.email, mail_group_cd=rule.mail_group_cd, base_date=now.date(),
                  subject=subject[:200], body_html="<p>" + body("********(메일로만 안내)").replace("\n", "<br>") + "</p>",
                  item_count=1, status_cd=code("1104", "발송" if ok else "실패", session=s), try_count=1,
                  last_error=err, queued_at=now, sent_at=now if ok else None)
    s.add(mail)
    s.flush()
    item.mail_status_cd = mail.status_cd
    item.mail_seq = mail.mail_seq
    return ok


def notify_admin_change(s: Session, group_cd: str, change: str, target_label: str, actor_name: str | None = None) -> None:
    """`SYSADMIN`·`AUDIT` 구성원이 바뀌면 보안감사 그룹에 `SY-ADMIN-CHANGE`(5.4절 규칙 6)."""
    if group_cd not in ADMIN_GROUPS:
        return
    actor = actor_name or ctxmod.current().actor_label or "시스템"
    nt_put("SY-ADMIN-CHANGE", group_members("AUDIT", session=s), {"ref_table": "sy_role_group_member"},
           {"actor_name": actor, "change": change, "target_label": target_label}, dedup_key=None, session=s)


# ---------------------------------------------------------------- 동기화 본체


class _Sync:
    def __init__(self, s: Session, *, send_mail: bool):
        self.s = s
        self.send_mail = send_mail
        self.today = clock.today()
        self.now = clock.now()
        self.processed = 0
        self.skipped = 0
        self.errors: list[dict] = []
        self.warnings: list[str] = []

    # ---- 공통
    def err(self, kind: str, key: str | None, message: str) -> None:
        self.errors.append({"key": key, "kind": kind, "message": message})

    def warn(self, message: str) -> None:
        if message not in self.warnings:
            self.warnings.append(message)

    def each(self, kind: str, rows: list, key_name: str, fn) -> None:
        """행마다 세이브포인트 안에서 `fn(row, key)`를 부른다. `_RowError`·그 밖의 예외는 그 행만 오류로 돌린다."""
        for row in rows or []:
            if not isinstance(row, dict):
                self.err(kind, None, "행이 객체가 아닙니다.")
                continue
            key = _str(row.get(key_name))
            try:
                if not key:
                    raise _RowError(f"{_KEY_LABEL[kind]}가 없습니다.")
                with self.s.begin_nested():
                    fn(row, key)
            except _RowError as e:
                codes.invalidate()
                self.err(kind, key, str(e))
            except Exception as e:  # 한 행의 뜻밖의 오류가 나머지 행을 막지 않게 한다
                codes.invalidate()
                self.err(kind, key, f"반영하지 못했습니다({type(e).__name__}: {str(e)[:150]})")

    # ---- 사업부
    def _bu(self, cd: str) -> SyBizUnit | None:
        return self.s.scalars(select(SyBizUnit).where(SyBizUnit.biz_unit_cd == cd)).first()

    def _next_sort(self, model, col) -> int:
        return int(self.s.scalar(select(func.coalesce(func.max(col), 0)).select_from(model)) or 0) + 1

    def biz_units(self, rows: list) -> None:
        def one(row: dict, cd: str) -> None:
            bu = self._bu(cd)
            at = _parse_at(row.get("changed_at"))
            name = _str(row.get("biz_unit_name"))
            if bu is None:
                bu = SyBizUnit(biz_unit_cd=cd, biz_unit_name=name or cd, use_yn=_bool(row.get("use_yn")),
                               sort_no=self._next_sort(SyBizUnit, SyBizUnit.biz_unit_seq), sync_changed_at=at)
                self.s.add(bu)
            else:
                if _stale(bu.sync_changed_at, at):
                    self.skipped += 1
                    return
                if name:
                    bu.biz_unit_name = name
                bu.use_yn = _bool(row.get("use_yn"), bu.use_yn)
                bu.sync_changed_at = at or bu.sync_changed_at
            self.s.flush()
            self.processed += 1

        self.each("biz_unit", rows, "biz_unit_cd", one)

    def _ensure_bu(self, cd: str) -> SyBizUnit:
        """부서가 가리키는 사업단위가 없으면 이름을 코드로 채워 만든다(경고 "사업부 이름 미수신")."""
        bu = self._bu(cd)
        if bu is None:
            bu = SyBizUnit(biz_unit_cd=cd, biz_unit_name=cd, use_yn=True,
                           sort_no=self._next_sort(SyBizUnit, SyBizUnit.biz_unit_seq))
            self.s.add(bu)
            self.s.flush()
            self.warn(f"사업부 이름 미수신: {cd}")
        return bu

    # ---- 부서
    def _dept(self, cd: str) -> SyDept | None:
        return self.s.scalars(select(SyDept).where(SyDept.dept_cd == cd)).first()

    def depts(self, rows: list) -> None:
        rows = rows or []
        bad: set[str] = set()

        # 1번째: 없는 부서를 먼저 만든다(상위는 잇지 않는다)
        def first(row: dict, cd: str) -> None:
            if self._dept(cd) is not None:
                return
            name, bu_cd = _str(row.get("dept_name")), _str(row.get("biz_unit_cd"))
            if not name:
                raise _RowError("부서명이 없습니다.")
            if not bu_cd:
                raise _RowError("사업단위코드가 없습니다.")
            bu = self._ensure_bu(bu_cd)
            use = _bool(row.get("use_yn"))
            self.s.add(SyDept(dept_cd=cd, dept_name=name, biz_unit_seq=bu.biz_unit_seq, use_yn=use,
                              closed_on=None if use else self.today,
                              sort_no=self._next_sort(SyDept, SyDept.dept_seq)))
            self.s.flush()

        n_err = len(self.errors)
        self.each("dept", rows, "dept_cd", first)
        for e in self.errors[n_err:]:
            if e["key"]:
                bad.add(e["key"])

        # 2번째: 값을 덮어쓰고 상위를 잇고 이력을 남긴다
        def second(row: dict, cd: str) -> None:
            if cd in bad:
                return
            d = self._dept(cd)
            if d is None:
                return
            at = _parse_at(row.get("changed_at"))
            is_new = d.sync_changed_at is None and not self.s.scalars(
                select(SyDeptHist.dept_hist_seq).where(SyDeptHist.dept_seq == d.dept_seq).limit(1)).first()
            if not is_new and _stale(d.sync_changed_at, at):
                self.skipped += 1
                return
            before = (d.dept_name, d.up_dept_seq, d.biz_unit_seq, bool(d.use_yn))
            name, bu_cd = _str(row.get("dept_name")), _str(row.get("biz_unit_cd"))
            if name:
                d.dept_name = name
            if bu_cd:
                d.biz_unit_seq = self._ensure_bu(bu_cd).biz_unit_seq
            use = _bool(row.get("use_yn"), bool(d.use_yn))
            if bool(d.use_yn) and not use:
                d.closed_on = self.today
            elif use:
                d.closed_on = None
            elif d.closed_on is None:
                d.closed_on = self.today
            d.use_yn = use
            if "up_dept_cd" in row:
                up_cd = _str(row.get("up_dept_cd"))
                d.up_dept_seq = self._resolve_up(d, up_cd)
            d.sync_changed_at = at or d.sync_changed_at
            self.s.flush()
            after = (d.dept_name, d.up_dept_seq, d.biz_unit_seq, bool(d.use_yn))
            if is_new or before != after:
                self._dept_hist(d)
            self.processed += 1

        self.each("dept", rows, "dept_cd", second)

    def _resolve_up(self, d: SyDept, up_cd: str | None) -> int | None:
        if up_cd is None:
            return None
        up = self._dept(up_cd)
        if up is None:
            self.warn(f"상위부서코드 {up_cd}를 찾지 못해 {d.dept_cd}의 상위를 비웠습니다.")
            return None
        seen, cur = set(), up
        while cur is not None and cur.dept_seq not in seen:  # 상위가 자기 자신으로 돌아오는 고리
            if cur.dept_seq == d.dept_seq:
                self.warn(f"상위부서코드 {up_cd}가 {d.dept_cd}와 고리를 이루어 {d.dept_cd}의 상위를 비웠습니다.")
                return None
            seen.add(cur.dept_seq)
            cur = self.s.get(SyDept, cur.up_dept_seq) if cur.up_dept_seq else None
        return up.dept_seq

    def _dept_hist(self, d: SyDept) -> None:
        """부서 이력의 열린 줄을 어제로 닫고 오늘부터 새 줄을 연다(같은 날 또 바뀌면 그 줄을 고친다). 첫 줄은 `FIRST_DAY`부터."""
        vals = dict(dept_name=d.dept_name, up_dept_seq=d.up_dept_seq, biz_unit_seq=d.biz_unit_seq, use_yn=bool(d.use_yn),
                    cause="동기화")
        open_ = self.s.scalars(select(SyDeptHist).where(SyDeptHist.dept_seq == d.dept_seq, SyDeptHist.valid_to == OPEN_END)
                               .order_by(SyDeptHist.valid_from.desc()).limit(1)).first()
        if open_ is None:
            any_hist = self.s.scalars(select(SyDeptHist.dept_hist_seq).where(SyDeptHist.dept_seq == d.dept_seq).limit(1)).first()
            self.s.add(SyDeptHist(dept_seq=d.dept_seq, valid_from=self.today if any_hist else FIRST_DAY, valid_to=OPEN_END, **vals))
        elif open_.valid_from >= self.today:
            for k, v in vals.items():
                setattr(open_, k, v)
        else:
            open_.valid_to = self.today - timedelta(days=1)
            self.s.flush()
            self.s.add(SyDeptHist(dept_seq=d.dept_seq, valid_from=self.today, valid_to=OPEN_END, **vals))
        self.s.flush()

    # ---- 코드 (직급·직책)
    def _minor(self, major: str, cv: Any) -> str | None:
        """ERP 코드값(`{"code", "name"}`) → PMS 소분류 코드. 처음 보는 코드는 소분류로 더한다(`ext_cd` = ERP 코드)."""
        if not isinstance(cv, dict) or not (_str(cv.get("code")) or _str(cv.get("name"))):
            return None
        ext, name = _str(cv.get("code")), _str(cv.get("name"))
        q = select(SyCode).where(SyCode.major_cd == major)
        row = self.s.scalars(q.where(SyCode.ext_cd == ext)).first() if ext else None
        if row is None and name:
            row = self.s.scalars(q.where(SyCode.code_name == name)).first()
            if row is not None and ext and not row.ext_cd:
                row.ext_cd = ext
        if row is None:
            if not name:
                return None
            last = self.s.scalar(select(func.max(SyCode.code_cd)).where(SyCode.major_cd == major))
            nxt = int(last[4:]) + 1 if last else 1
            row = SyCode(code_cd=f"{major}{nxt:03d}", major_cd=major, code_name=name, ext_cd=ext, use_yn=True,
                         sort_no=int(self.s.scalar(select(func.count()).select_from(SyCode).where(SyCode.major_cd == major)) or 0) + 1)
            self.s.add(row)
            self.s.flush()
            codes.invalidate()
        return row.code_cd

    # ---- 사원
    def emps(self, rows: list, kind: str) -> None:
        self.each("emp", rows, "emp_no", self._emp)
        if kind == "full":
            # ERP는 전체 동기화도 한 요청에 한 행씩 보낸다(묶음의 끝 표시도 없다). 요청 하나만 보고 "전체 목록에 없는 사용자"를 판정하면 사원 수만큼
            # 거짓 경고가 난다. 그래서 여기서는 실려 온 사용자에 시각만 적고, 빠진 사용자는 묶음이 지난 뒤 `SY.SYNC.CHECK`가 한 번 알린다(7.6절).
            for r in rows or []:
                no = _str(r.get("emp_no")) if isinstance(r, dict) else None
                u = self._user(no) if no else None
                if u is not None:
                    u.full_seen_at = self.now
            self.s.flush()

    def _user(self, no: str) -> SyUser | None:
        return self.s.scalars(select(SyUser).where(SyUser.emp_no == no)).first()

    def _emp(self, row: dict, no: str) -> None:
        if row.get("deleted"):
            return self._emp_deleted(no, _parse_at(row.get("changed_at")))
        s = self.s
        name = _str(row.get("emp_name"))
        if not name:
            raise _RowError("성명이 없습니다.")
        ws_name, et_name = _cv_name(row.get("work_status")), _cv_name(row.get("employ_type"))
        ws = code_or_none("1001", WORK_STATUS.get(ws_name or ""), session=s)
        if ws is None:
            raise _RowError(f"재직구분 '{ws_name}'을(를) 알 수 없습니다(재직·휴직·퇴직).")
        et = code_or_none("1002", EMPLOY_TYPE.get(et_name or ""), session=s)
        if et is None:
            raise _RowError(f"고용형태 '{et_name}'을(를) 알 수 없습니다(정규직·기간제·소속외근로자).")
        at = _parse_at(row.get("changed_at"))
        u = self._user(no)
        if u is not None and _stale(u.sync_changed_at, at):
            self.skipped += 1
            return
        dept_cd = _str(row.get("dept_cd"))
        dept = self._dept(dept_cd) if dept_cd else None
        if dept is None:
            self.warn(f"부서 미확인: 사번 {no}의 부서코드 {dept_cd or '(없음)'}를 찾지 못해 부서를 비웠습니다.")
        grade, duty = self._minor("1003", row.get("grade")), self._minor("1004", row.get("duty"))
        email = _str(row.get("email"))
        if not email:
            self.warn(f"이메일 없음: 사번 {no}. 알림 메일이 가지 않습니다.")
        partner = et_name == "소속외근로자"
        kind_cd = code("1005", "협력업체" if partner else "내부", session=s)
        partner_name = _str(row.get("cust_name")) if partner else None
        new_state = (dept.dept_seq if dept else None, grade, duty, ws, et)
        if u is None:
            self._create_user(no, name, email, kind_cd, partner_name, new_state, at)
        else:
            self._update_user(u, name, email, kind_cd, partner_name, new_state, at)
        self.processed += 1

    # 새 사용자
    def _create_user(self, no: str, name: str, email: str | None, kind_cd: str, partner_name: str | None, st: tuple,
                     at: datetime | None) -> None:
        s = self.s
        dept_seq, grade, duty, ws, et = st
        status = code_name(ws)
        active = status == "재직"
        u = SyUser(login_id=no, emp_no=no, user_name=name, email=email, dept_seq=dept_seq, grade_cd=grade, duty_cd=duty,
                   emp_status_cd=ws, emp_type_cd=et, user_kind_cd=kind_cd, partner_name=partner_name,
                   acct_status_cd=code("1006", "사용" if active else "중지", session=s),
                   stop_reason_cd=None if active else code("1016", status, session=s),
                   pw_hash=None, pw_type_cd=code("1007", "임시", session=s), pw_changed_at=None, fail_count=0, mfa_tries=0,
                   role_review_yn=False, retired_on=self.today if status == "퇴직" else None, is_deleted=False,
                   sync_changed_at=at)
        s.add(u)
        s.flush()
        self._user_hist(u, "최초")
        audit("계정생성", "sy_user", u.user_seq, no,
              None, {"login_id": no, "user_kind": code_name(kind_cd), "acct_status": code_name(u.acct_status_cd)},
              f"ERP 동기화({status})", session=s)
        if active:
            self._add_default_groups(u)
            if self.send_mail:
                send_temp_password(s, u, "SY-ACCOUNT-NEW")

    def _add_default_groups(self, u: SyUser) -> None:
        key = "01.user.partner_group" if code_name(u.user_kind_cd) == "협력업체" else "01.user.default_group"
        for gcd in config_list(key, session=self.s):
            g = self.s.scalars(select(SyRoleGroup).where(SyRoleGroup.group_cd == gcd)).first()
            if g is None:
                self.warn(f"기본 권한그룹 {gcd}가 없어 사번 {u.emp_no}에게 넣지 못했습니다.")
                continue
            if self.s.get(SyRoleGroupMember, (g.group_seq, u.user_seq)) is None:
                self.s.add(SyRoleGroupMember(group_seq=g.group_seq, user_seq=u.user_seq, auto_yn=True))
                self.s.flush()
                audit("권한그룹구성원변경", "sy_role_group_member", u.user_seq, f"{u.login_id} / {gcd}", None,
                      {"group": gcd, "action": "추가", "auto": True}, "계정 생성 기본 그룹", session=self.s)
                notify_admin_change(self.s, gcd, f"{gcd} 그룹 구성원", f"{u.user_name}({u.login_id}) 추가")

    # 소속 이력 (6.2절 `sy_user_hist`)
    def _user_hist(self, u: SyUser, cause: str) -> None:
        vals = dict(dept_seq=u.dept_seq, grade_cd=u.grade_cd, duty_cd=u.duty_cd, emp_status_cd=u.emp_status_cd,
                    emp_type_cd=u.emp_type_cd, cause=cause)
        open_ = self.s.scalars(select(SyUserHist).where(SyUserHist.user_seq == u.user_seq, SyUserHist.valid_to == OPEN_END)
                               .order_by(SyUserHist.valid_from.desc()).limit(1)).first()
        if open_ is None:
            any_hist = self.s.scalars(select(SyUserHist.user_hist_seq).where(SyUserHist.user_seq == u.user_seq).limit(1)).first()
            self.s.add(SyUserHist(user_seq=u.user_seq, valid_from=self.today if any_hist else FIRST_DAY, valid_to=OPEN_END, **vals))
        elif open_.valid_from >= self.today:
            for k, v in vals.items():
                setattr(open_, k, v)
        else:
            open_.valid_to = self.today - timedelta(days=1)
            self.s.flush()
            self.s.add(SyUserHist(user_seq=u.user_seq, valid_from=self.today, valid_to=OPEN_END, **vals))
        self.s.flush()

    # 있는 사용자
    def _update_user(self, u: SyUser, name: str, email: str | None, kind_cd: str, partner_name: str | None, st: tuple,
                     at: datetime | None) -> None:
        s = self.s
        dept_seq, grade, duty, ws, et = st
        old = (u.dept_seq, u.grade_cd, u.duty_cd, u.emp_status_cd, u.emp_type_cd)
        old_status = code_name(u.emp_status_cd)
        new_status = code_name(ws)
        u.user_name, u.email, u.user_kind_cd, u.partner_name = name, email, kind_cd, partner_name
        u.dept_seq, u.grade_cd, u.duty_cd, u.emp_status_cd, u.emp_type_cd = dept_seq, grade, duty, ws, et
        u.sync_changed_at = at or u.sync_changed_at
        revived = bool(u.is_deleted)
        if revived:
            u.is_deleted = False
        s.flush()
        if old != st:
            self._user_hist(u, "동기화")
            if old[0] is not None and dept_seq is not None and old[0] != dept_seq:
                u.role_review_yn = True  # 부서가 바뀌었다: 권한 검토 표시(그룹은 자동으로 바꾸지 않는다)
        if old_status != new_status or revived:
            self._status_changed(u, old_status, new_status, revived)

    def _status_changed(self, u: SyUser, old: str | None, new: str | None, revived: bool) -> None:
        s = self.s
        if new == "퇴직":
            self._stop(u, "퇴직")
            u.retired_on = self.today
            self._leave_groups(u)
            self._pm_gone(u, "퇴직")
        elif new == "휴직":
            if code_name(u.acct_status_cd) != "중지" or code_name(u.stop_reason_cd) == "퇴직":
                self._stop(u, "휴직")
            self._pm_gone(u, "휴직")
        elif new == "재직":
            was_retired = old == "퇴직" or revived
            reason = code_name(u.stop_reason_cd)
            stopped_by_sync = code_name(u.acct_status_cd) == "중지" and (reason in ("휴직", "퇴직") or (revived and reason is None))
            if stopped_by_sync:
                before = {"acct_status": "중지", "stop_reason": code_name(u.stop_reason_cd)}
                u.acct_status_cd = code("1006", "사용", session=s)
                u.stop_reason_cd, u.stop_note, u.fail_count = None, None, 0
                u.retired_on = None
                s.flush()
                audit("계정상태변경", "sy_user", u.user_seq, u.login_id, before, {"acct_status": "사용"},
                      f"ERP 동기화({old}→재직)", session=s)
                if was_retired:
                    self._add_default_groups(u)  # 재입사: 퇴직 때 해제한 기본 그룹을 다시 준다
                if not u.pw_hash or was_retired:
                    if self.send_mail:
                        send_temp_password(s, u, "SY-ACCOUNT-NEW")

    def _stop(self, u: SyUser, reason: str) -> None:
        before = {"acct_status": code_name(u.acct_status_cd), "stop_reason": code_name(u.stop_reason_cd)}
        u.acct_status_cd = code("1006", "중지", session=self.s)
        u.stop_reason_cd = code("1016", reason, session=self.s)
        u.stop_note = None
        self.s.flush()
        end_sessions(u.user_seq, "계정중지", session=self.s)
        audit("계정상태변경", "sy_user", u.user_seq, u.login_id, before, {"acct_status": "중지", "stop_reason": reason},
              f"ERP 동기화({reason})", session=self.s)

    def _leave_groups(self, u: SyUser) -> None:
        """퇴직: 모든 권한그룹 구성원 해제(감사 기록 남김)."""
        rows = self.s.execute(select(SyRoleGroupMember, SyRoleGroup.group_cd).join(
            SyRoleGroup, SyRoleGroup.group_seq == SyRoleGroupMember.group_seq).where(SyRoleGroupMember.user_seq == u.user_seq)).all()
        for m, gcd in rows:
            self.s.delete(m)
            self.s.flush()
            audit("권한그룹구성원변경", "sy_role_group_member", u.user_seq, f"{u.login_id} / {gcd}", {"group": gcd},
                  {"group": gcd, "action": "해제"}, "퇴직으로 해제", session=self.s)
            notify_admin_change(self.s, gcd, f"{gcd} 그룹 구성원", f"{u.user_name}({u.login_id}) 해제(퇴직)")

    def _pm_gone(self, u: SyUser, reason: str) -> None:
        """퇴직·휴직자가 PM인 진행 중 프로젝트가 있으면 PMO와 PMO 그룹에게 즉시 `SY-PM-GONE`(4.3절). 02 모델은 읽기만 한다."""
        try:
            from pms.modules.pj.models import PjProject
        except ModuleNotFoundError:
            return
        s = self.s
        running = code_or_none("2002", "진행", session=s)
        if running is None:
            return
        for p in s.scalars(select(PjProject).where(PjProject.pm_user_seq == u.user_seq, PjProject.mgmt_status_cd == running)):
            recipients = ([p.pmo_user_seq] if p.pmo_user_seq else []) + group_members("PMO", session=s)
            nt_put("SY-PM-GONE", recipients, {"pjt_seq": p.pjt_seq, "ref_table": "pj_project", "ref_seq": p.pjt_seq},
                   {"pjt_no": p.erp_pjt_no, "pjt_name": p.pjt_name, "user_name": u.user_name, "reason": reason,
                    "pjt_seq": p.pjt_seq},
                   dedup_key=f"{p.pjt_seq}:{u.user_seq}:{reason}", session=s)

    # 삭제 (`deleted: true`)
    def _emp_deleted(self, no: str, at: datetime | None) -> None:
        s = self.s
        u = self._user(no)
        if u is None:
            self.warn(f"삭제 대상 사번 {no}는 PMS에 없습니다.")
            self.processed += 1
            return
        if _stale(u.sync_changed_at, at):
            self.skipped += 1
            return
        if _has_records(s, u):
            self.warn(f"사번 {no}는 기록이 있어 삭제하지 않았습니다.")
            self.processed += 1
            return
        before = {"acct_status": code_name(u.acct_status_cd), "is_deleted": False}
        u.is_deleted = True
        u.acct_status_cd = code("1006", "중지", session=s)
        u.sync_changed_at = at or u.sync_changed_at
        s.flush()
        end_sessions(u.user_seq, "계정중지", session=s)
        audit("계정상태변경", "sy_user", u.user_seq, no, before, {"acct_status": "중지", "is_deleted": True}, "ERP 삭제", session=s)
        self.processed += 1


# 기록 여부를 볼 때 건너뛰는 테이블: 사용자 자신·소속 이력·그룹 구성원·세션은 삭제와 함께 정리되는 것이다
_SKIP_TABLES = {"sy_user", "sy_user_hist", "sy_role_group_member", "sy_session"}


def _has_records(s: Session, u: SyUser) -> bool:
    """한 번이라도 로그인했거나, 사용자 키(`user_seq`·`…_user_seq`·`created_by`·`updated_by`)로 남은 다른 기록이 있는가(7.6절 `deleted`)."""
    if u.last_login_at is not None:
        return True
    from ...db import Base

    for t in Base.metadata.sorted_tables:
        if t.name in _SKIP_TABLES:
            continue
        for c in t.columns:
            if c.name == "user_seq" or c.name.endswith("_user_seq") or c.name in ("created_by", "updated_by"):
                if s.scalar(select(func.count()).select_from(t).where(c == u.user_seq)):
                    return True
    return False


# ---------------------------------------------------------------- 공개 처리


def apply_org_sync(s: Session, payload: dict, *, actor_label: str = "연동:erp-to-pms", send_mail: bool = True) -> dict:
    """`{kind: diff|full, biz_units[], depts[], emps[]}`를 반영한다(7.6절). 커밋하지 않는다(부르는 쪽 트랜잭션).

    반환 `{processed, skipped, errors: [{key, kind, message}], warnings: [문장]}`. 일부 행이 틀려도 나머지는 반영한다.
    """
    if not isinstance(payload, dict):
        return {"processed": 0, "skipped": 0, "errors": [{"key": None, "kind": "payload", "message": "본문이 객체가 아닙니다."}],
                "warnings": []}
    kind = str(payload.get("kind") or "diff")
    sync = _Sync(s, send_mail=send_mail)
    if kind not in ("diff", "full"):
        sync.err("payload", None, f"kind는 diff나 full입니다: {kind}")
        kind = "diff"
    with ctxmod.use(actor_kind="if", actor_label=actor_label):
        sync.biz_units(payload.get("biz_units") or [])
        sync.depts(payload.get("depts") or [])
        sync.emps(payload.get("emps") or [], kind)
    codes.invalidate()
    return {"processed": sync.processed, "skipped": sync.skipped, "errors": sync.errors, "warnings": sync.warnings}


# ---------------------------------------------------------------- 일일 규칙의 대상 추출 (4.3절)


@nt_extractor("SY-ROLE-REVIEW")
def sy_role_review_targets(base_date: date) -> list[tuple]:
    """`role_review_yn`이 켜진 사용자마다 한 건 → 시스템 관리자 그룹(권한 검토 완료로 꺼질 때까지 매일)."""
    with _read() as s:
        admins = group_members("SYSADMIN", session=s)
        out = []
        for u in s.scalars(select(SyUser).where(SyUser.role_review_yn == True, SyUser.is_deleted == False,  # noqa: E712
                                                SyUser.acct_status_cd == code("1006", "사용", session=s)).order_by(SyUser.user_seq)):
            dept = s.get(SyDept, u.dept_seq) if u.dept_seq else None
            out.append((admins, {"ref_table": "sy_user", "ref_seq": u.user_seq},
                        {"user_name": u.user_name, "dept_name": dept.dept_name if dept else "(부서 미확인)", "user_seq": u.user_seq},
                        f"user:{u.user_seq}", None, None))
        return out


@nt_extractor("SY-OWNER-GONE")
def sy_owner_gone_targets(base_date: date) -> list[tuple]:
    """퇴사·휴직자가 담당(02 `wb_task_assign`)인 미완료(03 `wk_task_state`가 완료가 아님, 판정 전이면 미완료) 말단 작업을
    (프로젝트, 사람)별로 모아 그 프로젝트 PM에게(PM이 그 사람이면 PMO, 둘 다 없으면 PMO 그룹). 종료된 프로젝트는 뺀다."""
    try:
        from pms.modules.pj.models import PjProject, WbTask, WbTaskAssign
        from pms.modules.wk.models import WkTaskState
    except ModuleNotFoundError:
        return []
    with _read() as s:
        done = code_or_none("3010", "완료", session=s)
        ended = code_or_none("2002", "종료", session=s)
        gone = [code("1001", "휴직", session=s), code("1001", "퇴직", session=s)]
        q = (select(WbTask.pjt_seq, SyUser.user_seq, func.count(WbTask.task_seq))
             .join(WbTaskAssign, WbTaskAssign.task_seq == WbTask.task_seq)
             .join(SyUser, SyUser.user_seq == WbTaskAssign.user_seq)
             .outerjoin(WkTaskState, WkTaskState.task_seq == WbTask.task_seq)
             .where(SyUser.emp_status_cd.in_(gone), SyUser.is_deleted == False, WbTask.is_leaf == True)  # noqa: E712
             .group_by(WbTask.pjt_seq, SyUser.user_seq).order_by(WbTask.pjt_seq, SyUser.user_seq))
        if done is not None:
            q = q.where((WkTaskState.status_cd.is_(None)) | (WkTaskState.status_cd != done))
        out = []
        for pjt_seq, user_seq, n in s.execute(q).all():
            p = s.get(PjProject, pjt_seq)
            if p is None or (ended is not None and p.mgmt_status_cd == ended):
                continue
            u = s.get(SyUser, user_seq)
            recipients = [p.pm_user_seq] if p.pm_user_seq and p.pm_user_seq != user_seq else []
            if not recipients:
                recipients = [p.pmo_user_seq] if p.pmo_user_seq else group_members("PMO", session=s)
            out.append((recipients, {"pjt_seq": pjt_seq, "ref_table": "sy_user", "ref_seq": user_seq},
                        {"pjt_no": p.erp_pjt_no, "pjt_name": p.pjt_name, "user_name": u.user_name, "task_count": n, "pjt_seq": pjt_seq},
                        f"{pjt_seq}:{user_seq}", None, None))
        return out


__all__ = ["apply_org_sync", "send_temp_password", "new_temp_password", "notify_admin_change", "WORK_STATUS", "EMPLOY_TYPE"]
