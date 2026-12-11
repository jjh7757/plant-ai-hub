"""화면 정의 규격 2절의 화면 API: 정의 거르기, 조회, 저장(필수·형식·잠금·트랜잭션), 처리, Jump, CSRF."""

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import select

from plant_common.codes import code
from plant_common.errors import Conflict, install_error_handlers
from plant_common.screen import (
    Action, F, Head, Jump, Screen, ScreenApi, ScreenAuth, Sheet, apply, check_updated_at, save_rows, screen,
)
from plant_common.security.tokens import csrf_for
from plant_common.web import Principal, SessionAuth

from . import toy

USERS = {
    "tok-admin": Principal(user_seq=1, user_id="admin", is_admin=True),
    "tok-reader": Principal(user_seq=2, user_id="reader"),
}
ACTION_OK = {"admin"}


class Provider:
    def screen_auth(self, session, user, program_id):
        if user.is_admin:
            return ScreenAuth.full()
        if program_id == "FrmWTWTarget":
            return ScreenAuth()
        return ScreenAuth(can_read=True, can_rw=False, can_excel=True, can_amount=False)

    def action_allowed(self, session, user, action_cd):
        return user.user_id in ACTION_OK

    def program_seq(self, session, program_id):
        return 99


@screen("FrmWTWWidget")
class WidgetScreen(Screen):
    name = "위젯등록"
    kind = "입력"
    actions = [Action(id="confirm", label="확정", need="rw", scope="doc", action_cd="TW.CONFIRM"),
               Action(id="peek", label="보기", need="read", scope="rows")]
    jumps = [Jump(id="to_target", label="대상", target="FrmWTWTarget", **{"from": "parts"}),
             Jump(id="to_self", label="복사", target="FrmWTWWidget", **{"from": "parts"})]
    cond = [F("widget_cd", "위젯코드")]
    head = Head(key=["widget_seq"], fields=[
        F("widget_seq", "위젯", "int", hidden=True),
        F("widget_cd", "위젯코드", required=True, key_edit=True),
        F("widget_name", "위젯명", required=True),
        F("status", "상태", "code", major="1018", required=True),
        F("price", "단가", "price"),
        F("amt", "금액", "amount", amount=True, readonly=True),
        F("updated_at", "최종작업일시", "datetime", readonly=True),
    ])
    sheets = [Sheet(id="parts", label="부품", key=["widget_seq", "serl"], columns=[
        F("serl", "순번", "int", readonly=True),
        F("part_name", "부품명", required=True),
        F("qty", "수량", "qty"),
    ])]

    def query(self, ctx, cond, key):
        s = ctx.session
        w = None
        if key and key.get("widget_seq"):
            w = s.get(toy.Widget, int(key["widget_seq"]))
        elif cond.get("widget_cd"):
            w = s.scalars(select(toy.Widget).where(toy.Widget.widget_cd == cond["widget_cd"])).first()
        if w is None:
            return {"head": None, "sheets": {"parts": {"rows": []}}}
        parts = s.scalars(select(toy.WidgetPart).where(toy.WidgetPart.widget_seq == w.widget_seq)
                          .order_by(toy.WidgetPart.serl)).all()
        head = {f.name: getattr(w, f.name, None) for f in self.head.fields}
        return {"head": head, "sheets": {"parts": {"rows": [
            {"widget_seq": p.widget_seq, "serl": p.serl, "part_name": p.part_name, "qty": p.qty} for p in parts]}}}

    def save(self, ctx, head, sheets):
        s = ctx.session
        w = s.get(toy.Widget, head["widget_seq"]) if head.get("widget_seq") else toy.Widget()
        check_updated_at(w, head.get("updated_at"))
        apply(w, head, self.head.fields, is_new=w.widget_seq is None)
        w.amt = int((head.get("price") or 0) * 10)  # 서버가 다시 계산
        s.add(w)
        s.flush()
        save_rows(s, toy.WidgetPart, sheets.get("parts", []), parent={"widget_seq": w.widget_seq},
                  fields=self.sheet("parts").columns, block="parts")
        if head.get("widget_name") == "실패":
            raise Conflict("일부러 실패")
        return {"key": {"widget_seq": w.widget_seq}}

    def action_confirm(self, ctx, key, rows, params):
        w = ctx.session.get(toy.Widget, int(key["widget_seq"]))
        w.status = code("1018", "확정")
        return {"message": "확정했습니다."}

    def action_peek(self, ctx, key, rows, params):
        return {"result": {"n": len(rows)}}

    def jump_to_target(self, ctx, rows):
        return {"init": {"head": None, "sheets": {}}}

    def jump_to_self(self, ctx, rows):
        return {"init": {"head": {"widget_name": "복사본"}, "sheets": {"parts": [{"part_name": r["part_name"]} for r in rows]}}}


