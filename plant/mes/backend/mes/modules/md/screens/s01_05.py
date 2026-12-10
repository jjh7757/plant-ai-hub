"""01-05 작업자등록 (MES 01 5.5절, 4.3·7.5·8.2절, 6.3절 `sy_worker_pin`).

- 행은 IF-MES-01 사원 수신으로만 생기고 ERP 칸은 고칠 수 없다. 이 화면에서 고치는 것은 `POP 사용`과 `비고`뿐이다(추가·삭제는 서버가 막는다).
- 조회는 읽기 공장의 작업자만(7.2절), 저장·PIN 처리는 쓰기 공장의 작업자만(아니면 403).
- [PIN 발급]·[PIN 초기화]·[PIN 잠금 해제]는 기능권한 `SY.PIN.ISSUE`가 필요하다(버튼의 `Action(action_cd=…)`). 화면 권한은 읽기면 된다
  (`FOREMAN`은 기본정보 폴더 읽기만 있다). **`FOREMAN`은 자기 작업반 명단의 작업자만** 처리한다: `PRODCTL` 구성원과 설치 관리자는 제한이 없고,
  그 밖에는 처리하는 사람이 반장인 작업반(또는 자기가 명단에 있는 작업반)의 오늘 명단에 있는 작업자만이다(8.2절 행 조건).
- 임시 PIN(6자리 난수)은 액션 응답의 `show`로 한 번만 보인다(`result`에 넣지 않는다). 재직이 아니거나 `POP 사용`이 꺼진 작업자에게는 발급·초기화하지 않는다.
  처리는 `mes/modules/sy/pin_services.py`에 있고 계정 변경 기록(`PIN발급`, `PIN잠금해제`)에 남는다. PIN 원문은 저장도 기록도 하지 않는다.
- `POP 사용`을 끄면 그 작업자의 열린 POP 세션을 끝낸다(`강제`). 외부직원 행은 배경색으로 구분하라고 `ext_row` 표시를 행에 싣는다.
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Errors, Forbidden, Invalid
from plant_common.screen import Action, F, Jump, Screen, ScreenContext, Sheet, apply, check_updated_at, screen

from ....lookups import fill_help
from ...sy import pin_services as pins
from ...sy.models import SyPopLoginLog, SyUser, SyUserGroup, SyUserGroupMember
from ...sy.services import effective_groups, is_ext_worker, is_super
from ..admin_services import end_pop_sessions
from ..models import MdCrew, MdCrewMember, MdCust, MdDept, MdWorker
from ._common import audit_cols, fill_audit, need_read_plant, need_write_plant, plant_cond, truth

PID = "01-05"
PIN_FUNC = "SY.PIN.ISSUE"

COLS = [
    F("worker_seq", "작업자", "int", hidden=True, readonly=True),
    F("plant_seq", "공장", "int", hidden=True, readonly=True),
    F("ext_row", "외부직원", "check", hidden=True, readonly=True),
    F("emp_no", "사번", readonly=True, width=90),
    F("worker_name", "성명", readonly=True, width=90),
    F("dept_nm", "부서", readonly=True, width=110),
    F("work_dept_nm", "근무부서", readonly=True, width=110),
    F("job", "직무", "code", major="2006", readonly=True, width=80),
    F("employ_type", "고용형태", "code", major="2002", readonly=True, width=80),
    F("emp_kind", "내/외부사원유형", "code", major="2001", readonly=True, width=90),
    F("cust_nm", "소속업체", readonly=True, width=120),
    F("work_status", "재직구분", "code", major="2003", readonly=True, width=70),
    F("contract_to", "계약종료일", "date", readonly=True, width=100),
    F("pop_yn", "POP 사용", "check", width=70),
    F("crew_nm", "주 작업반", readonly=True, width=110),
    F("group_names", "권한그룹", readonly=True, width=160),
    F("pin_state", "PIN 상태", readonly=True, width=70),
    F("pin_issued_at", "PIN 발급일시", "datetime", readonly=True, width=140),
    F("last_pop_login", "마지막 POP 로그인", "datetime", readonly=True, width=140),
    F("user_id", "관리 화면 계정", readonly=True, width=100),
    F("remark", "비고", width=160),
    *audit_cols(),
]


def _today_primary_crews(s, worker_seqs: set[int]) -> dict[int, str]:
    t = clock.today()
    q = (select(MdCrewMember.worker_seq, MdCrew.crew_name).join(MdCrew, MdCrew.crew_seq == MdCrewMember.crew_seq)
         .where(MdCrewMember.worker_seq.in_(worker_seqs or [-1]), MdCrewMember.is_primary == True,  # noqa: E712
                MdCrewMember.from_date <= t, (MdCrewMember.to_date.is_(None)) | (MdCrewMember.to_date >= t)))
    return {w: nm for w, nm in s.execute(q)}


def _group_names(s, worker_seqs: set[int]) -> dict[int, str]:
    q = (select(SyUserGroupMember.worker_seq, SyUserGroup.group_name)
         .join(SyUserGroup, SyUserGroup.group_seq == SyUserGroupMember.group_seq)
         .where(SyUserGroupMember.worker_seq.in_(worker_seqs or [-1])).order_by(SyUserGroup.sort_order, SyUserGroup.group_cd))
    out: dict[int, list[str]] = {}
    for w, n in s.execute(q):
        out.setdefault(w, []).append(n)
    return {w: ", ".join(v) for w, v in out.items()}


@screen(PID)
class WorkerScreen(Screen):
    module = "md"
    name = "작업자등록"
    kind = "입력"
    buttons = ["query", "save"]
    # PIN 처리는 화면 권한이 읽기면 되고(반장도 쓴다) 기능권한 SY.PIN.ISSUE로 막는다(8.2절)
    actions = [
        Action(id="pin_issue", label="PIN 발급", need="read", scope="rows", action_cd=PIN_FUNC,
               ask="고른 작업자에게 임시 PIN을 발급합니다. 임시 PIN은 한 번만 보입니다. 계속하시겠습니까?"),
        Action(id="pin_reset", label="PIN 초기화", need="read", scope="rows", action_cd=PIN_FUNC,
               ask="고른 작업자의 PIN을 새 임시 PIN으로 바꿉니다. 지금 PIN은 쓸 수 없게 됩니다. 계속하시겠습니까?"),
        Action(id="pin_unlock", label="PIN 잠금 해제", need="read", scope="rows", action_cd=PIN_FUNC),
    ]
    jumps = [Jump(id="to_user", label="사용자등록", target="01-07", from_="worker"),
             Jump(id="to_crew", label="작업반등록", target="01-03", from_="worker")]
    cond = [
        plant_cond(),
        F("dept_seq", "부서", "help", help="dept"),
        F("crew_seq", "작업반", "help", help="crew", help_ctx=["plant_seq"]),
        F("emp_kind", "내/외부사원유형", "code", major="2001"),
        F("employ_type", "고용형태", "code", major="2002"),
        F("work_status", "재직구분", "code", major="2003"),
        F("pop_only", "POP 사용만", "check"),
        F("worker", "작업자"),
    ]
    sheets = [Sheet(id="worker", label="작업자", key=["worker_seq"], columns=COLS, row_add=False, row_delete=False)]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        plant = cond.get("plant_seq")
        need_read_plant(ctx, plant)
        q = select(MdWorker).where(MdWorker.plant_seq == plant, MdWorker.erp_deleted == False)  # noqa: E712
        if cond.get("dept_seq"):
            d = s.get(MdDept, cond["dept_seq"])
            q = q.where(MdWorker.dept_cd == (d.dept_cd if d else ""))
        if cond.get("crew_seq"):
            t = clock.today()
            q = q.where(MdWorker.worker_seq.in_(select(MdCrewMember.worker_seq).where(
                MdCrewMember.crew_seq == cond["crew_seq"], MdCrewMember.from_date <= t,
                (MdCrewMember.to_date.is_(None)) | (MdCrewMember.to_date >= t))))
        for f in ("emp_kind", "employ_type", "work_status"):
            if cond.get(f):
                q = q.where(getattr(MdWorker, f) == cond[f])
        if cond.get("pop_only"):
            q = q.where(MdWorker.pop_yn == True)  # noqa: E712
        text = (cond.get("worker") or "").strip()
        if text:
            q = q.where(MdWorker.emp_no.contains(text) | MdWorker.worker_name.contains(text))
        workers = list(s.scalars(q.order_by(MdWorker.emp_no).limit(5000)))
        return {"head": None, "sheets": {"worker": {"rows": self._rows(s, workers)}}}

    def _rows(self, s, workers: list[MdWorker]) -> list[dict]:
        wseqs = {w.worker_seq for w in workers}
        depts = {cd: nm for cd, nm in s.execute(select(MdDept.dept_cd, MdDept.dept_name))}
        custs = {c.cust_seq: c.cust_name for c in s.scalars(select(MdCust).where(
            MdCust.cust_seq.in_({w.cust_seq for w in workers if w.cust_seq} or [-1])))}
        crews = _today_primary_crews(s, wseqs)
        groups = _group_names(s, wseqs)
        pin_rows = pins.workers_with_pin(s, wseqs)
        users = {u.worker_seq: u.user_id for u in s.scalars(select(SyUser).where(
            SyUser.worker_seq.in_(wseqs or [-1]), SyUser.is_deleted == False))}  # noqa: E712
        ok = code("1503", "성공", session=s)
        last = {w: at for w, at in s.execute(select(SyPopLoginLog.worker_seq, func.max(SyPopLoginLog.attempt_at)).where(
            SyPopLoginLog.worker_seq.in_(wseqs or [-1]), SyPopLoginLog.result == ok).group_by(SyPopLoginLog.worker_seq))}
        rows = []
        for w in workers:
            pin = pin_rows.get(w.worker_seq)
            rows.append({
                "worker_seq": w.worker_seq, "plant_seq": w.plant_seq, "ext_row": is_ext_worker(w), "emp_no": w.emp_no,
                "worker_name": w.worker_name, "dept_nm": depts.get(w.dept_cd, w.dept_cd),
                "work_dept_nm": depts.get(w.work_dept_cd, w.work_dept_cd), "job": w.job, "employ_type": w.employ_type,
                "emp_kind": w.emp_kind, "cust_nm": custs.get(w.cust_seq), "work_status": w.work_status,
                "contract_to": w.contract_to, "pop_yn": w.pop_yn, "crew_nm": crews.get(w.worker_seq),
                "group_names": groups.get(w.worker_seq, ""), "pin_state": pins.pin_state(pin),
                "pin_issued_at": pin.issued_at if pin else None, "last_pop_login": last.get(w.worker_seq),
                "user_id": users.get(w.worker_seq), "remark": w.remark})
        return fill_audit(s, rows, workers)

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = Errors()
        plan: list[tuple[MdWorker, dict]] = []
        for i, r in enumerate(sheets.get("worker", [])):
            st = r.get("_state")
            if st == "A":
                errs.add("worker", i, None, "작업자는 ERP 사원 수신(IF-MES-01)으로만 생깁니다. 행을 추가할 수 없습니다.")
            elif st == "D":
                errs.add("worker", i, None, "작업자는 지울 수 없습니다.")
            elif st == "U":
                w = s.get(MdWorker, r.get("worker_seq")) if r.get("worker_seq") else None
                if w is None or w.erp_deleted:
                    errs.add("worker", i, "emp_no", "없는 작업자입니다. 다시 조회하십시오.")
                    continue
                need_write_plant(ctx, w.plant_seq)  # 7.2절
                check_updated_at(w, r.get("updated_at"))
                plan.append((w, r))
        errs.raise_if_any()
        ended = 0
        for w, r in plan:
            was = bool(w.pop_yn)
            apply(w, r, self.sheet("worker").columns, is_new=False)  # 정의에서 회색이 아닌 칸: POP 사용, 비고
            if was and not w.pop_yn:
                ended += end_pop_sessions(s, worker_seq=w.worker_seq, end_kind="강제", by=ctx.user.user_seq)
        s.flush()
        msg = f"저장했습니다({len(plan)}건)."
        if ended:
            msg += f" POP 사용을 끈 작업자의 POP 세션 {ended}개를 끝냈습니다."
        return {"key": None, "message": msg}

    # ---------- PIN ----------
    def _targets(self, ctx: ScreenContext, rows: list[dict]) -> list[MdWorker]:
        s = ctx.session
        seqs = [r.get("worker_seq") for r in rows if r.get("worker_seq")]
        if not seqs:
            raise Invalid("처리할 작업자를 시트에서 고르십시오.")
        out = []
        for seq in dict.fromkeys(seqs):
            w = s.get(MdWorker, seq)
            if w is None or w.erp_deleted:
                raise Conflict("없는 작업자입니다. 다시 조회하십시오.")
            need_write_plant(ctx, w.plant_seq, "PIN 처리")
            out.append(w)
        self._check_own_crews(ctx, out)
        return out

    def _check_own_crews(self, ctx: ScreenContext, workers: list[MdWorker]) -> None:
        """8.2절 `SY.PIN.ISSUE`의 행 조건: `FOREMAN`은 자기 작업반 명단의 작업자만. `PRODCTL`과 설치 관리자는 제한이 없다."""
        s = ctx.session
        if is_super(ctx.user):
            return
        me = ctx.user.emp_seq
        if any(g.group_cd == "PRODCTL" for g in effective_groups(me, session=s)):
            return
        t = clock.today()
        mine: set[int] = set()
        if me is not None:
            mine |= set(s.scalars(select(MdCrew.crew_seq).where(MdCrew.leader_worker_seq == me)))
            mine |= set(s.scalars(select(MdCrewMember.crew_seq).where(
                MdCrewMember.worker_seq == me, MdCrewMember.from_date <= t,
                (MdCrewMember.to_date.is_(None)) | (MdCrewMember.to_date >= t))))
        allowed = set(s.scalars(select(MdCrewMember.worker_seq).where(
            MdCrewMember.crew_seq.in_(mine or [-1]), MdCrewMember.from_date <= t,
            (MdCrewMember.to_date.is_(None)) | (MdCrewMember.to_date >= t))))
        for w in workers:
            if w.worker_seq not in allowed:
                raise Forbidden(f"{w.worker_name}은(는) 자기 작업반 명단의 작업자가 아니어서 PIN을 처리할 수 없습니다.")

    def action_pin_issue(self, ctx: ScreenContext, key, rows, params) -> dict:
        shown = []
        for w in self._targets(ctx, rows):
            raw = pins.issue_pin(w.worker_seq, ctx.user.user_seq, session=ctx.session)
            shown.append({"label": f"{w.emp_no} {w.worker_name} 임시 PIN", "value": raw, "copy": True})
        return {"message": f"임시 PIN을 발급했습니다({len(shown)}명). 작업자에게 직접 전하십시오. 메일로 보내지 않습니다.", "show": shown}

    def action_pin_reset(self, ctx: ScreenContext, key, rows, params) -> dict:
        shown = []
        for w in self._targets(ctx, rows):
            raw = pins.reset_pin(w.worker_seq, ctx.user.user_seq, session=ctx.session)
            shown.append({"label": f"{w.emp_no} {w.worker_name} 임시 PIN", "value": raw, "copy": True})
        return {"message": f"PIN을 초기화했습니다({len(shown)}명). 작업자에게 직접 전하십시오.", "show": shown}

    def action_pin_unlock(self, ctx: ScreenContext, key, rows, params) -> dict:
        ws = self._targets(ctx, rows)
        for w in ws:
            pins.unlock_pin(w.worker_seq, ctx.user.user_seq, session=ctx.session)
        return {"message": f"PIN 잠금을 풀었습니다({len(ws)}명). 실패 횟수는 0입니다."}

    # ---------- Jump ----------
    def jump_to_user(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else {}
        return {"program_id": "01-07", "cond": {"worker_seq": r["worker_seq"]} if r.get("worker_seq") else {}}

    def jump_to_crew(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = rows[0] if rows else {}
        return {"program_id": "01-03", "cond": {"plant_seq": r["plant_seq"]} if r.get("plant_seq") else {}}
