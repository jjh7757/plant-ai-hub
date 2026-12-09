"""01-24 감사기록조회 (그룹웨어 01 5.24절, 7.16절, 8.1·8.5절) — 조회 화면. 탭 열 가운데 [로그인]·[프로그램 사용]·[계정 변경]·[권한 변경]·[데이터 변경]·
[결재 처리]·[문서 열람]·[문서 인쇄]·[첨부 열람]·[연동 계정·인증키].

- **기록은 읽기만 한다.** 고치거나 지우는 버튼·주소가 없다(저장·삭제는 `Screen` 기본의 403). 지우는 것은 `SY.LOG.PURGE`뿐이다(7.16절).
- 탭마다 조회조건이 따로다(조회조건 `tab`). 화면 틀은 탭 이름을 보내지 않으므로 **그 탭의 기간(부터·까지)이 들어온 탭만 조회한다**(02-04 비교 판과 같은 방식).
  기간이 하나도 없으면 422, 한쪽만 있어도 422(5.24절 `일자★`).
- 여는 사람: `AUDIT`는 모든 탭, `SYSADMIN`은 [결재 처리]·[문서 열람]·[문서 인쇄] 탭 밖(8.1·8.5절. 시스템관리자는 결재 문서 제목도 보지 못한다).
  그 세 탭의 기간을 넣으면 `AUDIT`가 아닌 사람은 403이다(서버가 거절. 이 화면 권한은 `SYSADMIN`에게 읽기만 seed로 주어져 있다).
- 엑셀은 `AUDIT`만, 기능권한 `SY.AUDIT.EXPORT`가 있어야 한다(8.2절). 이 화면을 열고 조회·엑셀한 것도 `@screen`이 프로그램 사용 기록에 남긴다.
- [결재 처리]·[문서 열람]·[문서 인쇄]는 03의 `ap_action_log_search`·`ap_view_log_search`·`ap_print_log_search`로 읽는다(03 9.2절).
  01이 03을 위로 import하지 않으려고 함수 안에서 늦게 부른다. 제목은 등급 `통제기술`에 자격이 없으면 `***`(5.24절 규칙 3, 03이 `viewer_user_seq`로 가린다).
  문서 본문과 첨부 내용은 열지 않는다(규칙 4).
"""

from __future__ import annotations

import json
from datetime import date, datetime, time, timedelta

from sqlalchemy import and_, or_, select

from plant_common.codes import code_name
from plant_common.errors import Forbidden, Invalid
from plant_common.screen import F, Screen, ScreenContext, Sheet, Tab, screen

from ...ifm.models import IfAccount, IfKeyHistory
from ...og.models import OgDept, OgEmp
from ..models import (
    SyAccountChangeLog, SyAttachFile, SyAttachGroup, SyAttachViewLog, SyAuthChangeLog, SyDataChangeLog, SyFunc, SyLoginLog, SyProcMenu,
    SyProgram, SyProgUseLog, SyUser, SyUserGroup,
)
from ..services import has_func, in_group

LIMIT = 2000
AUDIT_ONLY = ("t_action", "t_view", "t_print")  # 5.24절 규칙 2: 결재 문서가 얽힌 탭은 보안감사만


# ---------------------------------------------------------------- 열 (5.24절 표)

