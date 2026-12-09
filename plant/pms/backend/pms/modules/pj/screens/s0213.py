"""02-13 표준 STAGE 관리 (설계서 02 5.5절, 3.3절, 8.1절 `SET06`) — 설정 화면. 메뉴 `SET06`. **저장은 `SYSADMIN` 권한그룹만**, PMO는 읽기만(01 8.1절 "(읽기)").

두 표를 한 화면에 둔다.

| 시트 | 뜻 |
|---|---|
| `stages` 표준 STAGE | 순서(`stage_order`)·STAGE 이름·게이트 코드·게이트 이름·주 담당 부서·설명·사용. `in_use`(읽기 전용)는 프로젝트나 템플릿에 한 번이라도 쓰인 STAGE. 위로·아래로는 화면 앱이 `stage_order`를 바꿔 보낸다 |
| `type_stage` 프로젝트유형별 STAGE | 행 = 프로젝트유형(`pj_type`), 열 = STAGE. 열은 응답의 `columns`로 오는 `stage_{stage_seq}` 체크 칸이다(정의의 열은 고정 칸뿐). 끝에 기본 템플릿(`default_tmpl_seq`, 선택지는 행의 `tmpl_options`) |

규칙(서버가 지킨다): 한 번이라도 쓰인 STAGE는 지울 수 없고 `사용`만 끈다(409 `stage_in_use`) / STAGE 이름·게이트 코드는 유일 / 이름을 바꾸면 모든 프로젝트·템플릿의 STAGE 행 이름이 따라 바뀐다(행이 `stage_seq`로 가리키므로) /
순서를 바꿔도 이미 만든 프로젝트의 WBS 순서는 그대로 / 프로젝트유형은 여기서 더할 수 있다(자체 투자 등. 행 추가) / 기본 템플릿은 그 유형의 `사용` 템플릿이어야 한다.
저장 요청은 시트 `stages`·`type_stage`의 바뀐 행(`_state` A·U·D). 삭제 → 수정 → 추가 순서로 처리한다. 머리 `can_edit`가 거짓이면 읽기 전용이다. 저장은 감사 기록(`시스템설정변경`)에 남는다.
"""

from __future__ import annotations

from sqlalchemy import func, select

from plant_common.codes import code
from plant_common.errors import Conflict, Errors, Forbidden
from plant_common.screen import F, Head, ScreenContext, Sheet, screen
from plant_common.screen.model import Field

from ....screenbase import PmsScreen
from ...sy.access import in_group
from ...sy.services import audit
from ..models import PjType, WbStage, WbTemplate, WbTypeStage
from ..tmpl_edit import used_stage_seqs

STAGE_COLS = [
    F("stage_seq", "STAGE", "int", hidden=True),
    F("stage_order", "순서", "int", width=50),
    F("stage_name", "STAGE 이름", required=True, width=130),
    F("gate_code", "게이트 코드", required=True, width=90),
    F("gate_name", "게이트 이름", required=True, width=150),
    F("main_dept_seq", "주 담당 부서", "help", help="dept", width=130),
    F("description", "설명", width=240),
    F("use_yn", "사용", "check", width=50),
    F("in_use", "쓰임", "check", readonly=True, width=50),
]
TYPE_COLS = [
    F("type_seq", "프로젝트유형", "int", hidden=True),
    F("type_name", "프로젝트유형", required=True, width=200),
    F("kind_cd", "구분", "code", major="2003", width=90),
    F("use_yn", "사용", "check", width=50),
    F("default_tmpl_seq", "기본 템플릿", "int", width=90),
]