def _client(system):
    sa = SessionAuth(database=system.database, cookie_name="toy_session", secret="s3",
                     loader=lambda s, raw: USERS.get(raw))
    api = ScreenApi(database=system.database, session_auth=sa, provider=Provider())
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(api.router())
    app.include_router(api.common_router())
    c = TestClient(app)
    return c


def _as(c, token):
    c.cookies.set("toy_session", token)
    c.headers["X-CSRF-Token"] = csrf_for("s3", token)
    return c


BASE = "/api/v1/tw/FrmWTWWidget"


def test_unauthenticated_and_csrf(system):
    c = _client(system)
    assert c.get(f"{BASE}/def").status_code == 401
    c.cookies.set("toy_session", "tok-admin")
    r = c.post(f"{BASE}/query", json={"cond": {}})
    assert r.status_code == 403 and "CSRF" in r.json()["message"]


def test_def_filtered_by_auth(system):
    c = _as(_client(system), "tok-admin")
    d = c.get(f"{BASE}/def").json()
    assert d["auth"]["can_rw"] is True
    assert d["def"]["buttons"] == ["new", "query", "save", "delete_row", "delete"]
    assert [a["id"] for a in d["def"]["actions"]] == ["confirm", "peek"]
    assert "action_cd" not in d["def"]["actions"][0]
    assert d["def"]["jumps"][0]["from"] == "parts"
    c2 = _as(_client(system), "tok-reader")
    d2 = c2.get(f"{BASE}/def").json()
    assert d2["def"]["buttons"] == ["query"]
    assert [a["id"] for a in d2["def"]["actions"]] == ["peek"]  # rw 버튼과 Action권한 없는 버튼은 빠진다
    assert [j["id"] for j in d2["def"]["jumps"]] == ["to_self"]  # 대상 화면 읽기 권한이 없는 Jump는 빠진다


def test_save_query_roundtrip_and_amount_mask(system):
    c = _as(_client(system), "tok-admin")
    body = {"head": {"widget_cd": "W1", "widget_name": "첫째", "status": code("1018", "작성"), "price": "12.5",
                     "amt": 999999},
            "sheets": {"parts": [{"_state": "A", "part_name": "볼트", "qty": "1.12345"},
                                 {"_state": "A", "part_name": "너트", "qty": "2"}]}}
    r = c.post(f"{BASE}/save", json=body)
    assert r.status_code == 200, r.text
    key = r.json()["key"]
    q = c.post(f"{BASE}/query", json={"cond": {}, "key": key}).json()
    assert q["head"]["amt"] == 125  # 읽기 전용 금액은 서버가 다시 계산
    assert q["head"]["price"] == "12.5" and q["head"]["status_nm"] == "작성"
    assert [r["serl"] for r in q["sheets"]["parts"]["rows"]] == [1, 2]
    assert q["sheets"]["parts"]["rows"][0]["qty"] == "1.12345"
    # 금액 권한이 없으면 null
    q2 = _as(_client(system), "tok-reader").post(f"{BASE}/query", json={"cond": {}, "key": key}).json()
    assert q2["head"]["amt"] is None
    # 행 수정·삭제
    upd = {"head": {**q["head"], "_state": "U"},
           "sheets": {"parts": [{"_state": "U", "widget_seq": key["widget_seq"], "serl": 1, "part_name": "볼트2"},
                                {"_state": "D", "widget_seq": key["widget_seq"], "serl": 2}]}}
    assert c.post(f"{BASE}/save", json=upd).status_code == 200
    q3 = c.post(f"{BASE}/query", json={"cond": {}, "key": key}).json()
    assert [r["part_name"] for r in q3["sheets"]["parts"]["rows"]] == ["볼트2"]
    # 낙관적 잠금: 옛 updated_at으로 저장하면 409
    stale = {"head": {**q["head"], "updated_at": "2000-01-01T00:00:00"}, "sheets": {}}
    r = c.post(f"{BASE}/save", json=stale)
    assert r.status_code == 409 and r.json()["code"] == "conflict"


