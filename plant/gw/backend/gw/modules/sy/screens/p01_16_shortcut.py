"""01-16 바로가기관리 (그룹웨어 01 5.16절, 3.6절) — 대시보드 카드의 바로가기를 등록하는 입력 화면(시트 하나).

- 구분 `시스템`은 모든 사원의 카드에 순서대로 나오고, `선택`은 사원이 카드의 `+`에서 골라 붙인다. 사원은 주소를 넣지 못한다(3.6절, 피싱 통로 방지).
- 버튼 이름은 10자 이내, 주소는 `https://`로 시작해야 한다(공백·제어 문자·사용자 정보가 든 주소는 거절). 같은 구분에서 버튼 이름은 겹치지 않는다.
- 구분은 새 행에서만 고른다(선택 링크를 시스템 링크로 바꾸면 붙인 사원의 목록과 어긋난다). 선택 링크를 지우면 붙인 사원의 카드에서도 빠진다
  (`sy_user_shortcut` 행을 함께 지운다). `붙인 사람 수`는 선택 링크에만 있다.
- 변경은 `sy_shortcut`의 변경 기록이 자동으로 남긴다. 화면 권한: `SYSADMIN` 읽고쓰기, `AUDIT` 읽기(8.1절).
"""

from __future__ import annotations

from sqlalchemy import delete, func, select

from plant_common.errors import Errors
from plant_common.screen import ChangeLog, F, Screen, ScreenContext, Sheet, check_updated_at, screen

from ..models import SyShortcut, SyUserShortcut
from ..services import code
from ..sys_services import shortcut_url_error

COLS = [
    F("shortcut_seq", "바로가기", "int", hidden=True),
    F("kind", "구분", "code", major="1527", required=True, key_edit=True, width=70),
    F("label", "버튼 이름", required=True, width=120),
    F("url", "주소", required=True, width=320),
    F("sort_order", "순서", "int", width=60),
    F("new_tab_yn", "새 탭에서 열기", "check", default=True, width=90),
    F("use_yn", "사용", "check", default=True, width=60),
    F("attached_cnt", "붙인 사람 수", "int", readonly=True, width=90),
    F("remark", "비고", width=200),
    F("updated_at", "최종작업일시", "datetime", hidden=True, readonly=True),
]


@screen("01-16")
class ShortcutScreen(Screen):
    module = "sy"
    name = "바로가기관리"
    kind = "입력"
    buttons = ["new", "query", "save", "delete_row"]  # 5.16절: 신규, 조회, 저장, 행삭제
    change_log = ChangeLog(tables=["sy_shortcut"], key="shortcut_seq")
    sheets = [Sheet(id="sheet1", label="바로가기", key=["shortcut_seq"], columns=COLS)]

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        counts = dict(s.execute(select(SyUserShortcut.shortcut_seq, func.count()).group_by(SyUserShortcut.shortcut_seq)).all())
        selected = code("1527", "선택", session=s)
        rows = []
        for r in s.scalars(select(SyShortcut).order_by(SyShortcut.kind, SyShortcut.sort_order, SyShortcut.shortcut_seq)):
            d = {c.name: getattr(r, c.name, None) for c in COLS}
            d["attached_cnt"] = counts.get(r.shortcut_seq, 0) if r.kind == selected else None
            rows.append(d)
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}}

    def save(self, ctx: ScreenContext, head: dict | None, sheets: dict) -> dict:
        s = ctx.session
        errs = Errors()
        rows = [(i, r) for i, r in enumerate(sheets.get("sheet1", [])) if r.get("_state") in ("A", "U", "D")]
        existing = list(s.scalars(select(SyShortcut)))
        labels = {(x.kind, x.label): x.shortcut_seq for x in existing}
        nxt = max([x.sort_order for x in existing] + [0])
        # 삭제를 먼저 반영해야 지운 이름을 같은 요청에서 다시 쓸 수 있다
        for i, r in rows:
            if r["_state"] == "D":
                obj = s.get(SyShortcut, r.get("shortcut_seq"))
                if obj is None:
                    errs.add("sheet1", i, "shortcut_seq", "이미 지워졌거나 없는 바로가기입니다. 다시 조회하십시오.")
                    continue
                s.execute(delete(SyUserShortcut).where(SyUserShortcut.shortcut_seq == obj.shortcut_seq))  # 붙인 사원의 카드에서도 빠진다
                labels.pop((obj.kind, obj.label), None)
                s.delete(obj)
        n = len([1 for _i, r in rows if r["_state"] == "D"])
        for i, r in rows:
            st = r["_state"]
            if st == "D":
                continue
            obj = None
            if st == "U":
                obj = s.get(SyShortcut, r.get("shortcut_seq"))
                if obj is None:
                    errs.add("sheet1", i, "shortcut_seq", "이미 지워졌거나 없는 바로가기입니다. 다시 조회하십시오.")
                    continue
                check_updated_at(obj, r.get("updated_at"))
            kind = r.get("kind") if st == "A" else obj.kind
            label = (r.get("label") or "").strip()
            url = (r.get("url") or "").strip()
            bad = False
            if len(label) > 10:
                errs.add("sheet1", i, "label", "버튼 이름은 10자 이내입니다.")
                bad = True
            elif (kind, label) in labels and labels[(kind, label)] != (obj.shortcut_seq if obj else None):
                errs.add("sheet1", i, "label", f"같은 구분에 같은 버튼 이름({label})이 있습니다.")
                bad = True
            msg = shortcut_url_error(url)
            if msg:
                errs.add("sheet1", i, "url", msg)
                bad = True
            if bad:
                continue
            if obj is None:
                nxt += 1
                obj = SyShortcut(kind=kind, label=label, url=url, sort_order=nxt)
                s.add(obj)
            else:
                labels.pop((obj.kind, obj.label), None)
                obj.label, obj.url = label, url
            if r.get("sort_order") not in (None, ""):
                obj.sort_order = int(r["sort_order"])
            obj.new_tab_yn = bool(r["new_tab_yn"]) if r.get("new_tab_yn") is not None else (obj.new_tab_yn if st == "U" else True)
            obj.use_yn = bool(r["use_yn"]) if r.get("use_yn") is not None else (obj.use_yn if st == "U" else True)
            obj.remark = r.get("remark") or None
            s.flush()
            labels[(obj.kind, obj.label)] = obj.shortcut_seq
            n += 1
        errs.raise_if_any()
        s.flush()
        return {"key": None, "message": f"저장했습니다({n}건)." if n else "바뀐 내용이 없습니다."}