@screen("02-13")
class StageScreen(PmsScreen):
    module = "pj"
    menu_cd = "SET06"
    in_menu = True
    name = "표준 STAGE 관리"
    kind = "설정"
    buttons = ["query", "save"]
    excel_pjt_field = None
    head = Head(key=[], fields=[F("can_edit", "편집 권한", "check", readonly=True)])
    sheets = [
        Sheet(id="stages", label="표준 STAGE", key=["stage_seq"], columns=STAGE_COLS, editable=True, row_add=True, row_delete=True),
        Sheet(id="type_stage", label="프로젝트유형별 STAGE", key=["type_seq"], columns=TYPE_COLS, editable=True, row_add=True, row_delete=False),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        used = used_stage_seqs(s)
        stages = list(s.scalars(select(WbStage).order_by(WbStage.stage_order, WbStage.stage_seq)))
        srows = [{"stage_seq": x.stage_seq, "stage_order": x.stage_order, "stage_name": x.stage_name, "gate_code": x.gate_code, "gate_name": x.gate_name,
                  "main_dept_seq": x.main_dept_seq, "description": x.description, "use_yn": bool(x.use_yn), "in_use": x.stage_seq in used} for x in stages]
        from ....lookups import fill_help

        fill_help(s, srows, "main_dept_seq", "dept")
        picked: dict[int, set[int]] = {}
        for ts in s.scalars(select(WbTypeStage)):
            picked.setdefault(ts.type_seq, set()).add(ts.stage_seq)
        used_t = code("2011", "사용", session=s)
        tmpls: dict[int, list] = {}
        for t in s.scalars(select(WbTemplate).where(WbTemplate.status_cd == used_t).order_by(WbTemplate.tmpl_name, WbTemplate.ver)):
            tmpls.setdefault(t.type_seq, []).append({"tmpl_seq": t.tmpl_seq, "label": f"{t.tmpl_name} v{t.ver}"})
        trows = []
        for t in s.scalars(select(PjType).order_by(PjType.type_seq)):
            row = {"type_seq": t.type_seq, "type_name": t.type_name, "kind_cd": t.kind_cd, "use_yn": bool(t.use_yn), "default_tmpl_seq": t.default_tmpl_seq,
                   "erp_type_cd": t.erp_type_cd, "is_auto_created": bool(t.is_auto_created), "tmpl_options": tmpls.get(t.type_seq, [])}
            for x in stages:
                row[f"stage_{x.stage_seq}"] = x.stage_seq in picked.get(t.type_seq, set())
            trows.append(row)
        cols = list(TYPE_COLS) + [Field(name=f"stage_{x.stage_seq}", label=x.stage_name, type="check", width=70) for x in stages]
        return {"head": {"can_edit": in_group(s, ctx.user.user_seq, "SYSADMIN")},
                "sheets": {"stages": {"rows": srows}, "type_stage": {"rows": trows, "columns": cols}}}

    # ---------------------------------------------------------------- 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        if not in_group(s, ctx.user.user_seq, "SYSADMIN"):
            raise Forbidden("표준 STAGE는 시스템 관리자만 고칠 수 있습니다. PMO는 읽기만 됩니다.")
        errs = Errors()
        st_rows = sheets.get("stages", [])
        used = used_stage_seqs(s)
        n_del = n_up = n_add = 0
        for i, r in enumerate(st_rows):
            if r.get("_state") != "D":
                continue
            x = s.get(WbStage, int(r["stage_seq"])) if r.get("stage_seq") else None
            if x is None:
                continue
            if x.stage_seq in used:
                raise Conflict(f"'{x.stage_name}'은(는) 프로젝트나 템플릿에 쓰여 지울 수 없습니다. 사용만 끄십시오.", code="stage_in_use")
            for ts in s.scalars(select(WbTypeStage).where(WbTypeStage.stage_seq == x.stage_seq)):
                s.delete(ts)
            s.delete(x)
            n_del += 1
        s.flush()
        # 이름·게이트 코드 유일성: 저장 뒤의 상태로 본다
        final: dict[int | str, tuple[str, str]] = {x.stage_seq: (x.stage_name, x.gate_code) for x in s.scalars(select(WbStage))}
        for i, r in enumerate(st_rows):
            if r.get("_state") not in ("A", "U"):
                continue
            key = r.get("stage_seq") if r.get("_state") == "U" else f"new{i}"
            old = final.get(key, (None, None))
            final[key] = ((r.get("stage_name") or "").strip() or old[0], (r.get("gate_code") or "").strip() or old[1])
        for field, idx, label in (("name", 0, "STAGE 이름"), ("gate", 1, "게이트 코드")):
            seen: dict[str, int | str] = {}
            for i, r in enumerate(st_rows):
                if r.get("_state") not in ("A", "U"):
                    continue
                key = r.get("stage_seq") if r.get("_state") == "U" else f"new{i}"
                v = final[key][idx]
                other = [k for k, val in final.items() if k != key and val[idx] == v]
                if other:
                    errs.add("stages", i, "stage_name" if field == "name" else "gate_code", f"{label}이(가) 겹칩니다: {v}")
        errs.raise_if_any()
        top = s.scalar(select(func.max(WbStage.stage_order))) or 0
        for r in st_rows:
            st = r.get("_state")
            if st == "U":
                x = s.get(WbStage, int(r["stage_seq"]))
                if x is None:
                    continue
                for k in ("stage_order", "stage_name", "gate_code", "gate_name", "main_dept_seq", "description"):
                    if k in r:
                        setattr(x, k, (r[k].strip() if isinstance(r[k], str) else r[k]) or (None if k in ("main_dept_seq", "description") else getattr(x, k)))
                if "use_yn" in r:
                    x.use_yn = bool(r["use_yn"])
                n_up += 1
            elif st == "A":
                top += 1
                s.add(WbStage(stage_order=r.get("stage_order") or top, stage_name=r["stage_name"].strip(), gate_code=r["gate_code"].strip(),
                              gate_name=r["gate_name"].strip(), main_dept_seq=r.get("main_dept_seq"), description=r.get("description") or None,
                              use_yn=bool(r.get("use_yn", True))))
                n_add += 1
        s.flush()
        # 프로젝트유형별 STAGE
        stages = [x.stage_seq for x in s.scalars(select(WbStage))]
        used_t = code("2011", "사용", session=s)
        for i, r in enumerate(sheets.get("type_stage", [])):
            st = r.get("_state")
            if st not in ("A", "U"):
                continue
            if st == "A":
                if not (r.get("type_name") or "").strip():
                    errs.add("type_stage", i, "type_name", "프로젝트유형 이름은 필수입니다.")
                    continue
                t = PjType(type_name=r["type_name"].strip(), kind_cd=r.get("kind_cd") or None, use_yn=bool(r.get("use_yn", True)), is_auto_created=False)
                s.add(t)
                s.flush()
            else:
                t = s.get(PjType, int(r["type_seq"]))
                if t is None:
                    continue
                if (r.get("type_name") or "").strip():
                    t.type_name = r["type_name"].strip()
                if "kind_cd" in r:
                    t.kind_cd = r["kind_cd"] or None
                if "use_yn" in r:
                    t.use_yn = bool(r["use_yn"])
            if r.get("default_tmpl_seq"):
                tm = s.get(WbTemplate, int(r["default_tmpl_seq"]))
                if tm is None or tm.type_seq != t.type_seq or tm.status_cd != used_t:
                    errs.add("type_stage", i, "default_tmpl_seq", "기본 템플릿은 그 프로젝트유형의 `사용` 템플릿이어야 합니다.")
                    continue
                t.default_tmpl_seq = tm.tmpl_seq
            elif "default_tmpl_seq" in r:
                t.default_tmpl_seq = None
            if any(f"stage_{x}" in r for x in stages):
                want = {x for x in stages if r.get(f"stage_{x}")}
                for ts in s.scalars(select(WbTypeStage).where(WbTypeStage.type_seq == t.type_seq)):
                    if ts.stage_seq not in want:
                        s.delete(ts)
                have = set(s.scalars(select(WbTypeStage.stage_seq).where(WbTypeStage.type_seq == t.type_seq)))
                for x in want - have:
                    s.add(WbTypeStage(type_seq=t.type_seq, stage_seq=x))
        errs.raise_if_any()
        s.flush()
        audit("시스템설정변경", "wb_stage", None, "표준 STAGE 관리 저장", after={"추가": n_add, "수정": n_up, "삭제": n_del}, session=s)
        return {"key": {}, "message": f"저장했습니다. (STAGE 추가 {n_add}, 수정 {n_up}, 삭제 {n_del})"}
