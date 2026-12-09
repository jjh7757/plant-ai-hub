"""04-16 이음유형등록 (MES 04 5.24절, 3.3절, 6.5절) — 설정 화면.

위 시트 = 이음유형(약호·이름·용접 형태), 아래 시트 [기본 검사 요구] = 그 이음유형에서 이음을 만들 때 복사되는 검사 요구. 위 시트에서 행을 고르면
(`select_query`) 아래 시트만 다시 채운다(규격 2.6절 "위 시트와 아래 시트").

- 규칙: ① seed는 3.3절. ② 이음번호에 쓰인 약호는 바꿀 수 없다(행 오류 422), 쓰인 이음유형은 지울 수 없다(409, 사용 안 함으로 바꾼다).
  ③ 기본 검사 요구를 바꿔도 이미 만든 이음의 요구(`wd_joint_nde`)는 바뀌지 않는다(이 화면은 그 표를 건드리지 않는다).
  ④ 기능 `WD.JOINT.EDIT`. 바뀐 내용은 01 데이터 변경 기록(`wd_joint_type`·`wd_joint_type_nde`, 모델의 `__change_log__`)에 남는다.
- 새 이음유형과 그 검사 요구를 한 번에 저장할 수는 없다. 아래 시트의 행은 저장된 이음유형(`jt_seq`)에 붙는다.
"""

from __future__ import annotations

import re
from decimal import Decimal

from sqlalchemy import delete, func, select

from plant_common.errors import Conflict, Errors, Forbidden, Invalid
from plant_common.screen import F, Screen, ScreenContext, Sheet, apply, check_updated_at, save_rows, screen

from ....lookups import fill_help
from ...md.models import MdInspItem
from ...sy.services import code_name
from ..models import WdJoint, WdJointType, WdJointTypeNde
from ._common import MM, PCT, audit_cols, fill_audit, require_func

PID = "04-16"
ABBR = re.compile(r"^[A-Z]{2,4}$")

TYPE_COLS = [
    F("jt_seq", "이음유형", "int", hidden=True),
    F("jt_abbr", "약호", required=True, width=70),
    F("jt_name", "이음유형 이름", required=True, width=200),
    F("weld_form", "용접 형태", width=150),
    F("sort_no", "순서", "int", width=60),
    F("use_yn", "사용", "check", default=True, width=50),
    F("remark", "비고", width=200),
    *audit_cols(),
]
NDE_COLS = [
    F("jt_seq", "이음유형", "int", hidden=True),
    F("sort_no", "순서", "int", width=60),
    F("insp_item_seq", "방법", "help", help="wd_insp_item", required=True, width=160),
    F("extent_pct", "범위(%)", PCT, required=True, width=90),
    F("stage", "시점", "code", major="4508", required=True, width=90),
]


def type_used(s, jt_seq: int) -> bool:
    """이 이음유형으로 만든 이음(무효 포함)이 있는가 — 약호를 바꾸거나 지우지 못한다."""
    return s.scalars(select(WdJoint.joint_seq).where(WdJoint.jt_seq == jt_seq).limit(1)).first() is not None


