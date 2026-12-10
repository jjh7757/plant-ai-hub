"""01-12 조직수신현황 (그룹웨어 01 5.12절) — 설정 화면(조회 + 저장).

- 위 시트: 묶음(사업단위·부서·사원)마다 한 행 — 건수, 마지막 수신, 마지막 매일 송신 수신, 오늘 받은·건너뛴 행, 보류 중 행, 최근 7일 경고, 상태.
  행을 고르면(`select_query`) 그 묶음의 보류 중 행과 최근 경고(아래 시트)만 다시 읽는다. 고르지 않았으면 세 묶음 모두.
- 탭 [사업단위]·[부서]·[사원]: ERP 칸은 모두 읽기다(조직의 원천은 ERP). 그룹웨어 칸은 부서의 `조직도에서 숨김` 하나이고 [저장]은 그것만 받는다.
  사원 탭은 개인 정보(이메일·사내전화·입퇴사일)가 있어 `SYSADMIN`·`AUDIT`만 열고, 엑셀은 `SYSADMIN`만 한다.
- 상태 `지연`은 마지막 수신이 `og.missing_hours`(26시간)를 넘은 묶음이다(`receive.py`).
- 화면 권한은 seed가 준다: `SYSADMIN` 읽고쓰기, `AUDIT` 읽기, `APPRADMIN`은 막는다(8.1절).
"""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Forbidden, Invalid
from plant_common.screen import F, Jump, Screen, ScreenContext, Sheet, Tab, screen

from gw.core import in_group

from ...ifm.models import IfLog
from ...sy.models import SyUser
from .. import receive
from ..models import OgBizUnit, OgDept, OgEmp
from ..services import is_external

LIMIT = 5000
WARN_ROWS = 50
BUNDLE_COLS = [
    F("bundle", "묶음", hidden=True),
    F("name", "조직묶음", readonly=True, width=90),
    F("use_count", "사용 건수", "int", readonly=True, width=80),
    F("total_count", "전체 건수", "int", readonly=True, width=80),
    F("last_at", "마지막 수신 일시", "datetime", readonly=True, width=150),
    F("last_daily_at", "마지막 매일 송신 수신 일시", "datetime", readonly=True, width=170),
    F("today_applied", "오늘 받은 행", "int", readonly=True, width=90),
    F("today_skipped", "오늘 건너뛴 행", "int", readonly=True, width=100),
    F("held", "보류 중 행", "int", readonly=True, width=80),
    F("warn_7d", "최근 7일 경고", "int", readonly=True, width=90),
    F("status", "상태", readonly=True, width=80),
]
BU_COLS = [
    F("biz_unit_cd", "사업단위코드", readonly=True, width=100),
    F("biz_unit_name", "사업단위명", readonly=True, width=180),
    F("use_yn", "사용여부", "check", readonly=True, width=70),
    F("received_at", "최종 수신일시", "datetime", readonly=True, width=150),
]
DEPT_COLS = [
    F("dept_cd", "부서코드", readonly=True, width=90),
    F("dept_name", "부서명", readonly=True, width=160),
    F("up_dept_name", "상위부서", readonly=True, width=140),
    F("biz_unit_name", "사업단위", readonly=True, width=120),
    F("sort_order", "순서", "int", readonly=True, width=60),
    F("head_name", "부서장", readonly=True, width=100),
    F("start_date", "시작일", "date", readonly=True, width=90),
    F("end_date", "종료일", "date", readonly=True, width=90),
    F("use_yn", "사용여부", "check", readonly=True, width=70),
    F("gw_hide_yn", "조직도에서 숨김", "check", width=110),  # 그룹웨어 칸: 이것만 고친다
    F("received_at", "최종 수신일시", "datetime", readonly=True, width=150),
]
EMP_COLS = [
    F("emp_no", "사번", readonly=True, width=80),
    F("emp_name", "성명", readonly=True, width=80),
    F("emp_name_en", "영문성명", readonly=True, width=110),
    F("dept_name", "부서", readonly=True, width=130),
    F("work_dept_name", "근무부서", readonly=True, width=130),
    F("grade_cd", "직급", "code", major="2004", readonly=True, width=70),
    F("duty_cd", "직책", "code", major="2005", readonly=True, width=70),
    F("job_cd", "직무", "code", major="2006", readonly=True, width=80),
    F("work_status", "재직구분", "code", major="2003", readonly=True, width=70),
    F("employ_type", "고용형태", "code", major="2002", readonly=True, width=80),
    F("emp_kind", "내/외부사원유형", "code", major="2001", readonly=True, width=110),
    F("ext_company_name", "소속업체", readonly=True, width=120),
    F("join_date", "입사일", "date", readonly=True, width=90),
    F("retire_date", "퇴사일", "date", readonly=True, width=90),
    F("email", "이메일", readonly=True, width=170),
    F("office_tel", "사내전화", readonly=True, width=110),
    F("account", "계정", readonly=True, width=80),
    F("received_at", "최종 수신일시", "datetime", readonly=True, width=150),
]
HELD_COLS = [
    F("outbox_seq", "대기열", "int", hidden=True),
    F("if_key", "연동키", readonly=True, width=170),
    F("hold_reason", "보류사유", readonly=True, width=260),
    F("waiting_for", "기다리는 부모", readonly=True, width=170),
    F("created_at", "받은 일시", "datetime", readonly=True, width=150),
]
WARN_COLS = [
    F("log_seq", "기록", "int", hidden=True),
    F("started_at", "일시", "datetime", readonly=True, width=150),
    F("if_key", "연동키", readonly=True, width=120),
    F("warn_detail", "경고", readonly=True, width=520),
]
WAIT = "기준정보 대기 "


