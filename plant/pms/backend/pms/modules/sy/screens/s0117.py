"""01-17 감사 기록 (설계서 01 5.17절, 6.5절, 7.4절 끝, 8.6절). 설정 > 감사 기록, 메뉴 `SET12`(`SYSADMIN`·`AUDIT`).

탭 셋: 로그인 기록(`sy_login_log`) / 변경 기록(`sy_audit_log`) / 다운로드 기록(`sy_download_log`). 탭마다 조회조건(`tab=`)이 따로 있다.
화면 틀은 탭과 상관없이 조회조건을 모두 실어 `query`를 부르므로, 셋을 한 번에 조회해 시트 셋을 돌려준다(각 시트는 자기 조건만 본다).

규칙 [자체]
1. 기록은 쓰기만 한다. 이 화면에는 저장·삭제가 없다(지원하지 않아 `Forbidden`). 보관 기간이 지난 기록은 `SY.LOG.PURGE`만 지운다.
2. 이 화면을 조회하거나 엑셀로 내려받으면 감사 기록 `감사기록조회`가 한 줄 남는다. 엑셀은 등급과 상관없이 다운로드 기록에도 남는다(`excel_always_log`).
3. `AUDIT` 그룹은 이 화면(과 2차 01-18)만 연다. 바꾸는 화면은 메뉴 권한이 없다(8.1절).
- 변경 기록의 프로젝트 칸은 `pjt_no`(번호 글)다. 칸 이름 `pjt_seq`를 쓰면 엑셀 검사(7.4절)가 행을 프로젝트 행으로 읽어 걸러 버리므로 쓰지 않는다.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import or_, select

from plant_common.screen import F, ScreenContext, Sheet, Tab, screen

from ....screenbase import PmsScreen
from ..models import SyAuditLog, SyDownloadLog, SyLoginLog, SyMenu, SyUser
from ..org import dept_name_at
from ..services import audit
from .s0113 import day_range

LIMIT = 1000

LOGIN_COLS = [
    F("login_seq", "번호", "int", hidden=True),
    F("attempted_at", "일시", "datetime", readonly=True, width=150),
    F("login_id", "사용자ID", readonly=True, width=110),
    F("user_nm", "이름", readonly=True, width=100),
    F("result_cd", "결과", "code", major="1013", readonly=True, width=100),
    F("client_ip", "접속 IP", readonly=True, width=120),
    F("user_agent", "브라우저", readonly=True, width=240),
    F("auth_method", "인증방식", readonly=True, width=80),
]
CHANGE_COLS = [
    F("audit_seq", "번호", "int", hidden=True),
    F("occurred_at", "일시", "datetime", readonly=True, width=150),
    F("actor_label", "처리자", readonly=True, width=120),
    F("event_cd", "이벤트", "code", major="1014", readonly=True, width=120),
    F("target_table", "대상(종류)", readonly=True, width=140),
    F("target_label", "대상(이름)", readonly=True, width=180),
    F("pjt_no", "프로젝트", readonly=True, width=120),
    F("before_val", "변경 전", readonly=True, width=220),
    F("after_val", "변경 후", readonly=True, width=220),
    F("reason", "사유", readonly=True, width=180),
    F("client_ip", "접속 IP", readonly=True, width=120),
]
DOWNLOAD_COLS = [
    F("dl_seq", "번호", "int", hidden=True),
    F("downloaded_at", "일시", "datetime", readonly=True, width=150),
    F("user_nm", "사용자", readonly=True, width=100),
    F("dept_nm", "당시 부서", readonly=True, width=120),
    F("menu_nm", "화면(메뉴)", readonly=True, width=140),
    F("row_count", "행 수", "int", readonly=True, width=70),
    F("pjt_nos", "프로젝트", readonly=True, width=200),
    F("max_grade_cd", "최고 등급", "code", major="1008", readonly=True, width=80),
    F("result_cd", "결과", "code", major="1015", readonly=True, width=80),
    F("reason", "사유", readonly=True, width=200),
    F("deny_reason", "거부 사유", readonly=True, width=200),
    F("file_hash", "파일 해시", readonly=True, width=300),
]


def _sheet(sid: str, label: str, key: str, cols) -> Sheet:
    return Sheet(id=sid, label=label, key=[key], columns=cols, editable=False, row_add=False, row_delete=False)


@screen("01-17")
class AuditScreen(PmsScreen):
    module = "sy"
    menu_cd = "SET12"
    in_menu = True
    menu_label = "감사 기록"
    name = "감사 기록"
    kind = "조회"
    excel_always_log = True  # 7.4절 끝: 등급과 상관없이 내려받을 때마다 기록
    excel_pjt_field = None  # `pjt_seq`는 참조 칸이지 행이 속한 프로젝트가 아니다
    cond = [
        F("log_from", "일자(부터)", "date"),
        F("log_to", "일자(까지)", "date"),
        F("login_id", "사용자ID", tab="login"),
        F("login_result_cd", "결과", "code", major="1013", tab="login"),
        F("auth_method", "인증방식", "select", tab="login", options=[{"value": "자체", "label": "자체"}, {"value": "SSO", "label": "SSO"}]),
        F("event_cd", "이벤트", "code", major="1014", tab="change"),
        F("actor", "처리자", tab="change"),
        F("target", "대상", tab="change"),
        F("dl_user", "사용자", tab="download"),
        F("dl_result_cd", "결과", "code", major="1015", tab="download"),
        F("dl_max_grade_cd", "최고 등급", "code", major="1008", tab="download"),
    ]
    tabs = [Tab(id="login", label="로그인 기록", blocks=["login"]), Tab(id="change", label="변경 기록", blocks=["change"]),
            Tab(id="download", label="다운로드 기록", blocks=["download"])]
    sheets = [_sheet("login", "로그인 기록", "login_seq", LOGIN_COLS), _sheet("change", "변경 기록", "audit_seq", CHANGE_COLS),
              _sheet("download", "다운로드 기록", "dl_seq", DOWNLOAD_COLS)]

    # ---- 조회 ----
    def _login(self, s, c: dict) -> list[dict]:
        q = select(SyLoginLog).order_by(SyLoginLog.attempted_at.desc(), SyLoginLog.login_seq.desc()).limit(LIMIT)
        lo, hi = day_range(c.get("log_from"), c.get("log_to"))
        if lo:
            q = q.where(SyLoginLog.attempted_at >= lo)
        if hi:
            q = q.where(SyLoginLog.attempted_at < hi)
        if c.get("login_id"):
            q = q.where(SyLoginLog.login_id.contains(c["login_id"].strip()))
        if c.get("login_result_cd"):
            q = q.where(SyLoginLog.result_cd == c["login_result_cd"])
        if c.get("auth_method"):
            q = q.where(SyLoginLog.auth_method == c["auth_method"])
        logs = list(s.scalars(q))
        names = {u.user_seq: u.user_name for u in s.scalars(select(SyUser).where(
            SyUser.user_seq.in_({x.user_seq for x in logs if x.user_seq} or [-1])))}
        return [{"login_seq": x.login_seq, "attempted_at": x.attempted_at, "login_id": x.login_id, "user_nm": names.get(x.user_seq),
                 "result_cd": x.result_cd, "client_ip": x.client_ip, "user_agent": x.user_agent, "auth_method": x.auth_method}
                for x in logs]

    def _pjt_nos(self, s, seqs: set[int]) -> dict[int, str]:
        from ...pj.models import PjProject

        if not seqs:
            return {}
        return {p.pjt_seq: p.erp_pjt_no for p in s.scalars(select(PjProject).where(PjProject.pjt_seq.in_(seqs)))}

    def _change(self, s, c: dict) -> list[dict]:
        q = select(SyAuditLog).order_by(SyAuditLog.occurred_at.desc(), SyAuditLog.audit_seq.desc()).limit(LIMIT)
        lo, hi = day_range(c.get("log_from"), c.get("log_to"))
        if lo:
            q = q.where(SyAuditLog.occurred_at >= lo)
        if hi:
            q = q.where(SyAuditLog.occurred_at < hi)
        if c.get("event_cd"):
            q = q.where(SyAuditLog.event_cd == c["event_cd"])
        if c.get("actor"):
            q = q.where(SyAuditLog.actor_label.contains(c["actor"].strip()))
        if c.get("target"):
            t = c["target"].strip()
            q = q.where(or_(SyAuditLog.target_table.contains(t), SyAuditLog.target_label.contains(t)))
        logs = list(s.scalars(q))
        nos = self._pjt_nos(s, {x.pjt_seq for x in logs if x.pjt_seq})
        return [{"audit_seq": x.audit_seq, "occurred_at": x.occurred_at, "actor_label": x.actor_label, "event_cd": x.event_cd,
                 "target_table": x.target_table, "target_label": x.target_label, "pjt_no": nos.get(x.pjt_seq),
                 "before_val": x.before_val, "after_val": x.after_val, "reason": x.reason, "client_ip": x.client_ip}
                for x in logs]

    def _download(self, s, c: dict) -> list[dict]:
        q = select(SyDownloadLog).order_by(SyDownloadLog.downloaded_at.desc(), SyDownloadLog.dl_seq.desc()).limit(LIMIT)
        lo, hi = day_range(c.get("log_from"), c.get("log_to"))
        if lo:
            q = q.where(SyDownloadLog.downloaded_at >= lo)
        if hi:
            q = q.where(SyDownloadLog.downloaded_at < hi)
        if c.get("dl_user"):
            t = c["dl_user"].strip()
            q = q.where(SyDownloadLog.user_seq.in_(select(SyUser.user_seq).where(
                or_(SyUser.user_name.contains(t), SyUser.login_id.contains(t), SyUser.emp_no.contains(t)))))
        if c.get("dl_result_cd"):
            q = q.where(SyDownloadLog.result_cd == c["dl_result_cd"])
        if c.get("dl_max_grade_cd"):
            q = q.where(SyDownloadLog.max_grade_cd == c["dl_max_grade_cd"])
        logs = list(s.scalars(q))
        names = {u.user_seq: u.user_name for u in s.scalars(select(SyUser).where(SyUser.user_seq.in_({x.user_seq for x in logs} or [-1])))}
        menus = {m.menu_cd: m.menu_name for m in s.scalars(select(SyMenu))}
        seqs = {int(p) for x in logs for p in (x.pjt_list or "").split(",") if p.strip().isdigit()}
        nos = self._pjt_nos(s, seqs)
        out = []
        for x in logs:
            plist = [int(p) for p in (x.pjt_list or "").split(",") if p.strip().isdigit()]
            dept = dept_name_at(s, x.act_dept_seq, x.downloaded_at.date()) if x.act_dept_seq else None
            out.append({"dl_seq": x.dl_seq, "downloaded_at": x.downloaded_at, "user_nm": names.get(x.user_seq), "dept_nm": dept,
                        "menu_nm": f"{menus.get(x.menu_cd) or ''} ({x.menu_cd})".strip(), "row_count": x.row_count,
                        "pjt_nos": ", ".join(nos.get(p, str(p)) for p in plist), "max_grade_cd": x.max_grade_cd,
                        "result_cd": x.result_cd, "reason": x.reason, "deny_reason": x.deny_reason, "file_hash": x.file_hash})
        return out

    def _all(self, ctx: ScreenContext, cond: dict) -> dict:
        s = ctx.session
        return {"head": None, "sheets": {"login": {"rows": self._login(s, cond)}, "change": {"rows": self._change(s, cond)},
                                         "download": {"rows": self._download(s, cond)}}}

    def _record_view(self, ctx: ScreenContext, cond: dict, how: str) -> None:
        shown = {k: (v.isoformat() if isinstance(v, (date, datetime)) else v) for k, v in cond.items() if v not in (None, "", False)}
        audit("감사기록조회", "sy_audit_log", None, f"감사 기록 {how}", after={"cond": shown}, session=ctx.session)

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        res = self._all(ctx, cond)
        self._record_view(ctx, cond, "조회")  # 규칙 2: 조회 자체도 기록(방금 한 줄은 이 응답에 보이지 않는다)
        return res

    def excel_rows(self, ctx: ScreenContext, cond: dict) -> dict:
        res = self._all(ctx, cond)
        self._record_view(ctx, cond, "엑셀")
        return res

