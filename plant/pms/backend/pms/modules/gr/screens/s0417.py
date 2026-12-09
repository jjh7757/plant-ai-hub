"""04-17 산출물 종류 관리 (설계서 04 3.5·5.16절, 8.1절) — 설정 > 산출물 종류 관리. 메뉴 `SET09`(시스템 관리자와 PMO만).

시트 `kinds`: 산출물 종류 ★ · 권장 STAGE · 기본 등급 ★ · 기본 출처 ★ · 평가 대상 · 허용 확장자 · 정렬 · 사용. 버튼 [추가]·[삭제]·[저장](틀의 기본).

규칙 [자체]: 산출물 종류 이름은 회사 안에서 유일하다. 기본 출처가 `라이선서 제공`이면 기본 등급은 통제기술이다(7.10절). 허용 확장자는 쉼표로 이은 글이고(비우면 설정 `dv.allow_ext`)
실행 파일 확장자는 넣을 수 없다(7.13절). 산출물 글이나 02의 작업·템플릿 작업(`deliv_kind_seq`)이 가리키는 종류는 지우지 않고 `사용` 해제만 한다(409). 게이트 심사 보고서를
만드는 `게이트 심사 보고서` 종류는 지울 수 없다. 해제된 종류는 새 등록·작업 지정 목록(코드도움 `dv_kind`)에 나오지 않는다. 저장은 01 감사 기록(`시스템설정변경`)에 남는다.
"""

from __future__ import annotations

import re

from sqlalchemy import func, select

from plant_common.codes import code
from plant_common.errors import Conflict, Errors, NotFound
from plant_common.screen import F, ScreenContext, Sheet, screen

from ....lookups import fill_help
from ....screenbase import PmsScreen
from ...pj.models import WbTask, WbTemplateTask
from ...sy.services import audit, grade_level
from ..models import DvDoc, DvKind
from ..services import EXECUTABLE_EXT

COLS = [
    F("kind_seq", "산출물 종류 키", "int", hidden=True), F("kind_name", "산출물 종류", required=True, width=200),
    F("stage_seq", "권장 STAGE", "help", help="dv_stage", width=120),
    F("def_sec_grade", "기본 등급", "code", major="1008", required=True, width=90), F("def_data_origin", "기본 출처", "code", major="1009", required=True, width=100),
    F("need_eval", "평가 대상", "check", width=70), F("allow_ext", "허용 확장자", width=200), F("sort_no", "정렬", "int", width=60),
    F("is_used", "사용", "check", width=50, default=True), F("in_use", "사용 중(글·작업)", "check", readonly=True, hidden=True),
]
_EXT = re.compile(r"^[a-z0-9]{1,10}$")
REPORT_KIND = "게이트 심사 보고서"


def refs(s, kind_seq: int) -> int:
    """이 종류를 가리키는 산출물 글·02 작업·템플릿 작업 수(지운 글도 센다)."""
    return ((s.scalar(select(func.count()).select_from(DvDoc).where(DvDoc.kind_seq == kind_seq)) or 0)
            + (s.scalar(select(func.count()).select_from(WbTask).where(WbTask.deliv_kind_seq == kind_seq)) or 0)
            + (s.scalar(select(func.count()).select_from(WbTemplateTask).where(WbTemplateTask.deliv_kind_seq == kind_seq)) or 0))


def clean_ext(text: str | None) -> tuple[str | None, str | None]:
    """허용 확장자 글 → (정리한 글, 오류 문장). 소문자, 점·공백 제거, 중복 제거."""
    if not text or not str(text).strip():
        return None, None
    items = list(dict.fromkeys(x.strip().lower().lstrip(".") for x in re.split(r"[,\s]+", str(text)) if x.strip()))
    for x in items:
        if not _EXT.match(x):
            return None, f"확장자 '{x}'가 맞지 않습니다. 영문·숫자만 쉼표로 이어 쓰십시오."
        if x in EXECUTABLE_EXT:
            return None, f"실행 파일(.{x})은 허용할 수 없습니다."
    return ",".join(items)[:200], None