@screen("01-12")
class OrgRecvScreen(Screen):
    module = "og"
    name = "조직수신현황"
    kind = "설정"
    sheets = [
        Sheet(id="bundles", label="조직 묶음", key=["bundle"], columns=BUNDLE_COLS, editable=False, row_add=False,
              row_delete=False, select_query=True),
        Sheet(id="bu", label="사업단위", key=["biz_unit_cd"], columns=BU_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="dept", label="부서", key=["dept_cd"], columns=DEPT_COLS, row_add=False, row_delete=False),
        Sheet(id="emp", label="사원", key=["emp_no"], columns=EMP_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="held", label="보류 중 행", key=["outbox_seq"], columns=HELD_COLS, editable=False, row_add=False,
              row_delete=False),
        Sheet(id="warn", label="최근 경고", key=["log_seq"], columns=WARN_COLS, editable=False, row_add=False,
              row_delete=False),
    ]
    tabs = [Tab(id="t_status", label="수신 현황", blocks=["bundles", "held", "warn"]),
            Tab(id="t_bu", label="사업단위", blocks=["bu"]), Tab(id="t_dept", label="부서", blocks=["dept"]),
            Tab(id="t_emp", label="사원", blocks=["emp"])]
    jumps = [
        Jump(id="to_outbox", label="연동대기열조회", target="01-21", **{"from": "bundles"}),
        Jump(id="to_log", label="연동내역조회", target="01-22", **{"from": "bundles"}),
    ]

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        bundles = [key["bundle"]] if key and key.get("bundle") in receive.BUNDLES else list(receive.BUNDLES)
        held, warn = [], []
        for b in bundles:
            for h in receive.held_rows(s, b):
                held.append({"outbox_seq": h.outbox_seq, "if_key": h.if_key, "hold_reason": h.hold_reason,
                             "waiting_for": (h.hold_reason or "").removeprefix(WAIT), "created_at": h.created_at})
            for lg in s.scalars(self._warn_q(s, b).limit(WARN_ROWS)):
                warn.append({"log_seq": lg.log_seq, "started_at": lg.started_at, "if_key": lg.if_key, "warn_detail": lg.warn_detail})
        if key:  # 위 시트의 행을 골랐다: 아래 시트만 바꾼다
            return {"head": None, "sheets": {"held": {"rows": held}, "warn": {"rows": warn}}}
        stats = [{"bundle": st.bundle, "name": st.name, "use_count": st.use_count, "total_count": st.total_count,
                  "last_at": st.last_at, "last_daily_at": st.last_daily_at, "today_applied": st.today_applied,
                  "today_skipped": st.today_skipped, "held": st.held, "warn_7d": st.warn_7d, "status": st.status}
                 for st in receive.bundle_stats(s)]
        return {"head": None, "sheets": {"bundles": {"rows": stats}, "bu": {"rows": self._bu_rows(s)},
                                         "dept": {"rows": self._dept_rows(s)},
                                         "emp": {"rows": self._emp_rows(s, ctx) if self._can_emp(ctx) else []},
                                         "held": {"rows": held}, "warn": {"rows": warn}}}

    @staticmethod
    def _warn_q(s, bundle: str):
        return (select(IfLog).where(IfLog.direction == code("1515", "받음", session=s), IfLog.if_no == receive.IF_NO,
                                    IfLog.if_key.like(f"{bundle} %"), IfLog.http_status == 200, IfLog.warn_detail.is_not(None),
                                    IfLog.warn_detail != "").order_by(IfLog.started_at.desc(), IfLog.log_seq.desc()))

    @staticmethod
    def _can_emp(ctx: ScreenContext) -> bool:
        """사원 탭은 `SYSADMIN`·`AUDIT`만 연다(개인 정보)."""
        return ctx.user.is_admin or in_group(ctx.user, "SYSADMIN", session=ctx.session) or in_group(ctx.user, "AUDIT", session=ctx.session)

    @staticmethod
    def _recv_times(s, rows) -> dict[str, datetime]:
        """행의 마지막 수신 요청ID → 그 요청을 받은 시각(받은 호출 기록)."""
        rids = {r.if_request_id for r in rows if r.if_request_id}
        if not rids:
            return {}
        out: dict[str, datetime] = {}
        for rid, at in s.execute(select(IfLog.request_id, IfLog.started_at).where(
                IfLog.direction == code("1515", "받음", session=s), IfLog.if_no == receive.IF_NO, IfLog.http_status == 200,
                IfLog.request_id.in_(rids)).order_by(IfLog.started_at)):
            out.setdefault(rid, at)
        return out

    def _bu_rows(self, s) -> list[dict]:
        objs = list(s.scalars(select(OgBizUnit).order_by(OgBizUnit.biz_unit_cd).limit(LIMIT)))
        at = self._recv_times(s, objs)
        return [{"biz_unit_cd": o.biz_unit_cd, "biz_unit_name": o.biz_unit_name, "use_yn": o.use_yn,
                 "received_at": at.get(o.if_request_id)} for o in objs]

    def _dept_rows(self, s) -> list[dict]:
        objs = list(s.scalars(select(OgDept).order_by(OgDept.biz_unit_cd, OgDept.sort_order, OgDept.dept_cd).limit(LIMIT)))
        at = self._recv_times(s, objs)
        names = {d.dept_cd: d.dept_name for d in s.scalars(select(OgDept))}
        bus = {b.biz_unit_cd: b.biz_unit_name for b in s.scalars(select(OgBizUnit))}
        emps = {e.emp_no: e.emp_name for e in s.scalars(select(OgEmp).where(OgEmp.emp_no.in_({o.head_emp_no for o in objs if o.head_emp_no})))}
        return [{"dept_cd": o.dept_cd, "dept_name": o.dept_name, "up_dept_name": names.get(o.up_dept_cd) or o.up_dept_cd,
                 "biz_unit_name": bus.get(o.biz_unit_cd) or o.biz_unit_cd, "sort_order": o.sort_order,
                 "head_name": emps.get(o.head_emp_no) or o.head_emp_no, "start_date": o.start_date, "end_date": o.end_date,
                 "use_yn": o.use_yn, "gw_hide_yn": o.gw_hide_yn, "received_at": at.get(o.if_request_id)} for o in objs]

    def _emp_rows(self, s, ctx: ScreenContext) -> list[dict]:
        objs = list(s.scalars(select(OgEmp).order_by(OgEmp.emp_no).limit(LIMIT)))
        at = self._recv_times(s, objs)
        names = {d.dept_cd: d.dept_name for d in s.scalars(select(OgDept))}
        has_account = set(s.scalars(select(SyUser.emp_seq).where(SyUser.emp_seq.is_not(None))))
        rows = []
        for o in objs:
            account = "외부직원" if is_external(o) else ("있음" if o.emp_seq in has_account else "없음")
            rows.append({"emp_no": o.emp_no, "emp_name": o.emp_name, "emp_name_en": o.emp_name_en,
                         "dept_name": names.get(o.dept_cd) or o.dept_cd, "work_dept_name": names.get(o.work_dept_cd) or o.work_dept_cd,
                         "grade_cd": o.grade_cd, "duty_cd": o.duty_cd, "job_cd": o.job_cd, "work_status": o.work_status,
                         "employ_type": o.employ_type, "emp_kind": o.emp_kind, "ext_company_name": o.ext_company_name,
                         "join_date": o.join_date, "retire_date": o.retire_date, "email": o.email, "office_tel": o.office_tel,
                         "account": account, "received_at": at.get(o.if_request_id)})
        return rows

    def excel_rows(self, ctx: ScreenContext, cond: dict) -> dict:
        """엑셀은 `SYSADMIN`만 한다(5.12절 "규칙")."""
        if not (ctx.user.is_admin or in_group(ctx.user, "SYSADMIN", session=ctx.session)):
            raise Forbidden("조직수신현황의 엑셀은 시스템관리자만 받을 수 있습니다.")
        return self.query(ctx, cond, None)

    # ------------------------------------------------------------ 저장: 부서의 `조직도에서 숨김`만
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        ctx.require_rw()
        errs, n = ctx.errors(), 0
        for i, row in enumerate(sheets.get("dept", [])):
            if row.get("_state") not in ("U", "A", "D"):
                continue
            if row.get("_state") != "U":
                errs.add("dept", i, "dept_cd", "부서는 ERP에서 오는 것이라 추가·삭제할 수 없습니다. 조직도에서 숨김만 고칠 수 있습니다.")
                continue
            d = ctx.session.scalars(select(OgDept).where(OgDept.dept_cd == row.get("dept_cd"))).first()
            if d is None:
                errs.add("dept", i, "dept_cd", "없는 부서입니다. 다시 조회하십시오.")
                continue
            hide = bool(row.get("gw_hide_yn"))
            if d.gw_hide_yn != hide:
                d.gw_hide_yn = hide
                n += 1
        errs.raise_if_any()
        ctx.session.flush()
        return {"key": {}, "message": f"조직도에서 숨김 {n}건을 저장했습니다."}

    # ------------------------------------------------------------ Jump
    def _one(self, rows: list[dict]) -> str:
        if len(rows) != 1 or rows[0].get("bundle") not in receive.BUNDLES:
            raise Invalid("묶음 한 행을 고르십시오.")
        return rows[0]["bundle"]

    def jump_to_outbox(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """그 묶음의 보류 건을 연동대기열조회로 연다."""
        b = self._one(rows)
        s = ctx.session
        return {"cond": {"created_from": (clock.today() - timedelta(days=30)).isoformat(), "created_to": clock.today().isoformat(),
                         "direction": code("1515", "받음", session=s), "if_no": receive.IF_NO, "state": code("1514", "보류", session=s),
                         "if_key": receive.bundle_name(b)}}

    def jump_to_log(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        """그 묶음의 최근 7일 받은 기록을 연동내역조회로 연다."""
        b = self._one(rows)
        s = ctx.session
        return {"cond": {"log_date_from": (clock.today() - timedelta(days=7)).isoformat(), "log_date_to": clock.today().isoformat(),
                         "direction": code("1515", "받음", session=s), "if_no": receive.IF_NO, "if_key": b}}
