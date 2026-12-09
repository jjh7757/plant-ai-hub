"""코드별이니셜등록 (ERP 01 5.30절) — 왼쪽: 이니셜관리단위(1016), 오른쪽: 그 단위의 코드값과 이니셜.

- 오른쪽 시트에는 그 단위의 코드값이 모두 나오고 이니셜만 넣는다. 이니셜은 영문 대문자·숫자 1~5자다.
- 값이 아직 없는 코드값의 이니셜을 처음 넣는 행은 요청에서 `U`로 오든 `A`로 오든 새로 만들고, `D`는 이니셜을 지운다.
- 채번 규칙이 쓰는 단위에 이니셜이 없으면 번호를 만들 때 오류가 난다(7.5절, `plant_common.numbering`).
- 단위별 코드값 원천은 `config_services.INITIAL_SOURCES`다. 프로젝트유형은 02가 등록한다.
"""

from __future__ import annotations

import re

from sqlalchemy import select

from plant_common.audit import log_change
from plant_common.codes import code_name, codes_of
from plant_common.errors import Errors, NotFound
from plant_common.screen import ChangeLog, F, Head, Layout, Screen, ScreenContext, Sheet, screen

from ..config_services import initial_refs
from ..models import SyCodeInitial

_INITIAL = re.compile(r"^[A-Z0-9]{1,5}$")


@screen("FrmWSYCodeInitial")
class CodeInitialScreen(Screen):
    name = "코드별이니셜등록"
    kind = "입력"
    buttons = ["query", "save"]
    layout = Layout(left=["kind"], left_width=260)
    change_log = ChangeLog(tables=["sy_code_initial"], key="initial_kind", match="prefix")
    head = Head(key=["initial_kind"], fields=[F("initial_kind", "이니셜관리단위", "code", major="1016", readonly=True)])
    sheets = [
        Sheet(id="kind", label="이니셜관리단위", key=["initial_kind"], editable=False, row_add=False, row_delete=False,
              select_query=True, columns=[F("initial_kind", "이니셜관리단위", "code", major="1016", readonly=True, width=200)]),
        Sheet(id="initial", label="이니셜", key=["ref_seq"], row_add=False, columns=[
            F("ref_seq", "코드값", "int", hidden=True),
            F("ref_cd", "코드", readonly=True, width=120),
            F("ref_name", "이름", readonly=True, width=240),
            F("initial", "이니셜", required=True, width=90),
        ]),
    ]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        if not key:
            return {"head": None, "sheets": {"kind": {"rows": [{"initial_kind": c["code"]} for c in codes_of("1016")]}}}
        kind = str(key.get("initial_kind") or "")
        if not kind.startswith("1016") or code_name(kind) is None:
            raise NotFound("없는 이니셜관리단위입니다.")
        have = {r.ref_seq: r.initial for r in s.scalars(select(SyCodeInitial).where(SyCodeInitial.initial_kind == kind))}
        rows = [{"ref_seq": seq, "ref_cd": cd, "ref_name": nm, "initial": have.get(seq)}
                for seq, cd, nm in initial_refs(s, kind)]
        return {"head": {"initial_kind": kind}, "sheets": {"initial": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        kind = str((head or {}).get("initial_kind") or "")
        if not kind.startswith("1016") or code_name(kind) is None:
            raise NotFound("왼쪽에서 이니셜관리단위를 고르십시오.")
        valid = {seq for seq, _, _ in initial_refs(s, kind)}
        errs = Errors()
        n = 0
        for i, r in enumerate(sheets.get("initial", [])):
            st = r.get("_state")
            if st not in ("A", "U", "D"):
                continue
            ref = r.get("ref_seq")
            if ref not in valid:
                errs.add("initial", i, "ref_seq", f"{code_name(kind)}에 없는 코드값입니다. 다시 조회하십시오.")
                continue
            cur = s.get(SyCodeInitial, (kind, ref))
            key = f"{kind},{ref}"
            if st == "D":
                if cur is not None:
                    log_change("sy_code_initial", key, "삭제", {"initial": [cur.initial, None]}, session=s)
                    s.delete(cur)
                    n += 1
                continue
            v = str(r.get("initial") or "").strip()
            if not _INITIAL.match(v):
                errs.add("initial", i, "initial", "이니셜은 영문 대문자·숫자 1~5자입니다.")
                continue
            if cur is None:
                s.add(SyCodeInitial(initial_kind=kind, ref_seq=ref, initial=v))
                s.flush()
                log_change("sy_code_initial", key, "추가", {"initial": [None, v]}, session=s)
                n += 1
            elif cur.initial != v:
                log_change("sy_code_initial", key, "수정", {"initial": [cur.initial, v]}, session=s)
                cur.initial = v
                n += 1
        errs.raise_if_any()
        s.flush()
        # 같은 단위 안에서 같은 이니셜을 두 값에 줄 수 없다(프로젝트번호 같은 번호가 겹치지 않게, 01 12절)
        seen: dict[str, int] = {}
        dups: set[str] = set()
        for row in s.scalars(select(SyCodeInitial).where(SyCodeInitial.initial_kind == kind)):
            if row.initial in seen:
                dups.add(row.initial)
            seen[row.initial] = row.ref_seq
        if dups:
            for i, r in enumerate(sheets.get("initial", [])):
                if r.get("_state") in ("A", "U") and str(r.get("initial") or "").strip() in dups:
                    errs.add("initial", i, "initial", f"이니셜 {str(r.get('initial')).strip()}을(를) 이 단위의 다른 값이 이미 씁니다.")
            if not errs:
                errs.add("initial", None, "initial", "같은 이니셜을 두 값에 줄 수 없습니다: " + ", ".join(sorted(dups)))
            errs.raise_if_any()
        return {"key": {"initial_kind": kind}, "message": f"저장했습니다({n}건)." if n else "바뀐 내용이 없습니다."}