def test_save_validation_422(system):
    c = _as(_client(system), "tok-admin")
    r = c.post(f"{BASE}/save", json={"head": {"widget_cd": "W1", "status": "9999001", "price": "1.123456"},
                                      "sheets": {"parts": [{"_state": "A", "qty": "x"}]}})
    assert r.status_code == 422
    errs = r.json()["errors"]
    fields = {(e["block"], e["row"], e["field"]) for e in errs}
    assert ("head", None, "widget_name") in fields  # 필수
    assert ("head", None, "status") in fields  # 코드 대분류가 다름
    assert ("head", None, "price") in fields  # 소수 4자리 초과
    assert ("parts", 0, "part_name") in fields and ("parts", 0, "qty") in fields


def test_save_is_one_transaction(system):
    c = _as(_client(system), "tok-admin")
    r = c.post(f"{BASE}/save", json={"head": {"widget_cd": "W9", "widget_name": "실패", "status": code("1018", "작성")},
                                      "sheets": {"parts": [{"_state": "A", "part_name": "볼트"}]}})
    assert r.status_code == 409
    with system.database.session() as s:
        assert s.scalars(select(toy.Widget)).all() == []
        assert s.scalars(select(toy.WidgetPart)).all() == []


def test_actions_and_jumps(system):
    admin = _as(_client(system), "tok-admin")
    key = admin.post(f"{BASE}/save", json={"head": {"widget_cd": "W1", "widget_name": "a", "status": code("1018", "작성")},
                                           "sheets": {}}).json()["key"]
    assert admin.post(f"{BASE}/actions/confirm", json={"key": key}).json()["message"] == "확정했습니다."
    reader = _as(_client(system), "tok-reader")
    assert reader.post(f"{BASE}/actions/confirm", json={"key": key}).status_code == 403
    assert reader.post(f"{BASE}/save", json={"head": {}, "sheets": {}}).status_code == 403
    assert reader.post(f"{BASE}/actions/peek", json={"rows": [{}, {}]}).json()["result"] == {"n": 2}
    assert reader.post(f"{BASE}/jump/to_target", json={"rows": []}).status_code == 403
    j = reader.post(f"{BASE}/jump/to_self", json={"rows": [{"part_name": "볼트"}]}).json()
    assert j["program_id"] == "FrmWTWWidget" and j["init"]["sheets"]["parts"] == [{"part_name": "볼트"}]


def test_excel_and_codes(system):
    c = _as(_client(system), "tok-admin")
    c.post(f"{BASE}/save", json={"head": {"widget_cd": "W1", "widget_name": "a", "status": code("1018", "작성")},
                                 "sheets": {"parts": [{"_state": "A", "part_name": "볼트"}]}})
    r = c.get(f"{BASE}/excel", params={"widget_cd": "W1"})
    assert r.status_code == 200 and r.content[:2] == b"PK"
    codes = c.get("/api/v1/sy/codes/1018").json()
    assert [x["name"] for x in codes] == ["작성", "확정"]


# ---------------- 규격 2.5절: 왼쪽 목록 + 오른쪽 상세, 응답 columns, Jump의 key 모양 ----------------

from plant_common.screen import ChangeLog, Layout  # noqa: E402

FROMS = []


