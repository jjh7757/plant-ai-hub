"""01-08 코드 관리 (설계서 01 5.8절, 3.1·3.2절, 6.4절) — 왼쪽 대분류 + 오른쪽 소분류.

- 왼쪽 시트 `majors`(`select_query`, 읽기 전용): 대분류(4자리)·대분류명·담당 문서·고정·시스템·외부 원천·비고. 조회조건은 담당 문서와 대분류명(일부).
  `key` 없는 조회는 이 시트만, 행을 고르면 `key={major_cd}`로 오른쪽 `minors`만 준다.
- 오른쪽 시트 `minors`: 코드(7자리, 회색)·코드명·순서·사용·ERP 코드·숫자값·비고. `행 추가`·`행 삭제`·`저장`.
- 규칙: 1 대분류는 새로 만들지 않는다(각 문서가 seed로 넣는다) / 2 `고정` 대분류는 소분류를 더하거나 지울 수 없다. `시스템` 대분류는 코드명도 바꿀 수 없다 /
  3 소분류 코드는 저장 때 그 대분류의 다음 번호로 매긴다 — **끝 3자리 `999`(기타)는 건너뛰고 999를 뺀 가장 큰 번호 + 1**이다(998을 넘으면 거절).
  지우는 대신 `사용`을 끈다. 쓰인 적 없는 코드만 행 삭제할 수 있다(코드 칸에 거는 외래 키가 막고, 그 오류를 409 문장으로 바꾼다) /
  4 외부 원천이 있는 대분류(직급·직책)의 ERP 코드는 사람이 고칠 수 없다(동기화가 처음 보는 ERP 코드를 더한다, 7.6절).
- 시스템 대분류의 숫자값(예 보안등급 1~4)도 코드가 판정에 쓰는 값이라 이 화면에서 못 바꾼다(12절).
- 저장 뒤 공용 코드 캐시(`plant_common.codes.invalidate()`)와 보안등급 캐시를 비운다.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from plant_common import codes
from plant_common.errors import Conflict, Errors, NotFound
from plant_common.screen import F, Head, Layout, ScreenContext, Sheet, screen

from ....screenbase import PmsScreen
from ..admin import doc_options, next_minor_no
from ..models import SyCode, SyCodeMajor
from ..services import reset_grade_cache

MAJOR_COLS = [
    F("major_cd", "대분류", readonly=True, width=70),
    F("major_name", "대분류명", readonly=True, width=170),
    F("owner_doc", "담당 문서", readonly=True, width=70),
    F("fixed_yn", "고정", "check", readonly=True, width=50),
    F("system_yn", "시스템", "check", readonly=True, width=60),
    F("ext_source", "외부 원천", readonly=True, width=90),
    F("remark", "비고", readonly=True, width=240),
]
MINOR_COLS = [
    F("code_cd", "코드", readonly=True, width=90),
    F("major_cd", "대분류", hidden=True, readonly=True),
    F("code_name", "코드명", required=True, width=170),
    F("sort_no", "순서", "int", width=60),
    F("use_yn", "사용", "check", default=True, width=50),
    F("ext_cd", "ERP 코드", width=90),
    F("num_val", "숫자값", "int", width=70),
    F("remark", "비고", width=220),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


def _same(a, b) -> bool:
    if isinstance(a, bool) or isinstance(b, bool):
        return bool(a) == bool(b)
    return (a if a not in ("",) else None) == (b if b not in ("",) else None)


@screen("01-08")
class CodeScreen(PmsScreen):
    module = "sy"
    menu_cd = "SET05"
    in_menu = True
    name = "코드 관리"
    kind = "입력"
    buttons = ["query", "save", "delete_row"]
    layout = Layout(left=["majors"], left_width=520)
    head = Head(key=["major_cd"], fields=[
        F("major_cd", "대분류", hidden=True),
        F("major_name", "대분류명", readonly=True),
        F("fixed_yn", "고정", "check", readonly=True),
        F("system_yn", "시스템", "check", readonly=True),
        F("ext_source", "외부 원천", readonly=True),
    ])
    cond = [F("owner_doc", "담당 문서", "select", options=doc_options()), F("major_name", "대분류명")]
    sheets = [
        Sheet(id="majors", label="대분류", key=["major_cd"], columns=MAJOR_COLS, editable=False, row_add=False, row_delete=False,
              select_query=True),
        Sheet(id="minors", label="소분류", key=["code_cd"], columns=MINOR_COLS),
    ]

    # ---------- 조회 ----------
    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if not key:
            q = select(SyCodeMajor).order_by(SyCodeMajor.major_cd)
            if cond.get("owner_doc"):
                q = q.where(SyCodeMajor.owner_doc == cond["owner_doc"])
            name = (cond.get("major_name") or "").strip()
            if name:
                q = q.where(SyCodeMajor.major_name.contains(name))
            rows = [{c.name: getattr(m, c.name) for c in MAJOR_COLS} for m in s.scalars(q)]
            return {"head": None, "sheets": {"majors": {"rows": rows}}}
        m = s.get(SyCodeMajor, str(key.get("major_cd") or ""))
        if m is None:
            raise NotFound("대분류가 없습니다.")
        rows = [{c.name: getattr(x, c.name) for c in MINOR_COLS} for x in s.scalars(
            select(SyCode).where(SyCode.major_cd == m.major_cd).order_by(SyCode.sort_no, SyCode.code_cd))]
        head = {"major_cd": m.major_cd, "major_name": m.major_name, "fixed_yn": bool(m.fixed_yn), "system_yn": bool(m.system_yn),
                "ext_source": m.ext_source}
        return {"head": head, "sheets": {"minors": {"rows": rows}}}

    # ---------- 저장 ----------
    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        rows = [(i, r) for i, r in enumerate(sheets.get("minors", [])) if r.get("_state") in ("A", "U", "D")]
        if not rows:
            return {"key": None, "message": "바뀐 내용이 없습니다."}
        # 저장 대상 대분류: 머리의 `major_cd`(왼쪽에서 고른 것). 머리가 없으면 행의 코드 앞 4자리
        cd = (head or {}).get("major_cd") or next((r.get("major_cd") or (r.get("code_cd") or "")[:4] for _, r in rows if r.get("major_cd") or r.get("code_cd")), "")
        m = s.get(SyCodeMajor, str(cd)) if cd else None
        if m is None:
            raise NotFound("왼쪽에서 대분류를 먼저 고르십시오.")
        added = changed = removed = 0
        errs = Errors()
        names = {c.code_name: c.code_cd for c in s.scalars(select(SyCode).where(SyCode.major_cd == m.major_cd))}
        for i, r in rows:
            st = r["_state"]
            if m.fixed_yn and st in ("A", "D"):
                raise Conflict(f"고정 대분류({m.major_name})는 소분류를 더하거나 지울 수 없습니다.")
            if st == "A":
                nm = (r.get("code_name") or "").strip()
                if nm in names:
                    errs.add("minors", i, "code_name", f"같은 이름의 코드가 있습니다({names[nm]}).")
                    continue
                if m.ext_source and (r.get("ext_cd") or "").strip():
                    raise Conflict(f"외부 원천({m.ext_source})이 있는 대분류의 ERP 코드는 직접 넣을 수 없습니다. 동기화가 더합니다.")
                if m.system_yn and r.get("num_val") is not None:
                    raise Conflict(f"시스템 대분류({m.major_name})의 숫자값은 정할 수 없습니다.")
                no = next_minor_no(s, m.major_cd)
                row = SyCode(code_cd=f"{m.major_cd}{no:03d}", major_cd=m.major_cd, code_name=nm,
                             sort_no=r["sort_no"] if r.get("sort_no") is not None else no, use_yn=bool(r.get("use_yn", True)),
                             ext_cd=(r.get("ext_cd") or None), num_val=r.get("num_val"), remark=(r.get("remark") or None))
                s.add(row)
                s.flush()
                names[nm] = row.code_cd
                added += 1
            elif st == "U":
                row = self._row(s, m, r)
                if self._update(row, r, m, i, errs, names):
                    changed += 1
            else:
                row = self._row(s, m, r)
                try:
                    with s.begin_nested():
                        s.delete(row)
                        s.flush()
                except IntegrityError:
                    raise Conflict(f"'{row.code_name}'({row.code_cd})은(는) 이미 쓰인 코드라 지울 수 없습니다. 사용을 끄십시오.") from None
                removed += 1
        errs.raise_if_any()
        s.flush()
        codes.invalidate()
        reset_grade_cache()
        return {"key": {"major_cd": m.major_cd}, "message": f"저장했습니다. 추가 {added}, 수정 {changed}, 삭제 {removed}."}

    def _row(self, s, m: SyCodeMajor, r: dict) -> SyCode:
        row = s.get(SyCode, str(r.get("code_cd") or ""))
        if row is None or row.major_cd != m.major_cd:
            raise NotFound("이미 지워졌거나 없는 코드가 있습니다. 다시 조회하십시오.")
        return row

    def _update(self, row: SyCode, r: dict, m: SyCodeMajor, i: int, errs: Errors, names: dict[str, str]) -> bool:
        nm = (r.get("code_name") or "").strip() or row.code_name
        if nm != row.code_name:
            if m.system_yn:
                raise Conflict(f"시스템 대분류({m.major_name})의 코드명은 바꿀 수 없습니다.")
            if names.get(nm) not in (None, row.code_cd):
                errs.add("minors", i, "code_name", f"같은 이름의 코드가 있습니다({names[nm]}).")
                return False
        ext = (r.get("ext_cd") or None)
        if m.ext_source and ext != (row.ext_cd or None):
            raise Conflict(f"외부 원천({m.ext_source})이 있는 대분류의 ERP 코드는 고칠 수 없습니다.")
        num = r.get("num_val")
        if m.system_yn and num != row.num_val:
            raise Conflict(f"시스템 대분류({m.major_name})의 숫자값은 바꿀 수 없습니다.")
        want = {"code_name": nm, "sort_no": r["sort_no"] if r.get("sort_no") is not None else row.sort_no,
                "use_yn": bool(r.get("use_yn")), "ext_cd": ext if not m.ext_source else row.ext_cd,
                "num_val": num if not m.system_yn else row.num_val, "remark": r.get("remark") or None}
        dirty = False
        for k, v in want.items():
            if not _same(getattr(row, k), v):
                setattr(row, k, v)
                dirty = True
        if row.code_name != nm:
            names.pop(row.code_name, None)
        return dirty
