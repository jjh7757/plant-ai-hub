"""03-12 공정별패널등록 (MES 03 5.24절, 3.3절, 5.2절, 6.4절 `pp_panel_map`, 7.19절, 8.1·8.2절) — 설정 화면.

- 조회조건 공장★. 시트: 공정(`md_proc`), 자리(`3508`), 패널코드, 담당 문서(회색), 패널명(회색), 순서, 사용, 비고(+ 최종작업자·최종작업일시).
- 규칙: ① 한 공정의 한 자리에 **사용 중인** 패널은 하나다(두 행을 켜면 422). ② 패널을 끄면 그 공정의 POP ⑥(또는 ⑦)은 빈 카드가 된다. 용접 공정의 공정완료 판단은
  패널이 꺼져도 04 `wo_weld_done`을 본다(`WD_WELD`를 끄면 저장 메시지로 알린다). ③ 바꾼 내용은 01 데이터 변경 기록에 남는다(`audited('pp_panel_map')`).
  ④ `SYSADMIN`만 저장한다(기능 `PP.PANEL.SET`, 다른 그룹은 읽기만 — 8.1절).
- 패널코드는 `@pop_panel`로 **등록된 것만** 고를 수 있다(5.2절). 화면 틀에 이 종류의 코드도움이 없어 `select`로 만들고, 정의(`definition()`)를 요청 때마다
  등록 목록으로 채운다. 패널의 자리(`@pop_panel`의 `slot`)와 시트의 자리가 다르면 422(예: `WD_WELD`는 작업조건 자리 패널이다). 담당 문서는 등록된 값을 넣는다.
- 새 행의 공정·자리는 저장한 뒤 바꿀 수 없다(고치려면 사용을 끄고 새 행을 넣는다). 지우기 버튼은 없다(끄기만 있다).
- 등록되지 않은 패널코드가 든 행(코드가 바뀌었거나 그 문서가 아직 없을 때)도 목록에는 보이고 패널명이 `(등록 안 됨)`이다.
"""

from __future__ import annotations

from plant_common.errors import Conflict, Errors, Forbidden, Invalid
from plant_common.screen import F, Option, Screen, ScreenContext, Sheet, check_updated_at, screen
from sqlalchemy import select

from ...md.models import MdProc
from ...md.screens._common import audit_cols, fill_audit
from ...sy import services as _sy
from ...sy.job_services import audited
from .. import services as pps
from ..models import PpPanelMap
from ._common import need_read_plant, need_write_plant, plant_cond, truth

FUNC = "PP.PANEL.SET"
NAMES = {"PP_CUT": "절단 패널", "WD_WELD": "용접 패널", "HT_PWHT": "PWHT 패널", "QI_POINT": "검사 포인트 패널", "QI_NDE": "검사 패널", "QI_HYDRO": "수압 패널"}

audited("pp_panel_map")  # 5.24절 규칙 ③

COLS = [
    F("map_seq", "패널 지정", "int", hidden=True),
    F("plant_seq", "공장", "int", hidden=True, default="@cond.plant_seq"),
    F("proc_seq", "공정", "help", help="proc", required=True, key_edit=True, width=150),
    F("slot", "자리", "code", major="3508", required=True, key_edit=True, width=90),
    F("panel_cd", "패널코드", "select", required=True, options=[], width=130),
    F("owner_doc", "담당 문서", readonly=True, width=70),
    F("panel_name", "패널명", readonly=True, width=140),
    F("sort_no", "순서", "int", width=60),
    F("use_yn", "사용", "check", default=True, width=60),
    F("remark", "비고", width=260),
    *audit_cols(),
    F("updated_at", "수정 시각", "datetime", readonly=True, hidden=True),
]


def panel_options() -> list[Option]:
    return [Option(value=cd, label=f"{cd} {NAMES.get(cd, '')}".strip()) for cd in sorted(pps.PANELS)]


def panel_name(cd: str) -> str:
    return NAMES.get(cd, cd) if cd in pps.PANELS else "(등록 안 됨)"


