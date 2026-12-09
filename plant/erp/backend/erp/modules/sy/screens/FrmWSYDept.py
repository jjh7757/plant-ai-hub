"""부서등록 (ERP 01 5.5절) — 왼쪽 부서 트리 + 오른쪽 부서 시트(규격 2.5절).

- 조회조건: 사업단위, 부서명, ☐종료부서포함(`include_ended`). 왼쪽 시트 `tree`는 사업단위 > 상위부서 > 부서를 깊이 순서로 늘어놓은 읽기 전용
  목록이다(`node_key`가 `B:{사업단위}`·`D:{부서}`). 행을 고르면 오른쪽 시트 `dept`가 그 사업단위의 부서, 또는 그 부서와 하위 부서로 좁혀진다.
  키 없는 조회는 왼쪽과 오른쪽을 모두 채운다(부서를 새로 넣으려면 먼저 목록이 있어야 한다).
- 시트: 부서코드★, 부서명★, 부서약명, 사업단위★, 상위부서, 사업자(비우면 사업단위의 사업자), 부서장, 시작일★, 종료일, 순서, 사용여부.
- 규칙: 코드 유일(7.6절). 상위부서는 순환할 수 없다. 종료일을 넣으려면 그 부서에 재직·휴직 사원과 사용 중인 하위 부서가 없어야 한다.
  부서는 지우지 않고 종료한다(삭제 요청은 거절). 저장하면 IF-GW-01·IF-PMS-01·IF-MES-01을 대기열에 쌓고(`hr/org_sync.py`),
  같은 트랜잭션에서 06의 코스트센터 처리를 부른다(`sy/org_services.cost_center_process`, 처음 저장 `생성`, 부서명·부서장 변경 `변경`,
  종료일 입력·사용여부 해제 `사용중지`). 06이 예외를 던지면 부서 저장도 되돌아간다.
- 설계서의 "재직 사원"은 재직구분 `재직`이지만 휴직 사원도 돌아올 곳이 부서라 `재직`과 `휴직`을 모두 센다.
"""

from __future__ import annotations

from sqlalchemy import func, or_, select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Errors, NotFound
from plant_common.screen import ChangeLog, F, Layout, Screen, ScreenContext, Sheet, save_rows, screen

from ....lookups import fill_help
from ...da.models import DaBizUnit, DaDept
from ...hr.models import HrEmp
from ...hr.org_sync import push_dept
from ..org_services import cost_center_process