@screen("FrmWTWLayout")
class LayoutScreen(Screen):
    name = "목록상세"
    kind = "입력"
    layout = Layout(left=["list"], left_width=300)
    change_log = ChangeLog(tables=["tw_widget"], key="widget_seq", match="prefix")
    head = Head(key=["widget_seq"], fields=[F("widget_seq", "위젯", "int", hidden=True), F("widget_name", "이름")])
    jumps = [Jump(id="open", label="열기", target="FrmWTWWidget", **{"from": "list"})]
    sheets = [Sheet(id="list", label="목록", key=["widget_seq"], editable=False, select_query=True, dblclick_jump="open",
                    columns=[F("widget_seq", "위젯", "int", hidden=True), F("widget_name", "이름")]),
              Sheet(id="detail", label="상세", key=["widget_seq"], columns=[F("x", "고정 열")])]

    def query(self, ctx, cond, key):
        FROMS.append(ctx.query_from)
        if key:
            return {"head": {"widget_seq": key["widget_seq"], "widget_name": "하나"},
                    "sheets": {"detail": {"columns": [{"name": "attr1", "label": "구매여부", "type": "check"},
                                                      {"name": "st", "label": "상태", "type": "code", "major": "1018"}],
                                          "rows": [{"attr1": True, "st": code("1018", "확정")}]}}}
        # key 없는 조회에서 head를 줘도 라우터가 null로 바꾼다
        return {"head": {"widget_name": "무시"}, "sheets": {"list": {"rows": [{"widget_seq": 1, "widget_name": "하나"}]}}}

    def jump_open(self, ctx, rows):
        return {"key": {"widget_seq": rows[0]["widget_seq"]}}


def test_layout_query_columns_and_jump_key(system):
    c = _as(_client(system), "tok-admin")
    base = "/api/v1/tw/FrmWTWLayout"
    d = c.get(f"{base}/def").json()["def"]
    assert d["layout"] == {"left": ["list"], "left_width": 300}
    assert d["sheets"][0]["select_query"] is True and d["sheets"][0]["dblclick_jump"] == "open"
    assert d["change_log"] == {"tables": ["tw_widget"], "key": "widget_seq"}  # match는 나가지 않는다
    q = c.post(f"{base}/query", json={"cond": {}}).json()
    assert q["head"] is None and list(q["sheets"]) == ["list"]
    q2 = c.post(f"{base}/query", json={"cond": {}, "key": {"widget_seq": 1}, "from": "list"}).json()
    assert q2["head"]["widget_name"] == "하나" and list(q2["sheets"]) == ["detail"]
    assert [col["name"] for col in q2["sheets"]["detail"]["columns"]] == ["attr1", "st"]
    assert q2["sheets"]["detail"]["rows"][0]["st_nm"] == "확정"  # 응답 columns로 코드 이름을 채운다
    assert FROMS[-2:] == [None, "list"]
    j = c.post(f"{base}/jump/open", json={"rows": [{"widget_seq": 1}]}).json()
    assert j == {"program_id": "FrmWTWWidget", "key": {"widget_seq": 1}}


def test_definition_checks():
    import pytest as _pt

    with _pt.raises(ValueError):
        @screen("FrmWTWBad1")
        class Bad1(Screen):
            layout = Layout(left=["none"])

    with _pt.raises(ValueError):
        @screen("FrmWTWBad2")
        class Bad2(Screen):
            sheets = [Sheet(id="a", label="a", key=[], columns=[], dblclick_jump="nope")]

    with _pt.raises(ValueError):
        @screen("FrmWTWBad3")
        class Bad3(Screen):
            attach = True


