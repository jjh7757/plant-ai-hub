"""04-02 전표필드연동정의 (그룹웨어 04 5.2절, 8.1·8.2절) — 설정 탭의 입력 화면. 조회조건의 문서 종류(04-01의 행) 하나의 필드 정의를 본다.

- 머리: 문서 종류와 명세표 설정(합계 행 있음, 행 수 최대 ≤ `ex.spec_row_max`), `필수 필드 추가 확인`(저장 때만 쓰는 값, 규칙 ③).
- 탭 [머리표]·[명세표]·[처리 결과]: 순서, 키(새 행만 고침), 이름, 형식(02 2504 중 글·긴 글·숫자·금액·날짜), 필수, 역할(4504), 받은 적 있음(회색).
  [명세표]는 합계·너비(%), [처리 결과]는 03-04에 보임·03-02 목록의 ERP 표시에 씀(하나만). 행삭제는 아직 받은 적 없는 필드만.
- 탭 [예외 알림]: 이 문서 종류에 걸리는 `EX-` 규칙의 이름·수신 역할·화면·메일 켜짐(회색), [알림설정 열기](01-17로 Jump). 켜고 끄기는 01-17에서 한다.
- [미리보기](견본 본문으로 03-04 "상신내용"과 "ERP 처리 결과"를 그려 봄), [ERP 견본과 견주기](마지막으로 받은 IF-GW-02 본문의 키와 이 정의를 견줌).
- 규칙(5.2절): ① 키는 영문 소문자·숫자·`_` 30자, 조각 안 유일, 받은 키는 못 지움. ② 역할 `결재금액`은 머리표에 하나·형식 `금액`·04-01의 결재 금액 칸과 같음.
  ③ 필수 필드를 더하면 확인이 있어야 저장된다(서버가 거절). ④ 저장은 `EX.MAP.EDIT` + 결재관리자(2단계 인증 세션). 바뀐 칸의 전후는 변경내역(`ex_map_field`).
- 5.2절과 다르게 한 곳: 순서 칸을 고치면 저장 때 1부터 다시 번호를 매긴다(키 칸 값 `field_no`가 순서라 겹치지 않게 두 번에 나눠 바꾼다).
"""

from __future__ import annotations

from plant_common.errors import Invalid
from plant_common.screen import Action, ChangeLog, F, Head, Jump, Option, Screen, ScreenContext, Sheet, Tab, screen

from ..maps_admin import alert_rows, compare_with_erp, field_rows, fields_save, preview
from ..models import ExDocMap
from ..mapping import spec_setup

TYPE_OPTIONS = [Option(value=t, label=t) for t in ("글", "긴 글", "숫자", "금액", "날짜")]


def _cols(extra: list) -> list:
    return [F("field_no", "순서", "int", width=60),
            F("field_key", "키", required=True, key_edit=True, width=130),
            F("label", "이름", required=True, width=150),
            F("field_type", "형식", "select", options=TYPE_OPTIONS, required=True, width=80),
            F("required_yn", "필수", "check", width=50),
            F("role_cd", "역할", "code", major="4504", width=110), *extra,
            F("ever_received_yn", "받은 적 있음", "check", readonly=True, width=90),
            F("updated_at", "최종작업일시", "datetime", readonly=True, hidden=True)]


HEAD_COLS = _cols([])
SPEC_COLS = _cols([F("sum_yn", "합계", "check", width=50), F("width", "너비(%)", "int", width=70)])
RESULT_COLS = _cols([F("show_doc_yn", "03-04에 보임", "check", width=100), F("show_list_yn", "03-02 목록에 씀", "check", width=110)])
ALERT_COLS = [
    F("rule_cd", "규칙", readonly=True, width=170),
    F("rule_name", "알림 이름", readonly=True, width=190),
    F("roles", "수신 역할", readonly=True, width=240),
    F("screen_yn", "화면", "check", readonly=True, width=50),
    F("mail_yn", "메일 켜짐", "check", readonly=True, width=80),
    F("use_yn", "사용", "check", readonly=True, width=50),
]


