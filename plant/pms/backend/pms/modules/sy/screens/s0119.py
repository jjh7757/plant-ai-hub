"""01-19 통합 검색 결과 (설계서 01 5.19절). 경로 `Home / 검색`. 메뉴에 없는 화면 — 로그인한 모든 사람이 연다.

- 권한: `open_to_all = True`(메뉴 권한 없이 로그인했으면 읽는다, 쓰기 없음). `PmsProvider`가 `PmsScreenApi` 쪽에서 통과시킨다(`services.py`는 건드리지 않는다).
- 조회조건: 검색어(두 글자 이상) + 결과 종류. 종류 탭(전체 / 프로젝트 / 작업 / 모듈 / 이슈 / 산출물 / 사람 — 붙은 검색 제공 처리마다 하나)은
  건수 배지로 보인다(배지를 누르면 그 종류로 다시 조회). 종류마다 최대 20건.
- 결과 행의 프로젝트는 `visible_projects`로 한 번 더 걸러 볼 수 없는 프로젝트의 행을 뺀다(`search.run_search`).
- 검색어는 기록하지 않는다(감사 기록·로그 어디에도). 바로가기(`jump_open`)는 제공 처리가 준 `link`의 화면을 연다.
"""

from __future__ import annotations

from plant_common.errors import Errors, Invalid
from plant_common.screen import F, Jump, Option, ScreenContext, Sheet, screen

from ....screenbase import PmsScreen
from ..search import MIN_QUERY_LEN, PROVIDERS, kinds, run_search

COLS = [
    F("kind", "종류", readonly=True, width=80),
    F("title", "제목", readonly=True, width=320),
    F("pjt_no", "프로젝트", readonly=True, width=140),
    F("pjt_name", "프로젝트 이름", readonly=True, width=200),
    F("status", "상태", readonly=True, width=100),
    F("modified_at", "수정일", "datetime", readonly=True, width=140),
    F("link_label", "바로가기", readonly=True, width=80),
]


@screen("01-19")
class SearchScreen(PmsScreen):
    module = "sy"
    menu_cd = ""
    open_to_all = True
    in_menu = False
    name = "통합 검색 결과"
    kind = "조회"
    cond = [F("q", "검색어", required=True), F("result_kind", "결과 종류")]
    jumps = [Jump(id="open", label="바로가기", target="01-19", **{"from": "sheet1"})]
    sheets = [Sheet(id="sheet1", label="검색 결과", key=["kind", "title"], columns=COLS, editable=False, row_add=False,
                    row_delete=False, dblclick_jump="open")]

    def badge_defs(self) -> list[dict]:
        """종류 탭: 전체 + 등록된 제공 처리마다 하나(등록은 앱이 뜨는 동안 늘 수 있어 정의를 줄 때 만든다)."""
        return [{"id": "all", "label": "전체", "cond": {"result_kind": ""}}] + [
            {"id": k, "label": k, "cond": {"result_kind": k}} for k in kinds()]

    def definition(self):
        d = super().definition()
        opts = [Option(value="", label="전체")] + [Option(value=k, label=k) for k in kinds()]
        d.cond = [c.model_copy(update={"options": opts, "type": "select"}) if c.name == "result_kind" else c for c in d.cond]
        return d

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        q = (cond.get("q") or "").strip()
        if len(q) < MIN_QUERY_LEN:
            errs = Errors()
            errs.add("cond", None, "q", f"검색어는 {MIN_QUERY_LEN}글자 이상 넣으십시오.")
            errs.raise_if_any()
        want = (cond.get("result_kind") or "").strip() or None
        if want is not None and want not in PROVIDERS:
            raise Invalid(f"알 수 없는 결과 종류입니다: {want}")
        found = run_search(ctx.session, ctx.user, q)  # 모든 종류를 한 번 부른다(배지 건수)
        badges = {"all": sum(len(v) for v in found.values()), **{k: len(v) for k, v in found.items()}}
        rows = []
        for k in kinds():
            if want and k != want:
                continue
            for r in found.get(k, []):
                link = r.get("link") or None
                rows.append({**r, "kind": k, "link_label": "열기" if link else "",
                             "link_program_id": link.get("program_id") if link else None,
                             "link_key": link.get("key") if link else None, "link_cond": link.get("cond") if link else None})
        return {"head": None, "sheets": {"sheet1": {"rows": rows}}, "badges": badges}

    def jump_open(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        row = rows[0] if rows else {}
        pid = row.get("link_program_id")
        if not pid:
            raise Invalid("바로 열 수 있는 화면이 없는 결과입니다.")
        if row.get("link_key"):
            return {"program_id": pid, "key": row["link_key"]}
        return {"program_id": pid, "cond": row.get("link_cond") or {}}
