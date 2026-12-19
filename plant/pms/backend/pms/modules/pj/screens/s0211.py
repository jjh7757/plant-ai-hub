"""02-11 변경비교 (설계서 02 5.4절, 7.14절) — 프로젝트 안 화면. 메뉴 `PIN08`(협력업체는 못 연다). 읽기 전용.

안내문 "계획을 저장할 때마다 그 시점 계획이 보관됩니다". `비교일`(예전) 콤보 · `기준일`(지금) 콤보 · `비교` · `보관된 시점 n개`.

## 조회  요청 `{cond: {pjt_seq(필수), base_snap_seq?, compare_snap_seq?, changed_only?}}`

02-12 히스토리의 [변경비교로 보기]가 `{pjt_seq, base_snap_seq, compare_snap_seq}`를 넘긴다. `base_snap_seq`(기준일=지금)가 비면 `현재`, `compare_snap_seq`(비교일=예전)가 비면 가장 최근 스냅샷.
`changed_only`(바뀐 행만, 기본 켬)를 끄면 바뀌지 않은 행도 `change_cd`가 빈 채로 온다. 같은 시점끼리는 422. 스냅샷이 없으면 `head.no_snapshots`가 참이고 행이 없다.

| 응답 | 뜻 |
|---|---|
| `head` | `{pjt_seq, pjt_name, base{snap_seq, label, …}, compare{…}, summary{added, deleted, changed, project_plan_to_delta, ship[…]}, snapshots[list_snapshots 줄], snapshot_count, notice, no_snapshots}` — 콤보의 줄은 `snapshots[].label`(`2026-12-14 17:40 · 변경계획 저장(BL01) · 김도윤`), 기준일 콤보의 맨 위는 `현재` |
| 시트 `rows` | 열: `change_cd`(변경: 추가됨·삭제됨·변경됨, 코드 2012)·`disp_id`·`task_name_base/_cmp`·`task_type_cd_base/_cmp`·`plan_days_…`·`plan_from_…`·`plan_to_…`·`act_from_…`·`act_to_…`·`done_rate_…`·`assignee_text_…`·`pred_text_…`(`_base` = 기준일, `_cmp` = 비교일). `changed_fields`(숨은 열)에 든 칸을 노란 바탕으로 칠한다(`task_name`·`task_type_cd`·`plan_days`·`plan_from`·`plan_to`·`act_from`·`act_to`·`done_rate`·`assignee_text`·`pred_keys`(= 선행작업 열)·`parent_key`) |
| 시트 `ship` | 호기 출하 마일스톤 변화 `{unit_seq, erp_unit_no, base_plan_to, compare_plan_to, delta_days}` |
"""

from __future__ import annotations

from plant_common.errors import Invalid
from plant_common.screen import F, ScreenContext, Sheet, screen

from ....screenbase import PmsScreen
from ..common import mf_units, project_of
from ..inner import PJT_COND, need_project
from ..snapshot import _side, compare_snapshots, list_snapshots

PAIRS = [("task_name", "작업명", "text"), ("task_type_cd", "작업유형", "code"), ("plan_days", "기간", "int"), ("plan_from", "계획시작", "date"),
         ("plan_to", "계획완료", "date"), ("act_from", "실적시작", "date"), ("act_to", "실적완료", "date"), ("done_rate", "완료율", "rate"),
         ("assignee_text", "담당자", "text"), ("pred_text", "선행작업", "text")]


def _cols() -> list[F]:
    cols = [F("pjt_seq", "프로젝트", "int", hidden=True), F("task_key", "작업 키", hidden=True), F("changed_fields", "바뀐 칸", hidden=True),
            F("change_cd", "변경", "code", major="2012", readonly=True, width=70), F("disp_id", "ID", "int", readonly=True, width=50)]
    for name, label, typ in PAIRS:
        kw = {"major": "2004"} if typ == "code" else {}
        for suf, who in (("_base", "기준"), ("_cmp", "비교")):
            cols.append(F(name + suf, f"{label}({who})", typ, readonly=True, width=110, **kw))
    return cols