@screen("04-02")
class FieldScreen(Screen):
    module = "ex"
    name = "전표필드연동정의"
    kind = "입력"
    buttons = ["query", "save", "delete_row"]
    cond = [F("map_seq", "문서 종류", "help", help="ex_map", required=True)]
    head = Head(key=["map_seq"], fields=[
        F("map_seq", "매핑", "int", hidden=True),
        F("doc_kind_cd", "문서 종류 코드", readonly=True),
        F("doc_kind_name", "문서 종류 이름", readonly=True),
        F("spec_has_total", "명세표 합계 행 있음", "check"),
        F("spec_row_max", "명세표 행 수 최대", "int"),
        F("confirm_required", "필수 필드 추가 확인", "check"),
    ])
    tabs = [Tab(id="t_head", label="머리표", blocks=["head_fields"]),
            Tab(id="t_spec", label="명세표", blocks=["spec_fields"], head_fields=["spec_has_total", "spec_row_max"]),
            Tab(id="t_result", label="처리 결과", blocks=["result_fields"]),
            Tab(id="t_alert", label="예외 알림", blocks=["alerts"])]
    sheets = [
        Sheet(id="head_fields", label="머리표", key=["field_key"], columns=HEAD_COLS),
        Sheet(id="spec_fields", label="명세표", key=["field_key"], columns=SPEC_COLS),
        Sheet(id="result_fields", label="처리 결과", key=["field_key"], columns=RESULT_COLS),
        Sheet(id="alerts", label="예외 알림", key=["rule_cd"], columns=ALERT_COLS, editable=False, row_add=False, row_delete=False),
    ]
    actions = [Action(id="preview", label="미리보기", need="read", scope="doc"),
               Action(id="compare", label="ERP 견본과 견주기", need="read", scope="doc")]
    jumps = [Jump(id="to_notice", label="알림설정 열기", target="01-17", **{"from": "alerts"})]
    change_log = ChangeLog(tables=["ex_map_field"], key="map_seq")

    def _map(self, ctx: ScreenContext, key: dict | None, cond: dict) -> ExDocMap | None:
        seq = (key or {}).get("map_seq") or cond.get("map_seq")
        return ctx.session.get(ExDocMap, int(seq)) if seq else None

    def query(self, ctx: ScreenContext, cond: dict, key: dict | None) -> dict:
        s = ctx.session
        m = self._map(ctx, key, cond)
        if m is None:
            return {"head": None, "sheets": {}}
        setup = spec_setup(m.map_seq, session=s)
        head = {"map_seq": m.map_seq, "doc_kind_cd": m.doc_kind_cd, "doc_kind_name": m.doc_kind_name, "spec_has_total": setup["has_total"],
                "spec_row_max": setup["row_max"], "confirm_required": False}
        return {"head": head, "sheets": {"head_fields": {"rows": field_rows(s, m.map_seq, "머리표")},
                                         "spec_fields": {"rows": field_rows(s, m.map_seq, "명세표")},
                                         "result_fields": {"rows": field_rows(s, m.map_seq, "처리결과")},
                                         "alerts": {"rows": alert_rows(s)}}}

    def save(self, ctx: ScreenContext, head, sheets: dict) -> dict:
        if not head or not head.get("map_seq"):
            raise Invalid("저장할 문서 종류를 먼저 조회하십시오.")
        parts = {"머리표": sheets.get("head_fields", []), "명세표": sheets.get("spec_fields", []), "처리결과": sheets.get("result_fields", [])}
        n = fields_save(ctx.session, ctx.user, int(head["map_seq"]), head, parts, confirm_required=bool(head.get("confirm_required")))
        return {"key": {"map_seq": int(head["map_seq"])}, "message": f"필드 정의 {n}건을 저장했습니다." if n else "바뀐 것이 없습니다."}

    def _key_seq(self, key, rows) -> int:
        seq = (key or {}).get("map_seq") or (rows[0].get("map_seq") if rows else None)
        if not seq:
            raise Invalid("문서 종류를 먼저 조회하십시오.")
        return int(seq)

    def action_preview(self, ctx: ScreenContext, key, rows, params) -> dict:
        res = preview(ctx.session, self._key_seq(key, rows))
        return {"message": "견본 본문으로 그려 봤습니다.", "result": res}

    def action_compare(self, ctx: ScreenContext, key, rows, params) -> dict:
        res = compare_with_erp(ctx.session, self._key_seq(key, rows))
        if not res["received"]:
            return {"message": res["message"], "result": res}
        miss = res["머리표"]["missing_in_erp"] + res["명세표"]["missing_in_erp"]
        return {"message": "ERP가 보낸 본문과 정의가 같습니다." if not miss else f"정의에는 있으나 ERP가 보내지 않은 키: {', '.join(miss)}", "result": res}

    def jump_to_notice(self, ctx: ScreenContext, rows: list[dict]) -> dict:
        if len(rows) != 1:
            raise Invalid("알림 규칙 하나를 고르십시오.")
        return {"program_id": "01-17", "cond": {"rule_cd": rows[0].get("rule_cd")}}