LOGIN_COLS = [
    F("log_seq", "기록", "int", hidden=True),
    F("login_at", "로그인일시", "datetime", readonly=True, width=150),
    F("input_user_id", "입력한 사용자ID", readonly=True, width=110),
    F("user_nm", "사용자", readonly=True, width=90),
    F("dept_nm", "부서", readonly=True, width=110),
    F("client_ip", "접속 IP", readonly=True, width=110),
    F("result", "결과", "code", major="1503", readonly=True, width=90),
    F("mfa_method", "2단계인증수단", "code", major="1505", readonly=True, width=90),
    F("logout_at", "로그아웃일시", "datetime", readonly=True, width=150),
    F("logout_kind", "로그아웃구분", "code", major="1504", readonly=True, width=90),
]
PROG_COLS = [
    F("log_seq", "기록", "int", hidden=True),
    F("used_at", "일시", "datetime", readonly=True, width=150),
    F("user_nm", "사용자", readonly=True, width=90),
    F("program_id", "화면ID", readonly=True, width=70),
    F("program_name", "화면명", readonly=True, width=140),
    F("action", "동작", "code", major="1511", readonly=True, width=60),
    F("row_count", "건수", "int", readonly=True, width=60),
    F("params_summary", "조회조건 요약", readonly=True, width=260),
    F("client_ip", "접속 IP", readonly=True, width=110),
]
ACCT_COLS = [
    F("log_seq", "기록", "int", hidden=True),
    F("work_at", "작업일시", "datetime", readonly=True, width=150),
    F("actor_nm", "작업자", readonly=True, width=90),
    F("actor_id", "작업자ID", readonly=True, width=90),
    F("work_kind", "처리유형", "code", major="1506", readonly=True, width=90),
    F("target_kind", "대상 종류", readonly=True, width=70),
    F("target_nm", "대상", readonly=True, width=150),
    F("program_name", "작업 화면", readonly=True, width=130),
    F("client_ip", "접속 IP", readonly=True, width=110),
    F("detail", "변경 내용", readonly=True, width=320),
]
AUTH_COLS = [
    F("log_seq", "기록", "int", hidden=True),
    F("work_at", "작업일시", "datetime", readonly=True, width=150),
    F("actor_nm", "작업자", readonly=True, width=90),
    F("work_kind", "처리유형", readonly=True, width=60),
    F("auth_set_kind", "권한설정유형", "code", major="1507", readonly=True, width=90),
    F("group_nm", "그룹", readonly=True, width=100),
    F("target_nm", "대상 사원", readonly=True, width=100),
    F("scope", "묶음·화면·기능·등급", readonly=True, width=200),
    F("can_rw", "읽고쓰기", "check", readonly=True, width=70),
    F("can_read", "읽기", "check", readonly=True, width=50),
    F("can_excel", "엑셀", "check", readonly=True, width=50),
    F("can_print", "출력", "check", readonly=True, width=50),
    F("detail", "변경 내용", readonly=True, width=320),
]
DATA_COLS = [
    F("log_seq", "기록", "int", hidden=True),
    F("created_at", "일시", "datetime", readonly=True, width=150),
    F("actor", "처리자", readonly=True, width=110),
    F("table_name", "테이블", readonly=True, width=130),
    F("row_key", "행 키", readonly=True, width=120),
    F("work_kind", "작업", readonly=True, width=80),
    F("changes", "변경 내용(항목·전·후)", readonly=True, width=380),
]
ACTION_COLS = [
    F("acted_at", "처리일시", "datetime", readonly=True, width=150),
    F("doc_id", "결재 문서 ID", readonly=True, width=140),
    F("form_name", "양식", readonly=True, width=120),
    F("sec_grade", "등급", readonly=True, width=60),
    F("title", "제목", readonly=True, width=240),
    F("action", "처리", readonly=True, width=80),
    F("actor_label", "처리자", readonly=True, width=120),
    F("acting_yn", "대결", "check", readonly=True, width=50),
    F("orig_label", "원 결재자", readonly=True, width=100),
    F("client_ip", "접속 IP", readonly=True, width=110),
]
VIEW_COLS = [
    F("viewed_at", "열람일시", "datetime", readonly=True, width=150),
    F("doc_id", "결재 문서 ID", readonly=True, width=140),
    F("form_name", "양식", readonly=True, width=120),
    F("sec_grade", "등급", readonly=True, width=60),
    F("title", "제목", readonly=True, width=240),
    F("viewer_label", "열람자", readonly=True, width=120),
    F("path", "경로", readonly=True, width=90),
    F("result", "결과", readonly=True, width=60),
    F("deny_reason", "거부 사유", readonly=True, width=160),
    F("client_ip", "접속 IP", readonly=True, width=110),
]
PRINT_COLS = [  # 제목 열이 없다(03 `ap_print_log_search`의 출력에 제목이 없다)
    F("printed_at", "인쇄일시", "datetime", readonly=True, width=150),
    F("doc_id", "결재 문서 ID", readonly=True, width=140),
    F("form_name", "양식", readonly=True, width=120),
    F("sec_grade", "등급", readonly=True, width=60),
    F("emp_label", "사람", readonly=True, width=120),
    F("watermark_yn", "워터마크", "check", readonly=True, width=70),
    F("seal_use_no", "직인 사용번호", readonly=True, width=120),
    F("pages", "쪽 수", "int", readonly=True, width=60),
    F("result", "결과", readonly=True, width=60),
    F("deny_reason", "거부 사유", readonly=True, width=160),
    F("client_ip", "접속 IP", readonly=True, width=110),
]
ATTACH_COLS = [
    F("view_seq", "기록", "int", hidden=True),
    F("viewed_at", "일시", "datetime", readonly=True, width=150),
    F("user_nm", "사용자", readonly=True, width=90),
    F("attach_group_seq", "첨부묶음", "int", readonly=True, width=80),
    F("file_name", "파일명", readonly=True, width=240),
    F("sec_grade", "등급", "code", major="1508", readonly=True, width=60),
    F("src", "원천(문서)", readonly=True, width=170),
    F("result", "결과", "code", major="1513", readonly=True, width=80),
    F("deny_reason", "사유", readonly=True, width=180),
    F("client_ip", "접속 IP", readonly=True, width=110),
]
KEY_COLS = [  # if_key_history의 열(5.19절 [키 이력])
    F("hist_seq", "이력", "int", hidden=True),
    F("op_at", "일시", "datetime", readonly=True, width=150),
    F("account_id", "연동 계정", readonly=True, width=110),
    F("op_kind", "조작", "code", major="1530", readonly=True, width=70),
    F("key_hint", "끝 4자리", readonly=True, width=70),
    F("op_by_nm", "한 사람", readonly=True, width=100),
    F("client_ip", "접속 IP", readonly=True, width=110),
    F("reason", "사유", readonly=True, width=260),
    F("overlap_min", "겹침(분)", "int", readonly=True, width=70),
]


