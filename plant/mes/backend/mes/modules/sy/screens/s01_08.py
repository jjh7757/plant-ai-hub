"""01-08 사용자그룹등록 (MES 01 5.8절, 3.5·8.6절) — 탭 둘, 탭마다 왼쪽 목록이 다르다(화면 정의 규격 2.5절).

- 탭 [그룹별]: 왼쪽 시트 `group`(그룹 목록, 고칠 수 있다). 행을 고르면 `key={group_seq}`, `from="group"`으로 다시 조회해
  머리와 오른쪽 시트 `member`(구성원)를 준다.
- 탭 [작업자별]: 왼쪽 시트 `worker`(읽기 전용), 오른쪽 시트 `wgroup`(모든 그룹, 선택 칸 = 구성원 여부). 행을 고르면 `key={worker_seq}`,
  `from="worker"`.
- 머리는 두 탭이 같이 쓴다(둘 다 숨김 칸): 그룹별이면 `group_seq`, 작업자별이면 `worker_seq`만 채운다. 저장 요청은 머리로 탭을 안다.
- 규칙(5.8절): 외부직원은 `외부직원 허용` 그룹에만 넣는다. 시스템 그룹(`SYSADMIN`, `AUDIT`)은 지우거나 이름을 바꿀 수 없다.
  `SYSADMIN`·`AUDIT` 구성원 변경은 `SY-AUTH-ADMIN` 알림을 보안감사 그룹에 보낸다. 자기 자신을 `SYSADMIN`에서
  뺄 수 없고 마지막 사람도 뺄 수 없다. 모든 변경은 권한 변경 기록(`그룹구성원`·`그룹`)에 남는다. 이 화면은 `SYSADMIN`만 연다(8.6절).
- 구현이 더한 것(같은 규칙을 지키려는 것, 12절): 시스템 그룹에는 `외부직원 허용`을 켤 수 없다. 외부직원 구성원이 있는 그룹의
  `외부직원 허용`은 끌 수 없다. 구성원·권한이 남은 그룹은 지울 수 없다(남은 행이 그룹을 가리키므로). 퇴직자는 구성원이 될 수 없다(4.3절).
"""

from __future__ import annotations

import re

from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code_name
from plant_common.errors import Conflict, Errors, NotFound
from plant_common.screen import F, Head, Layout, Screen, ScreenContext, Sheet, Tab, check_updated_at, screen

from ....lookups import fill_help
from ...md.models import MdCrew, MdCrewMember, MdDept, MdWorker
from ..admin_services import ensure_sysadmin_remains, is_notify_group, is_retired, notify_auth_admin, require_sysadmin
from ..models import (
    SyDataAuth, SyGroupFuncAuth, SyGroupMenuAuth, SyProgExcept, SyUserGroup, SyUserGroupMember,
)
from ..services import auth_log, is_ext_worker
from ._common import audit_cols, fill_audit, truth

PID = "01-08"
_GROUP_CD = re.compile(r"^\S{1,20}$")
NOTIFY_FAIL = "보안감사(AUDIT) 알림(SY-AUTH-ADMIN)을 보내지 못했습니다."

GROUP_COLS = [
    F("group_seq", "그룹", "int", hidden=True),
    F("group_cd", "그룹코드", required=True, key_edit=True, width=100),
    F("group_name", "그룹명", required=True, width=130),
    F("allow_ext", "외부직원 허용", "check", width=80),
    F("pop_group", "POP 그룹", "check", width=70),
    F("is_system", "시스템", "check", readonly=True, width=60),
    F("sort_order", "순서", "int", width=50),
    F("remark", "비고", width=160),
    *audit_cols(),
]
MEMBER_COLS = [
    F("worker_seq", "작업자", "help", help="worker", required=True, key_edit=True, width=100),
    F("emp_no", "사번", readonly=True, width=90),
    F("dept_nm", "부서", readonly=True, width=110),
    F("crew_nm", "주 작업반", readonly=True, width=110),
    F("emp_kind", "내/외부사원유형", "code", major="2001", readonly=True, width=90),
    F("created_at", "추가일시", "datetime", readonly=True, width=140),
]
WORKER_COLS = [
    F("worker_seq", "작업자", "int", hidden=True),
    F("emp_no", "사번", readonly=True, width=90),
    F("worker_name", "성명", readonly=True, width=90),
    F("dept_nm", "부서", readonly=True, width=110),
]
WGROUP_COLS = [
    F("group_seq", "그룹", "int", hidden=True),
    F("sel", "선택", "check", width=50),
    F("group_cd", "그룹코드", readonly=True, width=100),
    F("group_name", "그룹명", readonly=True, width=140),
]