@screen("04-17")
class DelivKindScreen(PmsScreen):
    module = "gr"
    menu_cd = "SET09"
    in_menu = True
    name = "산출물 종류 관리"
    kind = "설정"
    buttons = ["query", "save"]
    sheets = [Sheet(id="kinds", label="산출물 종류", key=["kind_seq"], columns=COLS)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        rows = []
        for k in s.scalars(select(DvKind).order_by(DvKind.sort_no, DvKind.kind_seq)):
            rows.append({"kind_seq": k.kind_seq, "kind_name": k.kind_name, "stage_seq": k.stage_seq, "def_sec_grade": k.def_sec_grade,
                         "def_data_origin": k.def_data_origin, "need_eval": bool(k.need_eval), "allow_ext": k.allow_ext, "sort_no": k.sort_no,
                         "is_used": bool(k.is_used), "in_use": refs(s, k.kind_seq) > 0})
        fill_help(s, rows, "stage_seq", "dv_stage")
        return {"head": None, "sheets": {"kinds": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = Errors()
        licensor = None
        done = {"추가": 0, "수정": 0, "삭제": 0}
        for i, r in enumerate(sheets.get("kinds", [])):
            st = r.get("_state")
            if st == "D":
                k = s.get(DvKind, int(r.get("kind_seq") or 0))
                if k is None:
                    continue
                if k.kind_name == REPORT_KIND:
                    raise Conflict("게이트 심사 보고서 종류는 지울 수 없습니다. 사용 해제만 할 수 있습니다.")
                if refs(s, k.kind_seq):
                    raise Conflict(f"'{k.kind_name}'은(는) 산출물이나 작업이 가리키고 있어 지울 수 없습니다. 사용 해제만 할 수 있습니다.")
                s.delete(k)
                done["삭제"] += 1
                continue
            if st not in ("A", "U"):
                continue
            name = (r.get("kind_name") or "").strip()
            if not name:
                errs.add("kinds", i, "kind_name", "산출물 종류를 넣으십시오.")
                continue
            if len(name) > 100:
                errs.add("kinds", i, "kind_name", "산출물 종류는 100자까지 쓸 수 있습니다.")
                continue
            licensor = licensor or code("1009", "라이선서 제공", session=s)
            if r.get("def_data_origin") == licensor and grade_level(r.get("def_sec_grade"), session=s) < 4:
                errs.add("kinds", i, "def_sec_grade", "기본 출처가 라이선서 제공이면 기본 등급은 통제기술이어야 합니다(7.10절).")
                continue
            ext, bad = clean_ext(r.get("allow_ext"))
            if bad:
                errs.add("kinds", i, "allow_ext", bad)
                continue
            stage = int(r["stage_seq"]) if r.get("stage_seq") not in (None, "") else None
            sort_no = int(r["sort_no"]) if r.get("sort_no") not in (None, "") else None
            vals = dict(kind_name=name, stage_seq=stage, def_sec_grade=r.get("def_sec_grade"), def_data_origin=r.get("def_data_origin"),
                        need_eval=bool(r.get("need_eval")), allow_ext=ext, is_used=bool(r.get("is_used", True)))
            dup = s.scalars(select(DvKind).where(DvKind.kind_name == name)).first()
            if st == "A":
                if dup is not None:
                    errs.add("kinds", i, "kind_name", f"'{name}' 종류가 이미 있습니다.")
                    continue
                top = s.scalar(select(func.max(DvKind.sort_no))) or 0
                s.add(DvKind(sort_no=sort_no if sort_no is not None else top + 1, **vals))
                done["추가"] += 1
            else:
                k = s.get(DvKind, int(r.get("kind_seq") or 0))
                if k is None:
                    raise NotFound("산출물 종류를 찾을 수 없습니다. 다시 조회하십시오.")
                if dup is not None and dup.kind_seq != k.kind_seq:
                    errs.add("kinds", i, "kind_name", f"'{name}' 종류가 이미 있습니다.")
                    continue
                for a, b in vals.items():
                    setattr(k, a, b)
                if sort_no is not None:
                    k.sort_no = sort_no
                done["수정"] += 1
            s.flush()
        errs.raise_if_any("입력값을 확인하십시오.")
        if any(done.values()):
            audit("시스템설정변경", "dv_kind", None, "산출물 종류 관리 저장", after=done, session=s)
        return {"message": f"저장했습니다(추가 {done['추가']}, 수정 {done['수정']}, 삭제 {done['삭제']}).", "key": None}