def _period(prefix: str, label: str, tab: str) -> list[F]:
    return [F(f"{prefix}_from", f"{label}(부터)", "date", tab=tab), F(f"{prefix}_to", f"{label}(까지)", "date", tab=tab)]


# ---------------------------------------------------------------- 도우미


def _range(d_from: date, d_to: date) -> tuple[datetime, datetime]:
    return datetime.combine(d_from, time(0)), datetime.combine(d_to, time(0)) + timedelta(days=1)


class _Who:
    """사용자번호 → 이름·부서. 한 요청 안에서 한 번씩만 읽는다."""

    def __init__(self, s):
        self.s = s
        self.depts = {d.dept_cd: d.dept_name for d in s.scalars(select(OgDept))}
        self._c: dict[int, tuple[str, str, str]] = {}

    def get(self, user_seq: int | None) -> tuple[str, str, str]:
        """(이름, 사용자ID, 부서명). 사원이 없는 계정은 이름 자리에 사용자ID."""
        if user_seq is None:
            return ("시스템", "", "")
        if user_seq not in self._c:
            u = self.s.get(SyUser, user_seq)
            if u is None:
                self._c[user_seq] = (f"(#{user_seq})", "", "")
            else:
                e = self.s.get(OgEmp, u.emp_seq) if u.emp_seq else None
                self._c[user_seq] = (e.emp_name if e else u.user_id, u.user_id, (self.depts.get(e.dept_cd) or e.dept_cd or "") if e else "")
        return self._c[user_seq]

    def name(self, user_seq: int | None) -> str:
        return self.get(user_seq)[0]


def _user_seqs_like(s, text: str) -> list[int]:
    """사용자 칸 조건(사용자ID·사번·이름의 일부)에 맞는 계정."""
    t = text.strip()
    q = (select(SyUser.user_seq).outerjoin(OgEmp, OgEmp.emp_seq == SyUser.emp_seq)
         .where(or_(SyUser.user_id.contains(t), OgEmp.emp_name.contains(t), OgEmp.emp_no.contains(t))))
    return list(s.scalars(q))