def test_row_attach_definition_checked_and_server_values_hidden():  # 행 첨부: 시트·칸 확인, table·key_col은 정의 JSON에 나가지 않는다
    import pytest as _pt

    from plant_common.screen import RowAttach

    cols = [F("lot_seq", "Lot", "int", hidden=True), F("attach_group_seq", "묶음", "int", hidden=True, readonly=True)]

    @screen("FrmWTWRowOk")
    class RowOk(Screen):
        sheets = [Sheet(id="items", label="행", key=["lot_seq"], columns=cols)]
        row_attach = RowAttach(sheet="items", key="lot_seq", label="성적서첨부", table="tw_lot", key_col="lot_seq")

    d = RowOk().definition().to_json()
    assert d["row_attach"] == {"sheet": "items", "key": "lot_seq", "label": "성적서첨부"}
    assert "row_attach" not in SixScreen().definition().to_json()  # 없으면 정의 JSON에 나가지 않는다
    for bad in (RowAttach(sheet="none", key="lot_seq", table="t", key_col="k"), RowAttach(sheet="items", key="nope", table="t", key_col="k"),
                RowAttach(sheet="items", key="lot_seq")):
        with _pt.raises(ValueError):
            screen("FrmWTWRowBad")(type("Bad", (Screen,), {"sheets": [Sheet(id="items", label="행", key=["lot_seq"], columns=cols)], "row_attach": bad}))


# ---------------- 규격 2.6절: password·multi·type_from·head_fields·@cond 기본값, 액션 show·rows, Jump cond ----------------

from plant_common.screen import Option, Tab  # noqa: E402

SEEN = {}


@screen("FrmWTWSix")
class SixScreen(Screen):
    name = "이육"
    kind = "입력"
    cond = [F("widget_cd", "위젯코드")]
    head = Head(key=["widget_seq"], fields=[F("widget_seq", "위젯", "int", hidden=True), F("widget_name", "이름"),
                                             F("secret", "비밀", "password"), F("note", "비고")])
    tabs = [Tab(id="t1", label="부가", blocks=["vals"], head_fields=["note"])]
    actions = [Action(id="issue", label="발급", need="rw", scope="none"),
               Action(id="fill", label="채우기", need="rw", scope="none"),
               Action(id="input", label="입력", need="rw", scope="doc", params=[F("auth_key", "인증키", "password")])]
    jumps = [Jump(id="to_list", label="목록", target="FrmWTWLayout", **{"from": "head"})]
    sheets = [Sheet(id="vals", label="값", key=["k"], columns=[
        F("k", "키", default="@cond.widget_cd"), F("vtype", "종류", hidden=True), F("opts", "선택지", hidden=True),
        F("val", "값", type_from="vtype", options_from="opts"),
        F("ifs", "인터페이스", "multi", options=[Option(value="IF-A", label="A"), Option(value="IF-B", label="B")]),
        F("st", "상태", "code", major="1018"), F("pw", "비번", "password")])]

    def query(self, ctx, cond, key):
        return {"head": {"widget_seq": 1, "widget_name": "x", "secret": "S3CRET", "note": "n"},
                "sheets": {"vals": {"rows": [{"k": "a", "vtype": "check", "val": "1", "pw": "ROWPW", "st": code("1018", "작성")}]}}}

    def save(self, ctx, head, sheets):
        SEEN["head"], SEEN["rows"] = head, sheets.get("vals", [])
        out = {"key": {"widget_seq": 1}, "message": "저장", "secret": head.get("secret")}
        if head.get("widget_name") == "보여줘":
            out["show"] = [{"label": "임시 비밀번호", "value": "TMP-1234", "copy": True}]
        return out

    def action_issue(self, ctx, key, rows, params):
        return {"show": [{"label": "인증키", "value": "RAW-KEY", "copy": True}], "secret": "S3CRET"}

    def action_fill(self, ctx, key, rows, params):
        return {"rows": {"vals": [{"k": "z", "st": code("1018", "확정"), "pw": "LEAK"}]}}

    def action_input(self, ctx, key, rows, params):
        SEEN["auth_key"] = params.get("auth_key")
        return {"message": "넣었습니다", "auth_key": params.get("auth_key")}

    def jump_to_list(self, ctx, rows):
        return {"program_id": "FrmWTWWidget", "cond": {"widget_cd": "W1"}}


