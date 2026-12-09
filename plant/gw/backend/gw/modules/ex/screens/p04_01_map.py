"""04-01 ERP연동문서매핑 (그룹웨어 04 5.1절, 7.1절, 8.1·8.2절) — 설정 탭의 입력 화면. 문서 종류 하나가 한 행이다.

- 탭 [매핑](시트 `maps`): 조회순서, 문서 종류 코드(저장 뒤 회색), 이름, 연동 양식(코드도움 `ex_form` = 02 `form_list(kind='연동', use=None)`), 제목 틀, 결재 금액 칸,
  협조 이벤트(보냄·보내지 않음), 의견(4510), 프로젝트 PM 필수, ERP 확정명(참고), 사용, 차수·작성중 작성 건 수·진행 문서 수·최종작업(회색).
- 탭 [짝 점검](시트 `pairs`·`orphans`): ERP 01 5.43절의 기대값과 ERP가 IF-GW-02에 실어 보낸 마지막 값, 최근 30일 받음·거절 건수, 매핑 없는 연동 양식·매핑 없이 거절한 문서 종류.
- 규칙(7.1절): 행은 지우지 않는다(삭제 거절). 문서 종류 코드는 저장 뒤 못 바꾼다. `사용`을 끄려면 작성중 작성 건·진행 문서가 0이어야 한다. 연동 양식만, 한 양식은 한 문서 종류.
  저장은 기능 권한 `EX.MAP.EDIT` + 결재관리자(2단계 인증 세션). 바뀐 칸의 전후는 데이터 변경 기록(`ex_doc_map`의 변경내역 버튼).
- 화면 권한은 8.1절: 결재관리자 읽고쓰기, 시스템관리자·보안감사 읽기. 서버가 저장을 거절한다(버튼 숨김과 별개).
- 5.1절과 다르게 한 곳: [신규(행)]는 공용 `new` 버튼이 아니라 시트의 행 추가다(행 삭제는 없다). 협조 이벤트·프로젝트 PM 필수는 선택 칸으로 그렸다.
"""

from __future__ import annotations

from plant_common.screen import Action, ChangeLog, F, Jump, Option, Screen, ScreenContext, Sheet, Tab, screen

from ..maps_admin import map_rows, map_save, orphan_rows, pair_rows

MAP_COLS = [
    F("map_seq", "매핑", "int", hidden=True),
    F("sort_order", "조회순서", "int", width=60),
    F("doc_kind_cd", "문서 종류 코드", required=True, key_edit=True, width=130),
    F("doc_kind_name", "문서 종류 이름", required=True, width=150),
    F("form_seq", "연동 양식", "help", help="ex_form", required=True, width=120),
    F("form_cd", "양식코드", readonly=True, width=110),
    F("form_nm", "양식 이름", readonly=True, width=170),
    F("title_tpl", "제목 틀", required=True, width=130),
    F("amount_key", "결재 금액 칸", width=110),
    F("send_coop_mode", "협조 이벤트", "select", options=[Option(value="보냄", label="보냄"), Option(value="보내지 않음", label="보내지 않음")], width=100),
    F("comment_mode", "의견", "code", major="4510", width=90),
    F("pm_required", "프로젝트 PM 필수", "select", options=[Option(value="필수", label="필수"), Option(value="조건", label="프로젝트번호가 있을 때"),
                                                    Option(value="없음", label="필수 아님")], width=150),
    F("erp_confirm_name", "ERP 확정명(참고)", width=110),
    F("use_yn", "사용", "check", width=50),
    F("phase", "차수", "int", readonly=True, width=50),
    F("draft_cnt", "작성중 작성 건 수", "int", readonly=True, width=110),
    F("running_cnt", "진행 문서 수", "int", readonly=True, width=90),
    F("updated_by_nm", "최종작업자", readonly=True, width=90),
    F("updated_at", "최종작업일시", "datetime", readonly=True, width=140),
]
PAIR_COLS = [
    F("map_seq", "매핑", "int", hidden=True),
    F("doc_kind_cd", "문서 종류", readonly=True, width=130),
    F("expect_name", "기대 결재문서명", readonly=True, width=140),
    F("expect_confirm_name", "기대 확정명", readonly=True, width=100),
    F("expect_form_cd", "기대 그룹웨어양식코드", readonly=True, width=140),
    F("expect_use", "기대 사용여부", "check", readonly=True, width=90),
    F("seen_form_cd", "ERP가 보낸 양식코드", readonly=True, width=140),
    F("seen_kind_name", "ERP가 보낸 문서 종류 이름", readonly=True, width=150),
    F("seen_confirm_name", "ERP가 보낸 확정명", readonly=True, width=110),
    F("seen_at", "받은 일시", "datetime", readonly=True, width=140),
    F("state", "일치 여부", readonly=True, width=90),
    F("recv_30d", "30일 받음", "int", readonly=True, width=80),
    F("rej_30d", "30일 거절", "int", readonly=True, width=80),
]
ORPHAN_COLS = [
    F("kind", "구분", readonly=True, width=170),
    F("ref", "양식코드·문서 종류 코드", readonly=True, width=170),
    F("name", "이름", readonly=True, width=170),
    F("cnt", "거절 건수", "int", readonly=True, width=80),
    F("last_at", "마지막 거절 일시", "datetime", readonly=True, width=140),
]