def _opt_text(v) -> str | None:
    v = (v or "").strip() if isinstance(v, str) else v
    return v or None


def _program_name_map(s, seqs) -> dict[int, tuple[str, str]]:
    seqs = {x for x in seqs if x}
    if not seqs:
        return {}
    return {p.program_seq: (p.program_id, p.program_name) for p in s.scalars(select(SyProgram).where(SyProgram.program_seq.in_(seqs)))}


@screen("01-24")
class AuditScreen(Screen):
    module = "sy"
    name = "감사기록조회"
    kind = "조회"
    buttons = ["query", "excel"]
    cond = [
        *_period("login", "로그인일자", "t_login"), F("login_user", "사용자", tab="t_login"),
        F("login_result", "결과", "code", major="1503", tab="t_login"), F("login_fail_only", "실패만", "check", tab="t_login"),
        *_period("prog", "사용일자", "t_prog"), F("prog_user", "사용자", tab="t_prog"), F("prog_screen", "화면", tab="t_prog"),
        F("prog_action", "동작", "code", major="1511", tab="t_prog"),
        *_period("acct", "작업일자", "t_acct"), F("acct_kind", "처리유형", "code", major="1506", tab="t_acct"),
        F("acct_target", "대상", tab="t_acct"),
        *_period("auth", "작업일자", "t_auth"), F("auth_group", "그룹", tab="t_auth"),
        F("auth_set_kind", "권한설정유형", "code", major="1507", tab="t_auth"),
        *_period("data", "일자", "t_data"), F("data_table", "테이블", tab="t_data"), F("data_work", "작업", tab="t_data"),
        *_period("action", "처리일자", "t_action"), F("action_actor", "처리자(사번)", tab="t_action"),
        F("action_doc", "결재 문서 ID", tab="t_action"), F("action_kind", "처리", "code", major="3504", tab="t_action"),
        *_period("view", "열람일자", "t_view"), F("view_viewer", "열람자(사번)", tab="t_view"),
        F("view_doc", "결재 문서 ID", tab="t_view"), F("view_result", "결과", "code", major="3507", tab="t_view"),
        *_period("print", "인쇄일자", "t_print"), F("print_emp", "사람(사번)", tab="t_print"), F("print_doc", "결재 문서 ID", tab="t_print"),
        *_period("att", "일자", "t_attach"), F("att_user", "사용자", tab="t_attach"), F("att_group", "첨부묶음", "int", tab="t_attach"),
        F("att_result", "결과", "code", major="1513", tab="t_attach"),
        *_period("key", "일자", "t_key"), F("key_account", "계정", tab="t_key"),
    ]
    tabs = [
        Tab(id="t_login", label="로그인", blocks=["login"]),
        Tab(id="t_prog", label="프로그램 사용", blocks=["prog"]),
        Tab(id="t_acct", label="계정 변경", blocks=["acct"]),
        Tab(id="t_auth", label="권한 변경", blocks=["auth"]),
        Tab(id="t_data", label="데이터 변경", blocks=["data"]),
        Tab(id="t_action", label="결재 처리", blocks=["action"]),
        Tab(id="t_view", label="문서 열람", blocks=["view"]),
        Tab(id="t_print", label="문서 인쇄", blocks=["print"]),
        Tab(id="t_attach", label="첨부 열람", blocks=["attach"]),
        Tab(id="t_key", label="연동 계정·인증키", blocks=["key"]),
    ]
    sheets = [
        Sheet(id=sid, label=lbl, key=[kc], columns=cols, editable=False, row_add=False, row_delete=False)
        for sid, lbl, kc, cols in [
            ("login", "로그인", "log_seq", LOGIN_COLS), ("prog", "프로그램 사용", "log_seq", PROG_COLS),
            ("acct", "계정 변경", "log_seq", ACCT_COLS), ("auth", "권한 변경", "log_seq", AUTH_COLS),
            ("data", "데이터 변경", "log_seq", DATA_COLS), ("action", "결재 처리", "doc_id", ACTION_COLS),
            ("view", "문서 열람", "doc_id", VIEW_COLS), ("print", "문서 인쇄", "doc_id", PRINT_COLS),
            ("attach", "첨부 열람", "view_seq", ATTACH_COLS), ("key", "연동 계정·인증키", "hist_seq", KEY_COLS),
        ]
    ]

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        asked: dict[str, tuple[date, date]] = {}
        for tab, prefix in (("t_login", "login"), ("t_prog", "prog"), ("t_acct", "acct"), ("t_auth", "auth"), ("t_data", "data"),
                            ("t_action", "action"), ("t_view", "view"), ("t_print", "print"), ("t_attach", "att"), ("t_key", "key")):
            a, b = cond.get(f"{prefix}_from"), cond.get(f"{prefix}_to")
            if a is None and b is None:
                continue
            if a is None or b is None:
                raise Invalid("기간의 시작과 끝을 모두 넣으십시오.",
                              [self._err(f"{prefix}_from" if a is None else f"{prefix}_to", "일자는 필수 조회조건입니다(기간의 시작과 끝).")])
            if a > b:
                raise Invalid("기간의 시작이 끝보다 늦습니다.", [self._err(f"{prefix}_from", "기간의 시작이 끝보다 늦습니다.")])
            asked[tab] = (a, b)
        if not asked:
            raise Invalid("조회할 탭의 일자(기간)를 넣으십시오.")
        # 5.24절 규칙 2: 결재 처리·문서 열람·문서 인쇄 탭은 보안감사만 연다(시스템관리자는 결재 문서 제목도 보지 못한다)
        if any(t in AUDIT_ONLY for t in asked) and not in_group(ctx.user, "AUDIT", session=s):
            raise Forbidden("결재 처리·문서 열람·문서 인쇄 기록은 보안감사만 볼 수 있습니다.")
        who = _Who(s)
        out: dict[str, dict] = {}
        for tab, (a, b) in asked.items():
            fn = getattr(self, "_q_" + tab[2:])
            out[tab[2:]] = {"rows": fn(ctx, who, cond, a, b)}
        return {"head": None, "sheets": out}

    @staticmethod
    def _err(field: str, msg: str):
        from plant_common.errors import FieldError

        return FieldError("cond", None, field, msg)

    def excel_rows(self, ctx: ScreenContext, cond: dict) -> dict:
        """엑셀은 `AUDIT`만, 기능권한 `SY.AUDIT.EXPORT`가 있어야 한다(5.24절 규칙 2, 8.2절)."""
        s = ctx.session
        if not in_group(ctx.user, "AUDIT", session=s) or not has_func(ctx.user, "SY.AUDIT.EXPORT", session=s):
            raise Forbidden("감사 기록의 엑셀은 보안감사(기능권한 SY.AUDIT.EXPORT)만 받을 수 있습니다.")
        return self.query(ctx, cond, None)

    # ------------------------------------------------------------ 탭별 조회
    def _q_login(self, ctx, who: _Who, cond, a, b) -> list[dict]:
        s = ctx.session
        lo, hi = _range(a, b)
        q = select(SyLoginLog).where(SyLoginLog.login_at >= lo, SyLoginLog.login_at < hi)
        if _opt_text(cond.get("login_user")):
            t = cond["login_user"].strip()
            seqs = _user_seqs_like(s, t)
            q = q.where(or_(SyLoginLog.input_user_id.contains(t), SyLoginLog.user_seq.in_(seqs) if seqs else False))
        if cond.get("login_result"):
            q = q.where(SyLoginLog.result == cond["login_result"])
        if cond.get("login_fail_only"):
            from plant_common.codes import code

            q = q.where(SyLoginLog.result != code("1503", "성공", session=s))
        rows = []
        for r in s.scalars(q.order_by(SyLoginLog.login_at.desc(), SyLoginLog.log_seq.desc()).limit(LIMIT)):
            nm, _uid, dept = who.get(r.user_seq) if r.user_seq else ("", "", "")
            rows.append({"log_seq": r.log_seq, "login_at": r.login_at, "input_user_id": r.input_user_id, "user_nm": nm, "dept_nm": dept,
                         "client_ip": r.client_ip, "result": r.result, "mfa_method": r.mfa_method, "logout_at": r.logout_at,
                         "logout_kind": r.logout_kind})
        return rows

    def _q_prog(self, ctx, who: _Who, cond, a, b) -> list[dict]:
        s = ctx.session
        lo, hi = _range(a, b)
        q = select(SyProgUseLog).where(SyProgUseLog.used_at >= lo, SyProgUseLog.used_at < hi)
        if _opt_text(cond.get("prog_user")):
            seqs = _user_seqs_like(s, cond["prog_user"])
            q = q.where(SyProgUseLog.user_seq.in_(seqs) if seqs else False)
        if _opt_text(cond.get("prog_screen")):
            t = cond["prog_screen"].strip()
            ps = list(s.scalars(select(SyProgram.program_seq).where(or_(SyProgram.program_id.contains(t), SyProgram.program_name.contains(t)))))
            q = q.where(SyProgUseLog.program_seq.in_(ps) if ps else False)
        if cond.get("prog_action"):
            q = q.where(SyProgUseLog.action == cond["prog_action"])
        logs = list(s.scalars(q.order_by(SyProgUseLog.used_at.desc(), SyProgUseLog.log_seq.desc()).limit(LIMIT)))
        progs = _program_name_map(s, [r.program_seq for r in logs])
        return [{"log_seq": r.log_seq, "used_at": r.used_at, "user_nm": who.name(r.user_seq),
                 "program_id": progs.get(r.program_seq, ("", ""))[0], "program_name": progs.get(r.program_seq, ("", ""))[1],
                 "action": r.action, "row_count": r.row_count, "params_summary": r.params_summary, "client_ip": r.client_ip}
                for r in logs]

    def _target_label(self, s, kind: str, seq: int, who: _Who, accts: dict[int, str]) -> str:
        if kind == "연동계정":
            return accts.get(seq) or f"(#{seq})"
        nm, uid, _ = who.get(seq)
        return f"{nm} ({uid})" if uid and uid != nm else nm

    def _q_acct(self, ctx, who: _Who, cond, a, b) -> list[dict]:
        s = ctx.session
        lo, hi = _range(a, b)
        q = select(SyAccountChangeLog).where(SyAccountChangeLog.work_at >= lo, SyAccountChangeLog.work_at < hi)
        if cond.get("acct_kind"):
            q = q.where(SyAccountChangeLog.work_kind == cond["acct_kind"])
        if _opt_text(cond.get("acct_target")):
            t = cond["acct_target"].strip()
            useqs = _user_seqs_like(s, t)
            aseqs = list(s.scalars(select(IfAccount.acct_seq).where(IfAccount.account_id.contains(t))))
            q = q.where(or_(and_(SyAccountChangeLog.target_kind == "사용자", SyAccountChangeLog.target_seq.in_(useqs)) if useqs else False,
                            and_(SyAccountChangeLog.target_kind == "연동계정", SyAccountChangeLog.target_seq.in_(aseqs)) if aseqs else False))
        logs = list(s.scalars(q.order_by(SyAccountChangeLog.work_at.desc(), SyAccountChangeLog.log_seq.desc()).limit(LIMIT)))
        accts = {x.acct_seq: x.account_id for x in s.scalars(select(IfAccount))}
        progs = _program_name_map(s, [r.program_seq for r in logs])
        rows = []
        for r in logs:
            nm, uid, _ = who.get(r.actor_user_seq)
            rows.append({"log_seq": r.log_seq, "work_at": r.work_at, "actor_nm": nm, "actor_id": uid, "work_kind": r.work_kind,
                         "target_kind": r.target_kind, "target_nm": self._target_label(s, r.target_kind, r.target_seq, who, accts),
                         "program_name": progs.get(r.program_seq, ("", ""))[1], "client_ip": r.client_ip, "detail": r.detail})
        return rows

    def _q_auth(self, ctx, who: _Who, cond, a, b) -> list[dict]:
        s = ctx.session
        lo, hi = _range(a, b)
        q = select(SyAuthChangeLog).where(SyAuthChangeLog.work_at >= lo, SyAuthChangeLog.work_at < hi)
        if _opt_text(cond.get("auth_group")):
            t = cond["auth_group"].strip()
            gs = list(s.scalars(select(SyUserGroup.group_seq).where(or_(SyUserGroup.group_cd.contains(t), SyUserGroup.group_name.contains(t)))))
            q = q.where(SyAuthChangeLog.group_seq.in_(gs) if gs else False)
        if cond.get("auth_set_kind"):
            q = q.where(SyAuthChangeLog.auth_set_kind == cond["auth_set_kind"])
        logs = list(s.scalars(q.order_by(SyAuthChangeLog.work_at.desc(), SyAuthChangeLog.log_seq.desc()).limit(LIMIT)))
        groups = {g.group_seq: g.group_name for g in s.scalars(select(SyUserGroup))}
        menus = {m.proc_menu_seq: m.proc_menu_name for m in s.scalars(select(SyProcMenu))}
        funcs = {f.func_seq: f.func_cd for f in s.scalars(select(SyFunc))}
        progs = _program_name_map(s, [r.program_seq for r in logs])
        emps = {e.emp_seq: e.emp_name for e in s.scalars(select(OgEmp).where(OgEmp.emp_seq.in_({r.target_emp_seq for r in logs if r.target_emp_seq}))) } \
            if any(r.target_emp_seq for r in logs) else {}
        rows = []
        for r in logs:
            bits = [menus.get(r.proc_menu_seq) if r.proc_menu_seq else None,
                    (lambda p: f"{p[0]} {p[1]}" if p else None)(progs.get(r.program_seq)) if r.program_seq else None,
                    funcs.get(r.func_seq) if r.func_seq else None, code_name(r.sec_grade, session=s) if r.sec_grade else None]
            target = who.name(r.target_user_seq) if r.target_user_seq else (emps.get(r.target_emp_seq) if r.target_emp_seq else None)
            rows.append({"log_seq": r.log_seq, "work_at": r.work_at, "actor_nm": who.name(r.actor_user_seq), "work_kind": r.work_kind,
                         "auth_set_kind": r.auth_set_kind, "group_nm": groups.get(r.group_seq) if r.group_seq else None,
                         "target_nm": target, "scope": " / ".join(x for x in bits if x), "can_rw": r.can_rw, "can_read": r.can_read,
                         "can_excel": r.can_excel, "can_print": r.can_print, "detail": r.detail})
        return rows

    def _q_data(self, ctx, who: _Who, cond, a, b) -> list[dict]:
        s = ctx.session
        lo, hi = _range(a, b)
        q = select(SyDataChangeLog).where(SyDataChangeLog.created_at >= lo, SyDataChangeLog.created_at < hi)
        if _opt_text(cond.get("data_table")):
            q = q.where(SyDataChangeLog.table_name.contains(cond["data_table"].strip()))
        if _opt_text(cond.get("data_work")):
            q = q.where(SyDataChangeLog.work_kind.contains(cond["data_work"].strip()))
        rows = []
        for r in s.scalars(q.order_by(SyDataChangeLog.created_at.desc(), SyDataChangeLog.log_seq.desc()).limit(LIMIT)):
            actor = r.actor_label or (who.name(r.actor_user_seq) if r.actor_user_seq else "시스템")
            rows.append({"log_seq": r.log_seq, "created_at": r.created_at, "actor": actor, "table_name": r.table_name,
                         "row_key": r.row_key, "work_kind": r.work_kind, "changes": r.changes})
        return rows

    def _q_attach(self, ctx, who: _Who, cond, a, b) -> list[dict]:
        s = ctx.session
        lo, hi = _range(a, b)
        q = select(SyAttachViewLog).where(SyAttachViewLog.viewed_at >= lo, SyAttachViewLog.viewed_at < hi)
        if _opt_text(cond.get("att_user")):
            seqs = _user_seqs_like(s, cond["att_user"])
            q = q.where(SyAttachViewLog.user_seq.in_(seqs) if seqs else False)
        if cond.get("att_group"):
            q = q.where(SyAttachViewLog.attach_group_seq == int(cond["att_group"]))
        if cond.get("att_result"):
            q = q.where(SyAttachViewLog.result == cond["att_result"])
        logs = list(s.scalars(q.order_by(SyAttachViewLog.viewed_at.desc(), SyAttachViewLog.view_seq.desc()).limit(LIMIT)))
        rows = []
        for r in logs:
            f = s.get(SyAttachFile, (r.attach_group_seq, r.serl))
            g = s.get(SyAttachGroup, r.attach_group_seq)
            src = r.ctx_ref or (f"{g.src_table} {g.src_seq}" if g is not None and g.src_table else None)
            rows.append({"view_seq": r.view_seq, "viewed_at": r.viewed_at, "user_nm": who.name(r.user_seq),
                         "attach_group_seq": r.attach_group_seq, "file_name": f.file_name if f is not None else None,
                         "sec_grade": r.sec_grade, "src": src, "result": r.result, "deny_reason": r.deny_reason,
                         "client_ip": r.client_ip})
        return rows

    def _q_key(self, ctx, who: _Who, cond, a, b) -> list[dict]:
        s = ctx.session
        lo, hi = _range(a, b)
        q = select(IfKeyHistory, IfAccount.account_id).join(IfAccount, IfAccount.acct_seq == IfKeyHistory.acct_seq) \
            .where(IfKeyHistory.op_at >= lo, IfKeyHistory.op_at < hi)
        if _opt_text(cond.get("key_account")):
            q = q.where(IfAccount.account_id.contains(cond["key_account"].strip()))
        rows = []
        for h, acct_id in s.execute(q.order_by(IfKeyHistory.op_at.desc(), IfKeyHistory.hist_seq.desc()).limit(LIMIT)):
            rows.append({"hist_seq": h.hist_seq, "op_at": h.op_at, "account_id": acct_id, "op_kind": h.op_kind, "key_hint": h.key_hint,
                         "op_by_nm": who.name(h.op_by) if h.op_by else "시스템", "client_ip": h.client_ip, "reason": h.reason,
                         "overlap_min": h.overlap_min})
        return rows

    # 03의 읽기: 늦은 import(01이 03을 위로 부르지 않는다, 순환 방지)
    def _q_action(self, ctx, who: _Who, cond, a, b) -> list[dict]:
        from ...ap.audit_search import ap_action_log_search

        kind = code_name(cond["action_kind"], session=ctx.session) if cond.get("action_kind") else None
        rows = ap_action_log_search(a, b, _opt_text(cond.get("action_actor")), _opt_text(cond.get("action_doc")), kind,
                                    limit=LIMIT, viewer_user_seq=ctx.user.user_seq, session=ctx.session)
        for r in rows:
            r["orig_label"] = (f"{r['orig_name']} ({r['orig_emp_no']})" if r.get("orig_name") else r.get("orig_emp_no"))
        return rows

    def _q_view(self, ctx, who: _Who, cond, a, b) -> list[dict]:
        from ...ap.audit_search import ap_view_log_search

        res = code_name(cond["view_result"], session=ctx.session) if cond.get("view_result") else None
        return ap_view_log_search(a, b, _opt_text(cond.get("view_viewer")), _opt_text(cond.get("view_doc")), res, limit=LIMIT,
                                  viewer_user_seq=ctx.user.user_seq, session=ctx.session)

    def _q_print(self, ctx, who: _Who, cond, a, b) -> list[dict]:
        from ...ap.audit_search import ap_print_log_search

        return ap_print_log_search(a, b, _opt_text(cond.get("print_emp")), _opt_text(cond.get("print_doc")), limit=LIMIT,
                                   session=ctx.session)