@screen(PID)
class JointTypeScreen(Screen):
    module = "wd"
    name = "이음유형등록"
    kind = "설정"
    buttons = ["query", "save", "delete_row"]
    sheets = [
        Sheet(id="types", label="이음유형", key=["jt_seq"], columns=TYPE_COLS, select_query=True),
        Sheet(id="nde", label="기본 검사 요구", key=["jt_seq", "sort_no"], columns=NDE_COLS),
    ]

    # ---------------------------------------------------------------- 조회
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if key and key.get("jt_seq"):  # 위 시트에서 행을 고른 조회: 아래 시트만
            return {"sheets": {"nde": {"rows": self._nde(s, int(key["jt_seq"]))}}}
        objs = list(s.scalars(select(WdJointType).order_by(WdJointType.sort_no, WdJointType.jt_abbr)))
        rows = fill_audit(s, [{c.name: getattr(o, c.name) for c in TYPE_COLS if hasattr(o, c.name)} for o in objs], objs)
        out: dict = {"types": {"rows": rows}}
        if objs:
            out["nde"] = {"rows": self._nde(s, objs[0].jt_seq)}
        return {"sheets": out}

    @staticmethod
    def _nde(s, jt_seq: int) -> list[dict]:
        rows = [{"jt_seq": n.jt_seq, "sort_no": n.sort_no, "insp_item_seq": n.insp_item_seq, "extent_pct": n.extent_pct, "stage": n.stage}
                for n in s.scalars(select(WdJointTypeNde).where(WdJointTypeNde.jt_seq == jt_seq).order_by(WdJointTypeNde.sort_no))]
        return fill_help(s, rows, "insp_item_seq", "wd_insp_item")

    # ---------------------------------------------------------------- 저장
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        require_func(ctx, "WD.JOINT.EDIT", "이음유형 변경")
        self._save_types(s, sheets.get("types") or [])
        self._save_nde(s, sheets.get("nde") or [])
        return {"key": None, "message": "저장했습니다."}

    def _save_types(self, s, rows: list[dict]) -> None:
        if not rows:
            return
        existing = {t.jt_seq: t for t in s.scalars(select(WdJointType))}
        taken = {t.jt_abbr: t.jt_seq for t in existing.values()}
        seen: set[str] = set()

        def validate(row: dict, i: int, errs: Errors) -> None:
            abbr = (row.get("jt_abbr") or "").strip().upper()
            row["jt_abbr"] = abbr
            if not ABBR.match(abbr):
                errs.add("types", i, "jt_abbr", "약호는 영문 대문자 2~4자입니다.")
                return
            own = int(row["jt_seq"]) if row.get("jt_seq") else None
            if taken.get(abbr) not in (None, own) or abbr in seen:
                errs.add("types", i, "jt_abbr", f"이미 있는 약호입니다: {abbr}")
            seen.add(abbr)
            if own is not None and own in existing and existing[own].jt_abbr != abbr and type_used(s, own):
                errs.add("types", i, "jt_abbr", "이음번호에 쓰인 약호는 바꿀 수 없습니다.")
            if not (row.get("jt_name") or "").strip():
                errs.add("types", i, "jt_name", "이음유형 이름은 필수 항목입니다.")

        def after_apply(obj: WdJointType, row: dict, i: int) -> None:
            obj.jt_name = (obj.jt_name or "").strip()
            obj.weld_form = (obj.weld_form or "").strip()
            obj.remark = obj.remark or ""
            obj.use_yn = bool(obj.use_yn) if obj.use_yn is not None else True
            obj.sort_no = obj.sort_no or 0

        def before_delete(obj: WdJointType, i: int) -> None:
            if type_used(s, obj.jt_seq):
                raise Conflict(f"이음번호에 쓰인 이음유형 {obj.jt_abbr}은(는) 지울 수 없습니다. 사용 안 함으로 바꾸십시오.")
            s.execute(delete(WdJointTypeNde).where(WdJointTypeNde.jt_seq == obj.jt_seq))

        save_rows(s, WdJointType, rows, parent={}, fields=TYPE_COLS, block="types", serl=None, key=["jt_seq"], validate=validate,
                  after_apply=after_apply, before_delete=before_delete)

    def _save_nde(self, s, rows: list[dict]) -> None:
        if not rows:
            return
        errs = Errors()
        inspect_ok: dict[int, bool] = {}
        stage_names = {}
        for i, row in enumerate(rows):
            if row.get("_state") not in ("A", "U", "D"):
                continue
            jt = s.get(WdJointType, int(row["jt_seq"])) if row.get("jt_seq") else None
            if jt is None:
                errs.add("nde", i, "jt_seq", "먼저 이음유형을 저장하십시오. 검사 요구는 저장된 이음유형에 붙습니다.")
            if row["_state"] == "D":
                continue
            seq = row.get("insp_item_seq")
            if seq is not None:
                if seq not in inspect_ok:
                    inspect_ok[seq] = s.get(MdInspItem, int(seq)) is not None
                if not inspect_ok[seq]:
                    errs.add("nde", i, "insp_item_seq", "없는 검사항목입니다.")
            pct = row.get("extent_pct")
            if pct is not None and not (Decimal("0") < Decimal(str(pct)) <= Decimal("100")):
                errs.add("nde", i, "extent_pct", "범위(%)는 0보다 크고 100 이하입니다.")
        errs.raise_if_any()
        for i, row in enumerate(rows):
            state = row.get("_state")
            if state not in ("A", "U", "D"):
                continue
            jt_seq = int(row["jt_seq"])
            if state == "A":
                n = row.get("sort_no") or int(s.scalar(select(func.max(WdJointTypeNde.sort_no)).where(WdJointTypeNde.jt_seq == jt_seq)) or 0) + 1
                if s.get(WdJointTypeNde, (jt_seq, int(n))) is not None:
                    raise Invalid("이미 있는 순서입니다.", [self._fe(i, "sort_no", "이미 있는 순서입니다.")])
                obj = WdJointTypeNde(jt_seq=jt_seq, sort_no=int(n), insp_item_seq=int(row["insp_item_seq"]), extent_pct=Decimal(str(row["extent_pct"])),
                                     stage=row["stage"])
                s.add(obj)
                continue
            obj = s.get(WdJointTypeNde, (jt_seq, int(row.get("sort_no") or 0)))
            if obj is None:
                raise Invalid("이미 지워졌거나 없는 행입니다. 다시 조회하십시오.", [self._fe(i, "sort_no", "이미 지워졌거나 없는 행입니다.")])
            if state == "D":
                s.delete(obj)
            else:
                obj.insp_item_seq, obj.extent_pct, obj.stage = int(row["insp_item_seq"]), Decimal(str(row["extent_pct"])), row["stage"]
        s.flush()

    @staticmethod
    def _fe(i: int, field: str, msg: str):
        from plant_common.errors import FieldError

        return FieldError("nde", i, field, msg)
