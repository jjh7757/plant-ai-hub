"""01-10 데이터권한등록 (MES 01 5.10절, 7.2·8.3·8.6절).

조회조건의 데이터권한종류(공장·등급)가 어느 시트를 채울지 정한다: 탭 [공장]은 `plant_auth`, 탭 [등급]은 `grade_auth`.
대상은 그룹 또는 작업자다. 대상구분(`target_kind` = `group`·`worker`)에 맞춰 코드도움 `auth_target`이 그룹이나 작업자를 찾는다.
- 판정은 7.2절(`mes.core.data_scope`·`grade_ceiling`)이다: 작업자 행이 그룹 행보다 앞선다.
- 열람 상한 `통제기술`을 주거나 빼면 `SY-AUTH-ADMIN` 알림을 보안감사 그룹에 보낸다.
- 외부직원(작업자 행, 또는 외부직원이 구성원인 그룹 행)에게 `doc.ext_max_grade`(사내)보다 높은 상한을 주는 저장은 거절한다.
- 변경은 권한 변경 기록(`데이터권한`)에 변경 전·후로 남는다. 이 화면은 `SYSADMIN`만 연다(8.6절).
- 구현이 더한 것(12절): 시스템 그룹(`SYSADMIN`·`AUDIT`)의 행은 seed로만 바뀐다(8.6절을 데이터 권한에도 적용). 같은 대상의 같은
  공장 행(공장 종류), 같은 대상의 등급 행(등급 종류)은 하나만 둔다(판정이 행 하나만 보는 일을 막는다).
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.errors import Conflict, Errors, Invalid
from plant_common.screen import F, Screen, ScreenContext, Sheet, Tab, check_updated_at, screen

from ...md.models import MdPlant, MdWorker
from ..admin_services import notify_auth_admin, require_sysadmin
from ..models import SyDataAuth, SyUserGroup, SyUserGroupMember
from ..services import auth_log, env_code, grade_level, is_ext_worker
from ._common import audit_cols, fill_audit, truth

PID = "01-10"
CONTROLLED = "통제기술"
TARGET_OPTIONS = [{"value": "group", "label": "그룹"}, {"value": "worker", "label": "작업자"}]
SYSTEM_MSG = "시스템 그룹({cd})의 데이터 권한은 seed로만 바뀝니다."
NOTIFY_FAIL = "보안감사(AUDIT) 알림(SY-AUTH-ADMIN)을 보내지 못했습니다."

_TARGET = [
    F("data_auth_seq", "데이터권한", "int", hidden=True),
    F("target_kind", "대상구분", "select", options=TARGET_OPTIONS, default="group", key_edit=True, width=80),
    F("target_seq", "대상", "help", help="auth_target", help_ctx=["target_kind"], required=True, key_edit=True, width=150),
]
PLANT_COLS = [
    *_TARGET,
    F("plant_seq", "공장", "help", help="plant", width=120),
    F("can_read", "읽기", "check", width=60),
    F("can_write", "쓰기", "check", width=60),
    F("remark", "비고", width=180),
    *audit_cols(),
]
GRADE_COLS = [
    *_TARGET,
    F("max_grade", "열람 상한 등급", "code", major="1511", required=True, width=110),
    F("remark", "비고", width=180),
    *audit_cols(),
]


def _label(s, kind: str, seq: int) -> tuple[str | None, str | None]:
    if kind == "worker":
        w = s.get(MdWorker, seq)
        return (w.emp_no, w.worker_name) if w else (None, None)
    g = s.get(SyUserGroup, seq)
    return (g.group_cd, g.group_name) if g else (None, None)


def _row(s, a: SyDataAuth) -> dict:
    kind = "worker" if a.worker_seq else "group"
    seq = a.worker_seq or a.group_seq
    cd, nm = _label(s, kind, seq)
    return {"data_auth_seq": a.data_auth_seq, "target_kind": kind, "target_seq": seq, "target_cd": cd, "target_nm": nm,
            "plant_seq": a.plant_seq, "can_read": bool(a.can_read), "can_write": bool(a.can_write),
            "max_grade": a.max_grade, "remark": a.remark}


@screen(PID)
class DataAuthScreen(Screen):
    module = "sy"
    name = "데이터권한등록"
    kind = "입력"
    buttons = ["query", "save", "delete_row"]
    cond = [
        F("auth_kind", "데이터권한종류", "code", major="1527", required=True),
        F("group_seq", "권한그룹", "help", help="auth_group"),
        F("worker_seq", "작업자", "help", help="worker"),
    ]
    tabs = [Tab(id="plant", label="공장", blocks=["plant_auth"]), Tab(id="grade", label="등급", blocks=["grade_auth"])]
    sheets = [
        Sheet(id="plant_auth", label="공장", key=["data_auth_seq"], columns=PLANT_COLS),
        Sheet(id="grade_auth", label="등급", key=["data_auth_seq"], columns=GRADE_COLS),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        require_sysadmin(ctx, "데이터권한등록")
        s = ctx.session
        kind = code_name(cond.get("auth_kind"), session=s)
        q = select(SyDataAuth).where(SyDataAuth.auth_kind == cond["auth_kind"]).order_by(SyDataAuth.data_auth_seq)
        gs, ws = cond.get("group_seq"), cond.get("worker_seq")
        if gs and ws:
            q = q.where((SyDataAuth.group_seq == gs) | (SyDataAuth.worker_seq == ws))
        elif gs:
            q = q.where(SyDataAuth.group_seq == gs)
        elif ws:
            q = q.where(SyDataAuth.worker_seq == ws)
        objs = list(s.scalars(q))
        rows = fill_audit(s, [_row(s, a) for a in objs], objs)
        sid = "plant_auth" if kind == "공장" else "grade_auth"
        other = "grade_auth" if sid == "plant_auth" else "plant_auth"
        if sid == "plant_auth":
            from ....lookups import fill_help

            fill_help(s, rows, "plant_seq", "plant")
        return {"head": None, "sheets": {sid: {"rows": rows}, other: {"rows": []}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        require_sysadmin(ctx, "데이터권한등록")
        s = ctx.session
        errs = Errors()
        notes = {"needed": False, "ok": False}
        n = self._save_sheet(s, "공장", "plant_auth", sheets.get("plant_auth", []), errs, notes)
        n += self._save_sheet(s, "등급", "grade_auth", sheets.get("grade_auth", []), errs, notes)
        errs.raise_if_any()
        s.flush()
        msg = f"저장했습니다({n}건)." if n else "바뀐 내용이 없습니다."
        if notes["needed"] and not notes["ok"]:
            msg += " " + NOTIFY_FAIL
        return {"key": None, "message": msg}

    def _target(self, s, r: dict, sid: str, i: int, errs: Errors):
        """(대상구분, 대상 키, 그룹 또는 작업자). 틀리면 오류를 더하고 None."""
        kind = r.get("target_kind") or "group"
        seq = r.get("target_seq")
        if kind not in ("group", "worker"):
            errs.add(sid, i, "target_kind", "대상구분은 그룹 또는 작업자입니다.")
            return None
        obj = (s.get(SyUserGroup, seq) if kind == "group" else s.get(MdWorker, seq)) if seq else None
        if obj is None:
            errs.add(sid, i, "target_seq", "없는 그룹·작업자입니다." if seq else "대상은 필수 항목입니다.")
            return None
        if kind == "group" and obj.is_system:
            raise Conflict(SYSTEM_MSG.format(cd=obj.group_cd))
        return kind, seq, obj

    def _external(self, s, kind: str, obj) -> bool:
        if kind == "worker":
            return is_ext_worker(obj)
        q = (select(MdWorker).join(SyUserGroupMember, SyUserGroupMember.worker_seq == MdWorker.worker_seq)
             .where(SyUserGroupMember.group_seq == obj.group_seq))
        return any(is_ext_worker(w) for w in s.scalars(q))

    def _dup(self, s, kind_cd: str, kind: str, seq: int, plant_seq, exclude: int | None, plant_kind: bool) -> bool:
        q = select(SyDataAuth).where(SyDataAuth.auth_kind == kind_cd)
        q = q.where(SyDataAuth.worker_seq == seq) if kind == "worker" else q.where(SyDataAuth.group_seq == seq)
        if plant_kind:
            q = q.where(SyDataAuth.plant_seq.is_(None) if plant_seq is None else SyDataAuth.plant_seq == plant_seq)
        if exclude is not None:
            q = q.where(SyDataAuth.data_auth_seq != exclude)
        return s.scalars(q).first() is not None

    def _save_sheet(self, s, kind_name: str, sid: str, rows: list[dict], errs: Errors, notes: dict) -> int:
        kind_cd = code("1527", kind_name, session=s)
        plant_kind = kind_name == "공장"
        n = 0
        seen: set[tuple] = set()
        for i, r in enumerate(rows):
            st = r.get("_state")
            if st not in ("A", "U", "D"):
                continue
            if st == "A":
                t = self._target(s, r, sid, i, errs)
                if t is None:
                    continue
                kind, seq, obj = t
                a = SyDataAuth(auth_kind=kind_cd, group_seq=seq if kind == "group" else None,
                               worker_seq=seq if kind == "worker" else None)
                before = None
            else:
                a = s.get(SyDataAuth, r.get("data_auth_seq")) if r.get("data_auth_seq") else None
                if a is None or a.auth_kind != kind_cd:
                    errs.add(sid, i, "target_seq", "이미 지워졌거나 없는 행입니다. 다시 조회하십시오.")
                    continue
                kind = "worker" if a.worker_seq else "group"
                seq = a.worker_seq or a.group_seq
                obj = s.get(MdWorker, seq) if kind == "worker" else s.get(SyUserGroup, seq)
                if kind == "group" and obj is not None and obj.is_system:
                    raise Conflict(SYSTEM_MSG.format(cd=obj.group_cd))
                before = self._values(a)
            cd, nm = _label(s, kind, seq)
            if st == "D":
                self._log(s, "삭제", a, kind, cd, before, None)
                self._notify_grade(s, kind_name, before, None, cd, notes)
                s.delete(a)
                n += 1
                continue
            if st == "U":
                check_updated_at(a, r.get("updated_at"))
            new = self._read(s, sid, r, i, errs, plant_kind=plant_kind)
            if new is None:
                continue
            if self._dup(s, kind_cd, kind, seq, new.get("plant_seq"), a.data_auth_seq, plant_kind) or \
                    (kind, seq, new.get("plant_seq")) in seen:
                errs.add(sid, i, "plant_seq" if plant_kind else "target_seq",
                         "같은 대상의 같은 공장 행이 이미 있습니다." if plant_kind else "이 대상의 등급 상한 행이 이미 있습니다.")
                continue
            seen.add((kind, seq, new.get("plant_seq")))
            if not plant_kind and self._external(s, kind, obj):
                ext_max = env_code("doc.ext_max_grade", None, session=s) or code("1511", "사내", session=s)
                if grade_level(new["max_grade"], session=s) > grade_level(ext_max, session=s):
                    errs.add(sid, i, "max_grade", f"외부직원에게는 {code_name(ext_max, session=s)}보다 높은 열람 상한을 줄 수 없습니다.")
                    continue
            for k, v in new.items():
                setattr(a, k, v)
            if st == "A":
                s.add(a)
                s.flush()
            after = self._values(a)
            if st == "U" and after == before:
                continue
            self._log(s, "추가" if st == "A" else "수정", a, kind, cd, before, after)
            self._notify_grade(s, kind_name, before, after, cd, notes)
            n += 1
        return n

    def _read(self, s, sid: str, r: dict, i: int, errs: Errors, *, plant_kind: bool) -> dict | None:
        if plant_kind:
            plant_seq = r.get("plant_seq")
            if plant_seq is not None and s.get(MdPlant, plant_seq) is None:
                errs.add(sid, i, "plant_seq", "없는 공장입니다.")
                return None
            wr = truth(r.get("can_write"))
            return {"plant_seq": plant_seq, "can_write": wr, "can_read": truth(r.get("can_read")) or wr,
                    "max_grade": None, "remark": r.get("remark") or None}
        return {"plant_seq": None, "can_read": False, "can_write": False, "max_grade": r["max_grade"],
                "remark": r.get("remark") or None}

    def _values(self, a: SyDataAuth) -> dict:
        return {"plant_seq": a.plant_seq, "can_read": bool(a.can_read), "can_write": bool(a.can_write),
                "max_grade": code_name(a.max_grade) if a.max_grade else None, "remark": a.remark}

    def _log(self, s, work: str, a: SyDataAuth, kind: str, cd: str | None, before, after) -> None:
        auth_log(s, work, "데이터권한", group_seq=a.group_seq, target_worker_seq=a.worker_seq,
                 detail={"auth_kind": code_name(a.auth_kind, session=s), "target_kind": kind, "target_cd": cd,
                         "before": before, "after": after})

    def _notify_grade(self, s, kind_name: str, before, after, cd: str | None, notes: dict) -> None:
        """통제기술 상한을 주거나 빼면 `SY-AUTH-ADMIN`(5.10절)."""
        if kind_name != "등급":
            return
        was = bool(before and before["max_grade"] == CONTROLLED)
        now = bool(after and after["max_grade"] == CONTROLLED)
        if was == now:
            return
        notes["needed"] = True
        ok = notify_auth_admin(s, {"kind": "통제기술 상한", "work": "부여" if now else "해제", "target_cd": cd},
                               f"SY-AUTH-ADMIN:grade:{cd}:{now}:{clock.now().isoformat()}")
        notes["ok"] = notes["ok"] or ok


_ = Invalid