@screen("04-01")
class MapScreen(Screen):
    module = "ex"
    name = "ERP연동문서매핑"
    kind = "입력"
    buttons = ["query", "save"]
    cond = [
        F("use", "사용", "select", options=[Option(value="사용", label="사용"), Option(value="사용 안 함", label="사용 안 함")]),
        F("phase", "차수", "int"),
    ]
    tabs = [Tab(id="t_map", label="매핑", blocks=["maps"]), Tab(id="t_pair", label="짝 점검", blocks=["pairs", "orphans"])]
    sheets = [
        Sheet(id="maps", label="매핑", key=["map_seq"], columns=MAP_COLS, row_add=True, row_delete=False),
        Sheet(id="pairs", label="짝 점검", key=["map_seq"], columns=PAIR_COLS, editable=False, row_add=False, row_delete=False),
        Sheet(id="orphans", label="짝이 없는 것", key=["kind", "ref"], columns=ORPHAN_COLS, editable=False, row_add=False, row_delete=False),
    ]
    actions = [Action(id="recheck", label="짝 점검 다시 보기", need="read", scope="none")]
    jumps = [Jump(id="to_fields", label="전표필드연동정의", target="04-02", **{"from": "maps"}),
             Jump(id="to_history", label="연동문서이력조회", target="04-04", **{"from": "maps"})]
    change_log = ChangeLog(tables=["ex_doc_map"], key="map_seq")

    def _data(self, ctx: ScreenContext, cond: dict) -> dict:
        s = ctx.session
        return {"head": None, "sheets": {"maps": {"rows": map_rows(s, cond)}, "pairs": {"rows": pair_rows(s)}, "orphans": {"rows": orphan_rows(s)}}}

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        return self._data(ctx, cond)

    def save(self, ctx: ScreenContext, head, sheets: dict) -> dict:
        n = map_save(ctx.session, ctx.user, sheets.get("maps", []))
        return {"key": None, "message": f"매핑 {n}건을 저장했습니다." if n else "바뀐 것이 없습니다."}

    def action_recheck(self, ctx: ScreenContext, key, rows, params) -> dict:
        pairs = pair_rows(ctx.session)
        bad = [p["doc_kind_cd"] for p in pairs if p["state"] == "불일치"]
        return {"message": "짝 점검을 다시 했습니다." + (f" 불일치: {', '.join(bad)}" if bad else " 불일치는 없습니다."),
                "result": {"mismatch": bad, "pairs": pairs, "orphans": orphan_rows(ctx.session)}}

    def _one(self, rows: list[dict]) -> dict:
        from plant_common.errors import Invalid

        if len(rows) != 1:
            raise Invalid("매핑 행 하나를 고르십시오.")
        return rows[0]

    def jump_to_fields(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._one(rows)
        return {"program_id": "04-02", "cond": {"map_seq": r.get("map_seq"), "map_cd": r.get("doc_kind_cd"), "map_nm": r.get("doc_kind_name")}}

    def jump_to_history(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        r = self._one(rows)
        from datetime import timedelta

        from plant_common import clock

        return {"program_id": "04-04", "cond": {"submitted_from": (clock.today() - timedelta(days=365)).isoformat(),
                                                "submitted_to": clock.today().isoformat(), "map_seq": r.get("map_seq"),
                                                "map_cd": r.get("doc_kind_cd"), "map_nm": r.get("doc_kind_name")}}