def test_spec_26(system):
    c = _as(_client(system), "tok-admin")
    base = "/api/v1/tw/FrmWTWSix"
    d = c.get(f"{base}/def").json()["def"]
    assert d["tabs"][0]["head_fields"] == ["note"]
    cols = {x["name"]: x for x in d["sheets"][0]["columns"]}
    assert cols["k"]["default"] == "@cond.widget_cd" and cols["val"]["type_from"] == "vtype"
    assert cols["ifs"]["type"] == "multi" and cols["pw"]["type"] == "password"
    # password 칸은 조회 응답 어디에도 없다
    q = c.post(f"{base}/query", json={"cond": {}}).json()
    assert "secret" not in q["head"] and "pw" not in q["sheets"]["vals"]["rows"][0]
    assert "S3CRET" not in str(q) and "ROWPW" not in str(q)
    # 저장: password는 요청으로 들어오고, multi는 쉼표 문자열로, type_from 칸은 문자열로
    r = c.post(f"{base}/save", json={"head": {"widget_name": "x", "secret": "NEWPW"}, "sheets": {"vals": [
        {"_state": "A", "k": "a", "val": True, "ifs": ["IF-B", "IF-A", "IF-B"]}]}})
    assert r.status_code == 200 and "NEWPW" not in r.text
    assert SEEN["head"]["secret"] == "NEWPW" and SEEN["rows"][0]["ifs"] == "IF-B,IF-A" and SEEN["rows"][0]["val"] == "1"
    r = c.post(f"{base}/save", json={"head": {}, "sheets": {"vals": [{"_state": "A", "k": "a", "ifs": "IF-C"}]}})
    assert r.status_code == 422 and r.json()["errors"][0]["field"] == "ifs"
    # 액션: show는 그대로, password 칸 이름의 값은 빠진다. rows는 코드 이름을 채우고 password를 뺀다
    a = c.post(f"{base}/actions/issue", json={}).json()
    assert a["show"] == [{"label": "인증키", "value": "RAW-KEY", "copy": True}] and "secret" not in a
    f = c.post(f"{base}/actions/fill", json={}).json()
    assert f["rows"]["vals"][0]["st_nm"] == "확정" and "pw" not in f["rows"]["vals"][0]
    i = c.post(f"{base}/actions/input", json={"key": {"widget_seq": 1}, "params": {"auth_key": "PEER-KEY"}}).json()
    assert SEEN["auth_key"] == "PEER-KEY" and "PEER-KEY" not in str(i)
    # Jump ③: cond로 조회, 응답의 program_id가 우선
    j = c.post(f"{base}/jump/to_list", json={"rows": []}).json()
    assert j == {"program_id": "FrmWTWWidget", "cond": {"widget_cd": "W1"}}


def test_save_show_passes_through(system):
    """저장 응답의 show(한 번만 보여 주기)는 그대로 나가고, 없으면 응답은 key·message뿐이다. password 칸 값은 여전히 빠진다."""
    c = _as(_client(system), "tok-admin")
    base = "/api/v1/tw/FrmWTWSix"
    r = c.post(f"{base}/save", json={"head": {"widget_name": "보여줘", "secret": "NEWPW"}}).json()
    assert r["show"] == [{"label": "임시 비밀번호", "value": "TMP-1234", "copy": True}]
    assert "NEWPW" not in str(r) and "secret" not in r
    r = c.post(f"{base}/save", json={"head": {"widget_name": "x"}}).json()
    assert set(r) == {"key", "message"}


def test_definition_checks_26():
    import pytest as _pt

    with _pt.raises(ValueError):
        @screen("FrmWTWBad4")
        class Bad4(Screen):
            head = Head(key=["a"], fields=[F("a", "a")])
            tabs = [Tab(id="t", label="t", blocks=[], head_fields=["nope"])]

    with _pt.raises(ValueError):
        @screen("FrmWTWBad5")
        class Bad5(Screen):
            sheets = [Sheet(id="s", label="s", key=[], columns=[F("x", "x", default="@cond.none")])]