TREE_COLS = [
    F("node_key", "노드", hidden=True),
    F("node_nm", "사업단위 / 부서", readonly=True, width=240),
    F("node_cd", "코드", readonly=True, width=70),
]
COLS = [
    F("dept_seq", "부서", "int", hidden=True),
    F("dept_cd", "부서코드", required=True, key_edit=True, width=80),
    F("dept_name", "부서명", required=True, width=140),
    F("dept_short", "부서약명", width=100),
    F("biz_unit_seq", "사업단위", "help", help="biz_unit", required=True, default="my_biz_unit", width=120),
    F("up_dept_seq", "상위부서", "help", help="dept", help_ctx=["biz_unit_seq"], width=120),
    F("biz_reg_seq", "사업자", "help", help="biz_reg", width=140),
    F("head_emp_seq", "부서장", "help", help="emp", width=100),
    F("begin_date", "시작일", "date", required=True, default="today", width=100),
    F("end_date", "종료일", "date", width=100),
    F("sort_order", "순서", "int", width=50),
    F("use_yn", "사용여부", "check", default=True, width=60),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


def _ended(d: DaDept, today) -> bool:
    return (d.end_date is not None and d.end_date < today) or not d.use_yn


def _children_map(depts: list[DaDept]) -> dict[int | None, list[DaDept]]:
    out: dict[int | None, list[DaDept]] = {}
    ids = {d.dept_seq for d in depts}
    for d in depts:
        out.setdefault(d.up_dept_seq if d.up_dept_seq in ids else None, []).append(d)
    for v in out.values():
        v.sort(key=lambda x: (x.sort_order if x.sort_order is not None else 9999, x.dept_cd))
    return out


def _walk(children: dict, parent: int | None, level: int = 0):
    for d in children.get(parent, []):
        yield d, level
        yield from _walk(children, d.dept_seq, level + 1)


@screen("FrmWSYDept")
class DeptScreen(Screen):
    name = "부서등록"
    kind = "입력"
    buttons = ["new", "query", "save"]  # 부서는 지우지 않고 종료한다
    layout = Layout(left=["tree"], left_width=300)
    cond = [
        F("biz_unit_seq", "사업단위", "help", help="biz_unit", default="my_biz_unit"),
        F("dept_name", "부서명"),
        F("include_ended", "종료부서포함", "check"),
    ]
    change_log = ChangeLog(tables=["da_dept"], key="dept_seq")
    sheets = [
        Sheet(id="tree", label="부서 트리", key=["node_key"], columns=TREE_COLS, editable=False, row_add=False,
              row_delete=False, select_query=True),
        Sheet(id="dept", label="부서", key=["dept_seq"], columns=COLS, row_delete=False),
    ]

    # ---------- 조회 ----------
    def _filtered(self, s, cond: dict) -> list[DaDept]:
        q = select(DaDept).order_by(DaDept.sort_order, DaDept.dept_cd)
        if cond.get("biz_unit_seq"):
            q = q.where(DaDept.biz_unit_seq == cond["biz_unit_seq"])
        if cond.get("dept_name"):
            q = q.where(DaDept.dept_name.contains(cond["dept_name"]))
        out = list(s.scalars(q))
        if not cond.get("include_ended"):
            today = clock.today()
            out = [d for d in out if not _ended(d, today)]
        return out

    def _dept_rows(self, s, depts: list[DaDept]) -> list[dict]:
        rows = [{c.name: getattr(d, c.name) for c in COLS} for d in depts]
        for kind, field in (("biz_unit", "biz_unit_seq"), ("dept", "up_dept_seq"), ("biz_reg", "biz_reg_seq"),
                            ("emp", "head_emp_seq")):
            fill_help(s, rows, field, kind)
        return rows

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        depts = self._filtered(s, cond)
        if key:
            node = str(key.get("node_key") or "")
            kind, _, raw = node.partition(":")
            if kind == "B":
                depts = [d for d in depts if d.biz_unit_seq == int(raw)]
            elif kind == "D":
                children = _children_map(depts)
                root = next((d for d in depts if d.dept_seq == int(raw)), None)
                if root is None:
                    raise NotFound("부서가 없습니다. 다시 조회하십시오.")
                depts = [root] + [d for d, _ in _walk(children, root.dept_seq)]
            else:
                raise NotFound("고른 노드를 알 수 없습니다.")
            return {"head": None, "sheets": {"dept": {"rows": self._dept_rows(s, depts)}}}
        bus = {b.biz_unit_seq: b for b in s.scalars(select(DaBizUnit).order_by(DaBizUnit.sort_order, DaBizUnit.biz_unit_cd))}
        tree = []
        for bu in bus.values():
            mine = [d for d in depts if d.biz_unit_seq == bu.biz_unit_seq]
            if cond.get("biz_unit_seq") and bu.biz_unit_seq != cond["biz_unit_seq"]:
                continue
            if not mine and (cond.get("dept_name") or not cond.get("include_ended") and not bu.use_yn):
                continue
            tree.append({"node_key": f"B:{bu.biz_unit_seq}", "node_nm": bu.biz_unit_name, "node_cd": bu.biz_unit_cd})
            for d, level in _walk(_children_map(mine), None):
                tree.append({"node_key": f"D:{d.dept_seq}", "node_nm": "　" * (level + 1) + d.dept_name,
                             "node_cd": d.dept_cd})
        ordered = []
        for bu in bus.values():
            ordered += [d for d, _ in _walk(_children_map([d for d in depts if d.biz_unit_seq == bu.biz_unit_seq]), None)]
        return {"head": None, "sheets": {"tree": {"rows": tree}, "dept": {"rows": self._dept_rows(s, ordered)}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = sheets.get("dept", [])
        all_depts = {d.dept_seq: d for d in s.scalars(select(DaDept))}
        parent_of = {seq: d.up_dept_seq for seq, d in all_depts.items()}
        for r in rows:  # 이번 요청의 상위부서 변경을 겹쳐 순환을 본다
            if r.get("_state") == "U" and r.get("dept_seq") in parent_of:
                parent_of[r["dept_seq"]] = r.get("up_dept_seq")
        ending = {r["dept_seq"] for r in rows if r.get("_state") == "U" and r.get("end_date") and r.get("dept_seq")}
        old: dict[int, dict] = {}
        seen: set[str] = set()
        active = [code("2003", "재직"), code("2003", "휴직")]

        def validate(row: dict, i: int, errs: Errors) -> None:
            st = row.get("_state")
            cd = (row.get("dept_cd") or "").strip()
            if st == "A" and cd:
                if s.scalars(select(DaDept.dept_seq).where(DaDept.dept_cd == cd)).first() or cd in seen:
                    errs.add("dept", i, "dept_cd", f"부서코드 {cd}가 이미 있습니다.")
                seen.add(cd)
            seq = row.get("dept_seq") if st == "U" else None
            if seq:
                cur = all_depts.get(seq)
                if cur is None:
                    errs.add("dept", i, "dept_seq", "이미 지워졌거나 없는 부서입니다. 다시 조회하십시오.")
                    return
                old[seq] = {"name": cur.dept_name, "head": cur.head_emp_seq, "end": cur.end_date, "use": bool(cur.use_yn)}
            if row.get("biz_unit_seq") and s.get(DaBizUnit, int(row["biz_unit_seq"])) is None:
                errs.add("dept", i, "biz_unit_seq", "없는 사업단위입니다.")
            up = row.get("up_dept_seq")
            if up:
                if up not in all_depts:
                    errs.add("dept", i, "up_dept_seq", "없는 상위부서입니다.")
                elif seq:
                    node, hops = up, 0
                    while node is not None and hops <= len(parent_of):
                        if node == seq:
                            errs.add("dept", i, "up_dept_seq", "상위부서가 순환합니다.")
                            break
                        node, hops = parent_of.get(node), hops + 1
            if row.get("head_emp_seq") and s.get(HrEmp, int(row["head_emp_seq"])) is None:
                errs.add("dept", i, "head_emp_seq", "없는 사원입니다.")
            b, e = row.get("begin_date"), row.get("end_date")
            if b and e and e < b:
                errs.add("dept", i, "end_date", "종료일은 시작일보다 앞설 수 없습니다.")
            if seq and e and old.get(seq, {}).get("end") != e:
                n_emp = s.scalar(select(func.count()).select_from(HrEmp).where(
                    HrEmp.work_status.in_(active), or_(HrEmp.dept_seq == seq, HrEmp.work_dept_seq == seq)))
                if n_emp:
                    errs.add("dept", i, "end_date", f"재직 사원 {n_emp}명이 있는 부서는 종료할 수 없습니다. 먼저 발령을 내십시오.")
                kids = [c for c in all_depts.values() if c.up_dept_seq == seq and c.use_yn and c.end_date is None
                        and c.dept_seq not in ending]
                if kids:
                    errs.add("dept", i, "end_date", f"하위 부서({kids[0].dept_name} 외 {len(kids) - 1}개)가 있는 부서는 종료할 수 없습니다."
                             if len(kids) > 1 else f"하위 부서({kids[0].dept_name})가 있는 부서는 종료할 수 없습니다.")

        def before_delete(d: DaDept, i: int) -> None:
            raise Conflict(f"부서 {d.dept_cd}는 지우지 않고 종료일을 넣어 종료합니다(문서가 부서를 참조합니다).")

        def after_apply(d: DaDept, row: dict, i: int) -> None:
            if d.biz_reg_seq is None and d.biz_unit_seq:
                bu = s.get(DaBizUnit, d.biz_unit_seq)
                d.biz_reg_seq = bu.biz_reg_seq if bu else None

        saved = save_rows(s, DaDept, rows, parent={}, fields=COLS, block="dept", serl=None, key=["dept_seq"],
                          validate=validate, before_delete=before_delete, after_apply=after_apply)
        s.flush()
        for d in saved:
            o = old.get(d.dept_seq)
            action = None
            if o is None:
                action = "생성"
            elif (d.end_date is not None and o["end"] is None) or (o["use"] and not d.use_yn):
                action = "사용중지"
            elif d.dept_name != o["name"] or d.head_emp_seq != o["head"] or (not o["use"] and d.use_yn) or \
                    (o["end"] is not None and d.end_date is None):
                action = "변경"
            if action:
                cost_center_process(s, d, action)
            push_dept(s, d)
        return {"key": None, "message": f"저장했습니다({len(saved)}건)."}