@screen("02-11")
class SnapshotCompareScreen(PmsScreen):
    module = "pj"
    menu_cd = "PIN08"
    in_menu = True
    name = "변경비교"
    kind = "조회"
    buttons = ["query"]
    cond = [PJT_COND, F("base_snap_seq", "기준일", "int"), F("compare_snap_seq", "비교일", "int"), F("changed_only", "바뀐 행만", "check", default=True)]
    sheets = [Sheet(id="rows", label="변경비교", key=["task_key"], columns=_cols(), editable=False, row_add=False, row_delete=False),
              Sheet(id="ship", label="호기 출하 마일스톤", key=["unit_seq"], columns=[
                  F("unit_seq", "호기", "int", hidden=True), F("erp_unit_no", "호기번호", readonly=True), F("base_plan_to", "기준일 계획완료", "date", readonly=True),
                  F("compare_plan_to", "비교일 계획완료", "date", readonly=True), F("delta_days", "변화(일)", "int", readonly=True)],
                    editable=False, row_add=False, row_delete=False)]

    def _flat(self, pjt_seq: int, change_cd, key, base, cmp, name, changed, disp) -> dict:
        row = {"pjt_seq": pjt_seq, "task_key": key, "changed_fields": changed, "change_cd": change_cd, "disp_id": disp}
        for n, _l, _t in PAIRS:
            row[n + "_base"] = (base or {}).get(n)
            row[n + "_cmp"] = (cmp or {}).get(n)
        row["task_name_base"] = name if base else None
        if not base:
            row["task_name_cmp"] = name
        return row

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        pjt_seq = int(cond["pjt_seq"])
        need_project(ctx, pjt_seq, "PJ_VIEW")
        p = project_of(s, pjt_seq)
        snaps = list_snapshots(s, pjt_seq=pjt_seq)
        head = {"pjt_seq": pjt_seq, "pjt_name": p.pjt_name, "snapshots": snaps, "snapshot_count": len(snaps), "no_snapshots": not snaps,
                "notice": "계획을 저장할 때마다 그 시점 계획이 보관됩니다", "base": None, "compare": None, "summary": None}
        if not snaps:
            return {"head": head, "sheets": {"rows": {"rows": []}, "ship": {"rows": []}}}
        base = int(cond["base_snap_seq"]) if cond.get("base_snap_seq") else None
        cmp_ = int(cond["compare_snap_seq"]) if cond.get("compare_snap_seq") else snaps[0]["snap_seq"]
        if base == cmp_:
            raise Invalid("같은 시점끼리는 비교할 수 없습니다.")
        res = compare_snapshots(s, pjt_seq=pjt_seq, base_snap_seq=base, compare_snap_seq=cmp_)
        head.update(base=res["base"], compare=res["compare"], summary=res["summary"])
        rows = []
        changed_keys = set()
        for r in res["rows"]:
            changed_keys.add(r["task_key"])
            rows.append(self._flat(pjt_seq, r["change_cd"], r["task_key"], r["base"], r["compare"], r["task_name"], r["changed_fields"], r["disp_id"]))
        if cond.get("changed_only", True) is False:
            _h, brows = _side(s, pjt_seq, base)
            _h, crows = _side(s, pjt_seq, cmp_)
            cby = {r["task_key"]: r for r in crows}
            for r in brows:
                if r["task_key"] not in changed_keys and r["task_key"] in cby:
                    rows.append(self._flat(pjt_seq, None, r["task_key"], r, cby[r["task_key"]], r["task_name"], [], r["disp_id"]))
            rows.sort(key=lambda r: r["disp_id"] or 0)
        units = {u["unit_seq"]: u.get("erp_unit_no") for u in mf_units(s, pjt_seq)}
        ship = [{**x, "erp_unit_no": units.get(x["unit_seq"])} for x in res["summary"]["ship"]]
        return {"head": head, "sheets": {"rows": {"rows": rows}, "ship": {"rows": ship}}}