def _dept_names(s, cds: set[str]) -> dict[str, str]:
    if not cds:
        return {}
    return {cd: nm for cd, nm in s.execute(select(MdDept.dept_cd, MdDept.dept_name).where(MdDept.dept_cd.in_(cds)))}


def _primary_crews(s, worker_seqs: set[int]) -> dict[int, str]:
    """오늘 기준 주 작업반 이름."""
    if not worker_seqs:
        return {}
    t = clock.today()
    q = (select(MdCrewMember.worker_seq, MdCrew.crew_name).join(MdCrew, MdCrew.crew_seq == MdCrewMember.crew_seq)
         .where(MdCrewMember.worker_seq.in_(worker_seqs), MdCrewMember.is_primary == True,  # noqa: E712
                MdCrewMember.from_date <= t, (MdCrewMember.to_date.is_(None)) | (MdCrewMember.to_date >= t)))
    return {w: nm for w, nm in s.execute(q)}


def _group_row(g: SyUserGroup) -> dict:
    return {c.name: getattr(g, c.name, None) for c in GROUP_COLS if c.name not in ("updated_by_nm",)}


@screen(PID)
class UserGroupScreen(Screen):
    module = "sy"
    name = "사용자그룹등록"
    kind = "입력"
    buttons = ["new", "query", "save", "delete_row"]
    layout = Layout(left=["group"], left_width=520)
    head = Head(key=["group_seq"], fields=[F("group_seq", "그룹", "int", hidden=True),
                                           F("worker_seq", "작업자", "int", hidden=True)])
    tabs = [
        Tab(id="g", label="그룹별", blocks=["member"], left=["group"]),
        Tab(id="w", label="작업자별", blocks=["wgroup"], left=["worker"]),
    ]
    sheets = [
        Sheet(id="group", label="그룹", key=["group_seq"], columns=GROUP_COLS, select_query=True),
        Sheet(id="member", label="구성원", key=["worker_seq"], columns=MEMBER_COLS),
        Sheet(id="worker", label="작업자", key=["worker_seq"], columns=WORKER_COLS, editable=False, row_add=False,
              row_delete=False, select_query=True),
        Sheet(id="wgroup", label="그룹", key=["group_seq"], columns=WGROUP_COLS, row_add=False, row_delete=False),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        require_sysadmin(ctx, "사용자그룹등록")
        s = ctx.session
        if key and (ctx.query_from == "worker" or "worker_seq" in key):
            return self._open_worker(s, int(key["worker_seq"]))
        if key:
            return self._open_group(s, int(key["group_seq"]))
        groups = list(s.scalars(select(SyUserGroup).order_by(SyUserGroup.sort_order, SyUserGroup.group_cd)))
        grows = fill_audit(s, [_group_row(g) for g in groups], groups)
        workers = list(s.scalars(select(MdWorker).where(MdWorker.erp_deleted == False)  # noqa: E712
                                 .order_by(MdWorker.emp_no).limit(5000)))
        depts = _dept_names(s, {w.dept_cd for w in workers})
        wrows = [{"worker_seq": w.worker_seq, "emp_no": w.emp_no, "worker_name": w.worker_name,
                  "dept_nm": depts.get(w.dept_cd)} for w in workers]
        return {"head": None, "sheets": {"group": {"rows": grows}, "worker": {"rows": wrows}}}

    def _open_group(self, s, group_seq: int) -> dict:
        g = s.get(SyUserGroup, group_seq)
        if g is None:
            raise NotFound("그룹이 없습니다.")
        members = list(s.execute(select(SyUserGroupMember, MdWorker)
                                 .join(MdWorker, MdWorker.worker_seq == SyUserGroupMember.worker_seq)
                                 .where(SyUserGroupMember.group_seq == group_seq).order_by(MdWorker.emp_no)))
        depts = _dept_names(s, {w.dept_cd for _, w in members})
        crews = _primary_crews(s, {w.worker_seq for _, w in members})
        rows = [{"worker_seq": w.worker_seq, "emp_no": w.emp_no, "dept_nm": depts.get(w.dept_cd),
                 "crew_nm": crews.get(w.worker_seq), "emp_kind": w.emp_kind, "created_at": m.created_at}
                for m, w in members]
        fill_help(s, rows, "worker_seq", "worker")
        return {"head": {"group_seq": g.group_seq, "worker_seq": None}, "sheets": {"member": {"rows": rows}}}

    def _open_worker(self, s, worker_seq: int) -> dict:
        w = s.get(MdWorker, worker_seq)
        if w is None:
            raise NotFound("작업자가 없습니다.")
        mine = set(s.scalars(select(SyUserGroupMember.group_seq).where(SyUserGroupMember.worker_seq == worker_seq)))
        rows = [{"group_seq": g.group_seq, "sel": g.group_seq in mine, "group_cd": g.group_cd, "group_name": g.group_name}
                for g in s.scalars(select(SyUserGroup).order_by(SyUserGroup.sort_order, SyUserGroup.group_cd))]
        return {"head": {"group_seq": None, "worker_seq": w.worker_seq}, "sheets": {"wgroup": {"rows": rows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        require_sysadmin(ctx, "사용자그룹등록")
        s = ctx.session
        head = head or {}
        notes = {"notify": False, "needed": False}
        changed = self._save_groups(ctx, s, sheets.get("group", []))
        if sheets.get("member"):
            changed += self._save_members(ctx, s, head, sheets["member"], notes)
        if sheets.get("wgroup"):
            changed += self._save_wgroup(ctx, s, head, sheets["wgroup"], notes)
        msg = f"저장했습니다({changed}건)." if changed else "바뀐 내용이 없습니다."
        if notes["needed"] and not notes["notify"]:
            msg += " " + NOTIFY_FAIL
        key = ({"group_seq": head["group_seq"]} if head.get("group_seq") else
               ({"worker_seq": head["worker_seq"]} if head.get("worker_seq") else None))
        return {"key": key, "message": msg}

    # -- 그룹 정의 --
    def _save_groups(self, ctx, s, rows: list[dict]) -> int:
        todo = [(i, r) for i, r in enumerate(rows) if r.get("_state") in ("A", "U", "D")]
        errs = Errors()
        codes = {g.group_cd: g.group_seq for g in s.scalars(select(SyUserGroup))}
        new_codes: set[str] = set()
        for i, r in todo:
            if r["_state"] == "D":
                continue
            r["group_name"] = (r.get("group_name") or "").strip()
            if r["_state"] == "A":
                cd = (r.get("group_cd") or "").strip()
                r["group_cd"] = cd
                if not _GROUP_CD.match(cd):
                    errs.add("group", i, "group_cd", "그룹코드는 공백 없이 20자 이하여야 합니다.")
                elif cd in codes or cd in new_codes:
                    errs.add("group", i, "group_cd", f"그룹코드 {cd}이(가) 이미 있습니다.")
                new_codes.add(cd)
        errs.raise_if_any()
        for i, r in todo:
            st = r["_state"]
            if st == "A":
                nxt = int(s.scalar(select(func.max(SyUserGroup.sort_order))) or 0) + 10
                g = SyUserGroup(group_cd=r["group_cd"], group_name=r["group_name"], allow_ext=truth(r.get("allow_ext")),
                                pop_group=truth(r.get("pop_group")), is_system=False,
                                sort_order=r["sort_order"] if r.get("sort_order") is not None else nxt,
                                remark=r.get("remark") or None)
                s.add(g)
                s.flush()
                auth_log(s, "추가", "그룹", group_seq=g.group_seq,
                         detail={"대상": "그룹 정의", "group_cd": g.group_cd, "group_name": g.group_name,
                                 "allow_ext": g.allow_ext, "pop_group": g.pop_group})
                continue
            g = s.get(SyUserGroup, r.get("group_seq")) if r.get("group_seq") else None
            if g is None:
                raise NotFound("이미 지워졌거나 없는 그룹입니다. 다시 조회하십시오.")
            if st == "D":
                self._delete_group(s, g)
                continue
            check_updated_at(g, r.get("updated_at"))
            want_ext = truth(r.get("allow_ext"))
            if g.is_system and r["group_name"] != g.group_name:
                raise Conflict(f"시스템 그룹({g.group_cd})의 이름은 바꿀 수 없습니다.")
            if g.is_system and want_ext and not g.allow_ext:
                raise Conflict(f"시스템 그룹({g.group_cd})에는 '외부직원 허용'을 켤 수 없습니다.")
            if g.allow_ext and not want_ext:
                ext = self._external_member(s, g.group_seq)
                if ext:
                    raise Conflict(f"외부직원({ext})이 구성원이라 '외부직원 허용'을 끌 수 없습니다.")
            new = {"group_name": r["group_name"], "allow_ext": want_ext, "pop_group": truth(r.get("pop_group")),
                   "sort_order": r["sort_order"] if r.get("sort_order") is not None else g.sort_order,
                   "remark": r.get("remark") or None}
            changes = {k: [getattr(g, k), v] for k, v in new.items() if getattr(g, k) != v}
            for k, v in new.items():
                setattr(g, k, v)
            if changes:
                auth_log(s, "수정", "그룹", group_seq=g.group_seq, detail={"대상": "그룹 정의", "group_cd": g.group_cd, **changes})
        s.flush()
        return len(todo)

    def _delete_group(self, s, g: SyUserGroup) -> None:
        if g.is_system:
            raise Conflict(f"시스템 그룹({g.group_cd})은 지울 수 없습니다.")
        for label, model in (("구성원", SyUserGroupMember), ("프로세스 메뉴 권한", SyGroupMenuAuth), ("기능 권한", SyGroupFuncAuth),
                             ("예외 권한", SyProgExcept), ("데이터 권한", SyDataAuth)):
            if s.scalar(select(func.count()).select_from(model).where(model.group_seq == g.group_seq)):
                raise Conflict(f"{g.group_name} 그룹에 {label}이(가) 남아 있어 지울 수 없습니다. 먼저 비우십시오.")
        auth_log(s, "삭제", "그룹", group_seq=g.group_seq,
                 detail={"대상": "그룹 정의", "group_cd": g.group_cd, "group_name": g.group_name})
        s.delete(g)

    def _external_member(self, s, group_seq: int) -> str | None:
        q = (select(MdWorker).join(SyUserGroupMember, SyUserGroupMember.worker_seq == MdWorker.worker_seq)
             .where(SyUserGroupMember.group_seq == group_seq))
        for w in s.scalars(q):
            if is_ext_worker(w):
                return w.emp_no
        return None

    # -- 구성원 --
    def _add_member(self, s, g: SyUserGroup, w: MdWorker, block: str, i: int, field: str, errs: Errors, notes: dict) -> bool:
        if is_retired(w):
            errs.add(block, i, field, f"퇴직자({w.emp_no})는 그룹에 넣을 수 없습니다.")
            return False
        if is_ext_worker(w) and not g.allow_ext:
            errs.add(block, i, field, f"외부직원은 '외부직원 허용'이 켜진 그룹에만 넣을 수 있습니다({g.group_name}).")  # 5.8절
            return False
        if s.get(SyUserGroupMember, (g.group_seq, w.worker_seq)) is not None:
            errs.add(block, i, field, f"{w.emp_no}은(는) 이미 {g.group_name} 구성원입니다.")
            return False
        s.add(SyUserGroupMember(group_seq=g.group_seq, worker_seq=w.worker_seq))
        auth_log(s, "추가", "그룹구성원", group_seq=g.group_seq, target_worker_seq=w.worker_seq,
                 detail={"group_cd": g.group_cd, "emp_no": w.emp_no})
        self._notify(s, g, w, "추가", notes)
        return True

    def _remove_member(self, ctx, s, g: SyUserGroup, w: MdWorker, notes: dict) -> None:
        m = s.get(SyUserGroupMember, (g.group_seq, w.worker_seq))
        if m is None:
            return
        if g.group_cd == "SYSADMIN":
            ensure_sysadmin_remains(s, w.worker_seq, ctx.user)  # 5.8절
        auth_log(s, "삭제", "그룹구성원", group_seq=g.group_seq, target_worker_seq=w.worker_seq,
                 detail={"group_cd": g.group_cd, "emp_no": w.emp_no})
        self._notify(s, g, w, "삭제", notes)
        s.delete(m)
        s.flush()

    def _notify(self, s, g: SyUserGroup, w: MdWorker, work: str, notes: dict) -> None:
        if not is_notify_group(g):
            return
        notes["needed"] = True
        ok = notify_auth_admin(s, {"group_cd": g.group_cd, "work": work, "emp_no": w.emp_no, "worker_name": w.worker_name},
                               f"SY-AUTH-ADMIN:{g.group_seq}:{w.worker_seq}:{work}:{clock.now().isoformat()}")
        notes["notify"] = notes["notify"] or ok

    def _save_members(self, ctx, s, head: dict, rows: list[dict], notes: dict) -> int:
        g = s.get(SyUserGroup, head.get("group_seq")) if head.get("group_seq") else None
        if g is None:
            raise NotFound("왼쪽에서 그룹을 고르십시오.")
        errs = Errors()
        n = 0
        for i, r in enumerate(rows):
            st = r.get("_state")
            if st not in ("A", "D"):
                continue  # 구성원 행은 추가·삭제만 있다
            w = s.get(MdWorker, r.get("worker_seq")) if r.get("worker_seq") else None
            if w is None:
                errs.add("member", i, "worker_seq", "없는 작업자입니다.")
                continue
            if st == "A":
                n += self._add_member(s, g, w, "member", i, "worker_seq", errs, notes)
            else:
                try:
                    self._remove_member(ctx, s, g, w, notes)
                except Conflict as e:
                    errs.add("member", i, "worker_seq", e.message)
                    continue
                n += 1
        errs.raise_if_any()
        s.flush()
        return n

    def _save_wgroup(self, ctx, s, head: dict, rows: list[dict], notes: dict) -> int:
        w = s.get(MdWorker, head.get("worker_seq")) if head.get("worker_seq") else None
        if w is None:
            raise NotFound("왼쪽에서 작업자를 고르십시오.")
        errs = Errors()
        n = 0
        for i, r in enumerate(rows):
            if r.get("_state") not in ("U", "A"):
                continue
            g = s.get(SyUserGroup, r.get("group_seq")) if r.get("group_seq") else None
            if g is None:
                errs.add("wgroup", i, "group_cd", "없는 그룹입니다.")
                continue
            is_member = s.get(SyUserGroupMember, (g.group_seq, w.worker_seq)) is not None
            want = truth(r.get("sel"))
            if want and not is_member:
                n += self._add_member(s, g, w, "wgroup", i, "sel", errs, notes)
            elif is_member and not want:
                try:
                    self._remove_member(ctx, s, g, w, notes)
                except Conflict as e:
                    errs.add("wgroup", i, "sel", e.message)
                    continue
                n += 1
        errs.raise_if_any()
        s.flush()
        return n


_ = code_name