def test_same_row_in_two_sheets_one_transaction(system):
    """같은 행이 한 저장 요청의 두 시트에 나와도 낙관적 잠금이 앞 시트의 갱신 때문에 거절하지 않는다."""
    from datetime import datetime, timedelta

    from plant_common import clock
    from plant_common.screen import check_updated_at

    t0 = datetime(2026, 12, 1, 9, 0, 0)
    with clock.freeze(t0), system.database.session() as s:
        s.add(toy.Widget(widget_cd="X", widget_name="x"))
    with clock.freeze(t0 + timedelta(minutes=5)), system.database.session() as s:
        w = s.scalars(select(toy.Widget)).one()
        check_updated_at(w, t0.isoformat())
        w.widget_name = "y"
        s.flush()
        assert w.updated_at == t0 + timedelta(minutes=5)
        check_updated_at(w, t0.isoformat())  # 두 번째 시트: 처음 본 값과 비교하므로 통과
        import pytest as _pt

        with _pt.raises(Conflict):
            check_updated_at(w, (t0 - timedelta(minutes=1)).isoformat())


def test_save_rows_rejects_row_of_another_parent(system):
    """키가 일련번호 하나인 테이블: 다른 문서(부모)의 행 키를 넣어 고치거나 지울 수 없다."""
    import pytest as _pt

    from plant_common.errors import Invalid
    from plant_common.screen import save_rows

    fields = [F("widget_seq", "위젯", "int"), F("widget_name", "이름")]
    with system.database.session() as s:
        s.add_all([toy.Widget(widget_cd="PA", widget_name="mine"), toy.Widget(widget_cd="PB", widget_name="theirs")])
        s.flush()
        mine = s.scalars(select(toy.Widget).where(toy.Widget.widget_cd == "PA")).one()
        theirs = s.scalars(select(toy.Widget).where(toy.Widget.widget_cd == "PB")).one()
        kw = dict(parent={"widget_cd": "PA"}, fields=fields, block="w", serl=None, key=["widget_seq"])
        for state in ("U", "D"):
            with _pt.raises(Invalid):
                save_rows(s, toy.Widget, [{"_state": state, "widget_seq": theirs.widget_seq, "widget_name": "hacked",
                                           "updated_at": theirs.updated_at.isoformat()}], **kw)
        assert theirs.widget_name == "theirs"
        out = save_rows(s, toy.Widget, [{"_state": "U", "widget_seq": mine.widget_seq, "widget_name": "ok",
                                         "updated_at": mine.updated_at.isoformat()}], **kw)
        assert [w.widget_name for w in out] == ["ok"]
        s.rollback()


# ---------- 규격 2.6절: 처리 버튼이 화면의 값을 같이 보내고(send), 응답으로 화면의 값을 바꾼다(patch) ----------
SENT = {}


@screen("FrmWTWSend")
class SendScreen(Screen):
    name = "보내기"
    kind = "입력"
    cond = [F("from_date", "시작일", "date", required=True), F("status", "상태", "code", major="1018")]
    head = Head(key=["widget_seq"], fields=[F("widget_seq", "위젯", "int", hidden=True),
                                             F("widget_name", "이름", required=True), F("price", "단가", "price"),
                                             F("amt", "금액", "amount", amount=True), F("secret", "비밀", "password")])
    sheets = [Sheet(id="parts", label="부품", key=["serl"], columns=[
        F("serl", "순번", "int"), F("part_name", "부품명", required=True), F("qty", "수량", "qty"),
        F("st", "상태", "code", major="1018"), F("amt", "금액", "amount", amount=True)])]
    actions = [Action(id="plain", label="그냥", need="read", scope="none"),
               Action(id="all", label="모두", need="read", scope="none", send=["cond", "head", "sheets"]),
               Action(id="only_cond", label="조건만", need="read", scope="none", send=["cond"])]

    def action_plain(self, ctx, key, rows, params):
        SENT["plain"] = (ctx.cond, ctx.head, ctx.sheets)
        return {}

    def action_all(self, ctx, key, rows, params):
        SENT["all"] = (ctx.cond, ctx.head, ctx.sheets, key, rows)
        price = (ctx.head or {}).get("price") or 0
        return {"patch": {"head": {"price": price * 2, "amt": 1000, "secret": "LEAK"},
                          "sheets": {"parts": [{"serl": 1, "qty": __import__("decimal").Decimal("1.50000"),
                                                "st": code("1018", "확정"), "amt": 500}]}},
                "rows": {"parts": [{"_state": "A", "part_name": "새"}]}}

    def action_only_cond(self, ctx, key, rows, params):
        SENT["only_cond"] = (ctx.cond, ctx.head, ctx.sheets)
        return {"message": "조건만"}