@screen("03-12")
class PanelMapScreen(Screen):
    module = "pp"
    name = "공정별패널등록"
    kind = "설정"
    cond = [plant_cond(required=True)]
    sheets = [Sheet(id="map", label="공정별 패널", key=["map_seq"], columns=COLS, editable=True, row_add=True, row_delete=False)]

    def definition(self):
        d = super().definition()
        for sh in d.sheets:
            sh.columns = [F(c.name, c.label, c.type, **{k: v for k, v in c.model_dump(exclude={"name", "label", "type"}, exclude_none=True).items()
                                                        if k != "options"}, options=panel_options()) if c.name == "panel_cd" else c for c in sh.columns]
        return d

    # ------------------------------------------------------------ 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        plant = cond.get("plant_seq")
        if plant is None:
            raise Invalid("공장을 고르십시오.")
        need_read_plant(ctx, plant)
        maps = list(s.scalars(select(PpPanelMap).where(PpPanelMap.plant_seq == plant)))
        procs = {p.proc_seq: p for p in s.scalars(select(MdProc).where(MdProc.proc_seq.in_({m.proc_seq for m in maps} or {-1})))}
        maps.sort(key=lambda m: (procs[m.proc_seq].sort_no if m.proc_seq in procs else 0, procs[m.proc_seq].proc_cd if m.proc_seq in procs else "", m.slot,
                                 m.sort_no, m.map_seq))
        rows = [{"map_seq": m.map_seq, "plant_seq": m.plant_seq, "proc_seq": m.proc_seq, "proc_cd": procs[m.proc_seq].proc_cd if m.proc_seq in procs else None,
                 "proc_nm": procs[m.proc_seq].proc_name if m.proc_seq in procs else None, "slot": m.slot, "panel_cd": m.panel_cd, "owner_doc": m.owner_doc,
                 "panel_name": panel_name(m.panel_cd), "sort_no": m.sort_no, "use_yn": m.use_yn, "remark": m.remark, "updated_at": m.updated_at}
                for m in maps]
        fill_audit(s, rows, maps)
        return {"head": None, "sheets": {"map": {"rows": rows}}}

    # ------------------------------------------------------------ 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = [r for r in sheets.get("map", []) if r.get("_state") in ("A", "U", "D")]
        if not rows:
            return {"key": None, "message": "저장할 내용이 없습니다."}
        if not _sy.has_func(ctx.user, FUNC, session=s):
            raise Forbidden("공정별 패널을 저장할 권한(PP.PANEL.SET)이 없습니다.")
        errs = Errors()
        plan: list[tuple[int, dict, PpPanelMap | None, int]] = []
        for i, r in enumerate(rows):
            if r["_state"] == "D":
                raise Conflict("공정별 패널은 지우지 않습니다. 사용을 끄십시오.")
            if r["_state"] == "A":
                plant = r.get("plant_seq")
                need_write_plant(ctx, plant)
                if s.get(MdProc, r.get("proc_seq")) is None:
                    errs.add("map", i, "proc_seq", "없는 공정입니다.")
                if not r.get("slot") or _sy.code_name(r["slot"], session=s) not in pps.PANEL_SLOTS:
                    errs.add("map", i, "slot", "자리를 고르십시오(작업조건·품질검사).")
                plan.append((i, r, None, plant))
            else:
                obj = s.get(PpPanelMap, r.get("map_seq")) if r.get("map_seq") else None
                if obj is None:
                    errs.add("map", i, "panel_cd", "이미 없어졌거나 없는 행입니다. 다시 조회하십시오.")
                    continue
                need_write_plant(ctx, obj.plant_seq)
                check_updated_at(obj, r.get("updated_at"))
                if (r.get("proc_seq") not in (None, obj.proc_seq)) or (r.get("slot") not in (None, obj.slot)):
                    errs.add("map", i, "proc_seq", "저장한 뒤에는 공정·자리를 바꿀 수 없습니다. 사용을 끄고 새 행을 넣으십시오.")
                plan.append((i, r, obj, obj.plant_seq))
        errs.raise_if_any("입력값을 확인하십시오.")

        seen: set[tuple[int, int, str]] = set()
        in_plan = [o.map_seq for _, _, o, _ in plan if o is not None]  # 이 요청에서 바뀌는 행은 DB 값이 아니라 요청 값으로 본다
        warns: list[str] = []
        for i, r, obj, plant in plan:
            cd = (r.get("panel_cd") or "").strip()
            spec = pps.get_panel(cd)
            if spec is None:
                errs.add("map", i, "panel_cd", f"등록되지 않은 패널코드입니다({cd or '비어 있음'}). 등록된 패널만 고를 수 있습니다.")
                continue
            proc_seq = obj.proc_seq if obj else r["proc_seq"]
            slot = obj.slot if obj else r["slot"]
            if spec.slot != _sy.code_name(slot, session=s):
                errs.add("map", i, "panel_cd", f"{cd}은(는) {spec.slot} 자리의 패널입니다.")
                continue
            use = truth(r.get("use_yn")) if "use_yn" in r else (obj.use_yn if obj else True)
            if use:
                dup = s.scalars(select(PpPanelMap.map_seq).where(PpPanelMap.plant_seq == plant, PpPanelMap.proc_seq == proc_seq, PpPanelMap.slot == slot,
                                                                  PpPanelMap.use_yn == True,  # noqa: E712
                                                                  PpPanelMap.map_seq.not_in(in_plan or [-1]))).first()
                if dup is not None or (plant, proc_seq, slot) in seen:
                    errs.add("map", i, "use_yn", "한 공정의 한 자리에 사용 중인 패널은 하나입니다. 다른 행의 사용을 먼저 끄십시오.")
                    continue
                seen.add((plant, proc_seq, slot))
            elif obj is not None and obj.use_yn and spec.panel_cd == "WD_WELD":
                warns.append("용접 패널을 꺼도 용접 공정의 공정완료 판단은 04 이음 완료(wo_weld_done)를 봅니다.")
        errs.raise_if_any("입력값을 확인하십시오.")

        for i, r, obj, plant in plan:
            spec = pps.get_panel((r.get("panel_cd") or "").strip())
            use = truth(r.get("use_yn")) if "use_yn" in r else (obj.use_yn if obj else True)
            sort_no = r.get("sort_no") if r.get("sort_no") not in (None, "") else (obj.sort_no if obj else 0)
            remark = (r.get("remark") or "").strip() or None
            if obj is None:
                s.add(PpPanelMap(plant_seq=plant, proc_seq=r["proc_seq"], slot=r["slot"], panel_cd=spec.panel_cd, owner_doc=spec.owner_doc,
                                 sort_no=sort_no, use_yn=use, remark=remark))
            else:
                obj.panel_cd, obj.owner_doc, obj.sort_no, obj.use_yn, obj.remark = spec.panel_cd, spec.owner_doc, sort_no, use, remark
            s.flush()
        off = [r for i, r, obj, p in plan if not (truth(r.get("use_yn")) if "use_yn" in r else True)]
        msg = f"저장했습니다({len(plan)}건)."
        if off:
            msg += " 사용을 끈 공정의 POP ⑥·⑦ 자리는 빈 카드가 됩니다."
        if warns:
            msg += " " + " ".join(dict.fromkeys(warns))
        return {"key": None, "message": msg}