def test_action_send_and_patch(system):
    from datetime import date
    from decimal import Decimal

    c = _as(_client(system), "tok-admin")
    base = "/api/v1/tw/FrmWTWSend"
    acts = {a["id"]: a for a in c.get(f"{base}/def").json()["def"]["actions"]}
    assert "send" not in acts["plain"] and acts["all"]["send"] == ["cond", "head", "sheets"]  # 빈 send는 정의 JSON에 없다
    body = {"cond": {"from_date": "2026-12-01"}, "head": {"widget_name": "", "price": "12.5"},
            "sheets": {"parts": [{"_state": "U", "serl": "1", "part_name": "", "qty": "2"}]}, "key": {"widget_seq": 1},
            "rows": [{"x": 1}]}
    # send가 빈 버튼: 보낸 값이 있어도 ctx에 넣지 않는다(기존 동작)
    assert c.post(f"{base}/actions/plain", json=body).status_code == 200 and SENT["plain"] == (None, None, None)
    # 저장 때와 같은 값 변환, 필수 검사는 하지 않는다(이름·부품명이 비어도 통과)
    r = c.post(f"{base}/actions/all", json=body)
    assert r.status_code == 200, r.text
    cond, head, sheets, key, rows = SENT["all"]
    assert cond == {"from_date": date(2026, 12, 1)} and head["price"] == Decimal("12.5") and head["widget_name"] is None
    assert sheets == {"parts": [{"_state": "U", "serl": 1, "part_name": None, "qty": Decimal("2")}]}
    assert key == {"widget_seq": 1} and rows == [{"x": 1}]
    # patch: 숫자는 문자열, 코드 이름, password 칸은 빠진다. rows(새 행)와 같이 온다
    p = r.json()["patch"]
    assert p["head"] == {"price": "25", "amt": 1000} and "LEAK" not in r.text
    assert p["sheets"]["parts"] == [{"serl": 1, "qty": "1.5", "st": code("1018", "확정"), "st_nm": "확정", "amt": 500}]
    assert r.json()["rows"]["parts"][0]["_state"] == "A"
    # send에 없는 것, 안 온 것은 None
    assert c.post(f"{base}/actions/only_cond", json=body).status_code == 200
    assert SENT["only_cond"][1:] == (None, None) and SENT["only_cond"][0]["from_date"] == date(2026, 12, 1)
    assert c.post(f"{base}/actions/all", json={}).status_code == 200 and SENT["all"][:3] == (None, None, None)
    # 값이 틀리면 저장 때와 같은 422
    r = c.post(f"{base}/actions/all", json={"cond": {"from_date": "x"}, "sheets": {"parts": [{"qty": "1.123456"}]}})
    assert r.status_code == 422
    assert [(e["block"], e["row"], e["field"]) for e in r.json()["errors"]] == [("cond", None, "from_date"), ("parts", 0, "qty")]
    assert c.post(f"{base}/actions/all", json={"sheets": {"nope": []}}).status_code == 422
    # 금액 권한이 없으면 patch에서 금액 칸을 뺀다(화면의 값을 null로 덮지 않는다)
    rd = _as(_client(system), "tok-reader")
    p = rd.post(f"{base}/actions/all", json={"head": {"price": "1"}}).json()["patch"]
    assert p["head"] == {"price": "2"} and "amt" not in p["sheets"]["parts"][0] and p["sheets"]["parts"][0]["serl"] == 1


def test_help_params_in_definition():
    """코드도움 고정 인자(규격 2.6절): 정의 JSON에 나가고, 없으면 나가지 않는다."""
    f = F("in_wh_seq", "입고창고", "help", help="wh", help_ctx=["biz_unit_seq"], help_params={"wh_type": "현장창고"})
    assert f.model_dump(exclude_none=True)["help_params"] == {"wh_type": "현장창고"}
    assert "help_params" not in F("x", "x", "help", help="wh").model_dump(exclude_none=True)
