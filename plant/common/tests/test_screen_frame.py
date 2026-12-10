"""ERP 01 검토 지적(공용 화면 틀): 금액 권한의 쓰기 경로, 시트 플래그·기본키, 엑셀 수식 주입, 외부사원 코드도움, 요청 모양 오류."""

import io
from datetime import datetime

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import Integer, select
from sqlalchemy.orm import Mapped, mapped_column

from plant_common.codes import code
from plant_common.db import AuditMixin, CompanyMixin
from plant_common.db.types import Int, NStr
from plant_common.errors import install_error_handlers
from plant_common.screen import (
    Action, F, Head, Screen, ScreenApi, ScreenAuth, Sheet, apply, codehelp, save_rows, screen,
)
from plant_common.security.tokens import csrf_for
from plant_common.web import Principal, SessionAuth

from . import toy


class FrameDoc(toy.Base, CompanyMixin, AuditMixin):
    __tablename__ = "tw_frame_doc"
    doc_seq: Mapped[int] = mapped_column(Int, primary_key=True, autoincrement=True)
    doc_name: Mapped[str] = mapped_column(NStr(50))
    amt: Mapped[int | None] = mapped_column(Integer)
    raw_amt: Mapped[int | None] = mapped_column(Integer)
    need_amt: Mapped[int | None] = mapped_column(Integer)


class FrameLine(toy.Base, CompanyMixin, AuditMixin):
    __tablename__ = "tw_frame_line"
    doc_seq: Mapped[int] = mapped_column(Int, primary_key=True)
    serl: Mapped[int] = mapped_column(Int, primary_key=True)
    memo: Mapped[str | None] = mapped_column(NStr(50))
    line_amt: Mapped[int | None] = mapped_column(Integer)


USERS = {
    "tok-admin": Principal(user_seq=1, user_id="admin", is_admin=True),
    "tok-noamt": Principal(user_seq=2, user_id="noamt"),
    "tok-ext": Principal(user_seq=3, user_id="ext", is_ext=True),
}
READABLE_FOR_EXT = {"FrmWTWFrame"}


class Provider:
    def screen_auth(self, session, user, program_id):
        if user.is_admin:
            return ScreenAuth.full()
        if user.is_ext and program_id not in READABLE_FOR_EXT:
            return ScreenAuth()
        return ScreenAuth(can_read=True, can_rw=True, can_excel=True, can_amount=False)

    def action_allowed(self, session, user, action_cd):
        return True

    def program_seq(self, session, program_id):
        return 98


LINE_COLS = [F("serl", "순번", "int"), F("memo", "메모"), F("line_amt", "금액", "amount", amount=True)]


@screen("FrmWTWFrame")
class FrameScreen(Screen):
    name = "틀시험"
    kind = "입력"
    head = Head(key=["doc_seq"], fields=[
        F("doc_seq", "문서", "int", hidden=True),
        F("doc_name", "이름", required=True),
        F("amt", "금액", "amount", amount=True),
        F("raw_amt", "직접금액", "amount", amount=True),
        F("updated_at", "최종작업일시", "datetime", readonly=True),
    ])
    sheets = [
        Sheet(id="lines", label="행", key=["doc_seq", "serl"], columns=LINE_COLS),
        Sheet(id="noadd", label="추가불가", key=["doc_seq", "serl"], columns=LINE_COLS, row_add=False),
        Sheet(id="nodel", label="삭제불가", key=["doc_seq", "serl"], columns=LINE_COLS, row_delete=False),
        Sheet(id="ro", label="읽기전용", key=["doc_seq", "serl"], columns=LINE_COLS, editable=False),
    ]
    actions = [Action(id="show", label="보이기", need="read", scope="none", send=["head", "sheets"])]

    def query(self, ctx, cond, key):
        s = ctx.session
        d = s.get(FrameDoc, int(key["doc_seq"])) if key and key.get("doc_seq") else None
        if d is None:
            return {"head": None, "sheets": {"lines": {"rows": []}}}
        lines = s.scalars(select(FrameLine).where(FrameLine.doc_seq == d.doc_seq).order_by(FrameLine.serl)).all()
        head = {f.name: getattr(d, f.name, None) for f in self.head.fields}
        return {"head": head, "sheets": {"lines": {"rows": [
            {"doc_seq": x.doc_seq, "serl": x.serl, "memo": x.memo, "line_amt": x.line_amt} for x in lines]}}}

    def save(self, ctx, head, sheets):
        s = ctx.session
        d = s.get(FrameDoc, head["doc_seq"]) if head.get("doc_seq") else FrameDoc()
        apply(d, head, self.head.fields, is_new=d.doc_seq is None)
        d.raw_amt = head.get("raw_amt")  # 화면이 apply를 거치지 않고 요청 값을 직접 읽는다
        if d.doc_seq is None:
            d.amt = d.amt if d.amt is not None else 7  # 새 문서의 서버 계산 값
        s.add(d)
        s.flush()
        for sid in ("lines", "noadd", "nodel", "ro"):
            save_rows(s, FrameLine, sheets.get(sid, []), parent={"doc_seq": d.doc_seq},
                      fields=self.sheet(sid).columns, block=sid)
        return {"key": {"doc_seq": d.doc_seq}}

    def action_show(self, ctx, key, rows, params):
        return {"result": {"line_amt": 5, "amt": 9, "nested": [{"raw_amt": 1, "other": 2}]},
                "echo": {"head": ctx.head, "sheets": ctx.sheets, "rows": rows}}


@screen("FrmWTWFrameReq")
class FrameReqScreen(Screen):
    name = "필수금액"
    kind = "입력"
    head = Head(key=["doc_seq"], fields=[
        F("doc_seq", "문서", "int", hidden=True),
        F("doc_name", "이름", required=True),
        F("need_amt", "필수금액", "amount", amount=True, required=True),
    ])
    sheets = [Sheet(id="lines", label="행", key=["doc_seq", "serl"], columns=[
        F("serl", "순번", "int"), F("memo", "메모"), F("line_amt", "금액", "amount", amount=True, required=True)])]

    def save(self, ctx, head, sheets):
        s = ctx.session
        d = s.get(FrameDoc, head["doc_seq"]) if head.get("doc_seq") else FrameDoc()
        apply(d, head, self.head.fields, is_new=d.doc_seq is None)
        s.add(d)
        s.flush()
        save_rows(s, FrameLine, sheets.get("lines", []), parent={"doc_seq": d.doc_seq},
                  fields=self.sheet("lines").columns, block="lines")
        return {"key": {"doc_seq": d.doc_seq}}


@screen("FrmWTWFrameCols")
class FrameColsScreen(Screen):
    """기본키·읽기 전용·hidden 칸이 요청 값을 받는지."""
    name = "칸시험"
    kind = "입력"
    head = Head(key=["doc_seq"], fields=[
        F("doc_seq", "문서", "int", hidden=True),
        F("doc_name", "이름", required=True),
        F("raw_amt", "읽기전용", "int", readonly=True),
        F("need_amt", "숨김", "int", hidden=True),
    ])
    sheets = [Sheet(id="lines", label="행", key=["doc_seq", "serl"], columns=[
        F("doc_seq", "문서", "int"), F("serl", "순번", "int"), F("memo", "메모")])]

    def save(self, ctx, head, sheets):
        s = ctx.session
        d = s.get(FrameDoc, head["doc_seq"]) if head.get("doc_seq") else FrameDoc()
        apply(d, head, self.head.fields, is_new=d.doc_seq is None)
        s.add(d)
        s.flush()
        save_rows(s, FrameLine, sheets.get("lines", []), parent={"doc_seq": d.doc_seq},
                  fields=self.sheet("lines").columns, block="lines")
        return {"key": {"doc_seq": d.doc_seq}}


@codehelp("tw_frame_help", columns=[("code", "코드")], value="code")
def _frame_help(h):
    return [{"code": "ok", "ctx": sorted(h.ctx)}]


def _client(system):
    sa = SessionAuth(database=system.database, cookie_name="toy_session", secret="s3",
                     loader=lambda s, raw: USERS.get(raw))
    api = ScreenApi(database=system.database, session_auth=sa, provider=Provider())
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(api.router())
    app.include_router(api.common_router())
    return TestClient(app)


def _as(c, token):
    c.cookies.set("toy_session", token)
    c.headers["X-CSRF-Token"] = csrf_for("s3", token)
    return c


BASE = "/api/v1/tw/FrmWTWFrame"


def _new_doc(c, **head):
    r = c.post(f"{BASE}/save", json={"head": {"doc_name": "문서", "amt": 100, "raw_amt": 200, **head},
                                      "sheets": {"lines": [{"_state": "A", "memo": "a", "line_amt": 300}]}})
    assert r.status_code == 200, r.text
    return r.json()["key"]


def _db_state(system, doc_seq):
    with system.database.session() as s:
        d = s.get(FrameDoc, doc_seq)
        lines = s.scalars(select(FrameLine).where(FrameLine.doc_seq == doc_seq).order_by(FrameLine.serl)).all()
        return (d.amt, d.raw_amt), [(x.serl, x.memo, x.line_amt) for x in lines]


# ---------- 지적 1: 금액 권한이 쓰기 경로에 걸린다 ----------
def test_1_save_without_amount_auth_keeps_existing_amounts(system):
    key = _new_doc(_as(_client(system), "tok-admin"))
    assert _db_state(system, key["doc_seq"]) == ((100, 200), [(1, "a", 300)])
    c = _as(_client(system), "tok-noamt")
    # 사용자가 조회한 화면(금액은 null)을 그대로 저장하고, 임의의 금액도 실어 보낸다
    q = c.post(f"{BASE}/query", json={"cond": {}, "key": key}).json()
    assert q["head"]["amt"] is None
    head = {**q["head"], "doc_name": "고침", "amt": 999999, "raw_amt": 888888}
    lines = [{**r, "_state": "U", "memo": "b", "line_amt": 777777} for r in q["sheets"]["lines"]["rows"]]
    r = c.post(f"{BASE}/save", json={"head": head, "sheets": {"lines": lines}})
    assert r.status_code == 200, r.text
    assert _db_state(system, key["doc_seq"]) == ((100, None), [(1, "b", 300)])  # raw_amt는 화면이 직접 읽는 값: 버려져 None
    # 새 문서: 보낸 금액을 쓰지 않고 서버 계산 값/기본값
    k2 = c.post(f"{BASE}/save", json={"head": {"doc_name": "새것", "amt": 555, "raw_amt": 555},
                                       "sheets": {"lines": [{"_state": "A", "memo": "n", "line_amt": 555}]}}).json()["key"]
    assert _db_state(system, k2["doc_seq"]) == ((7, None), [(1, "n", None)])


def test_1_amount_required_new_row_is_403_but_update_is_fine(system):
    c = _as(_client(system), "tok-noamt")
    base = "/api/v1/tw/FrmWTWFrameReq"
    admin = _as(_client(system), "tok-admin")
    key = admin.post(f"{base}/save", json={"head": {"doc_name": "d", "need_amt": 5},
                                           "sheets": {"lines": [{"_state": "A", "memo": "m", "line_amt": 6}]}}).json()["key"]
    r = c.post(f"{base}/save", json={"head": {"doc_name": "d2"}, "sheets": {}})
    assert r.status_code == 403 and "금액 권한이 없어 입력할 수 없습니다" in r.json()["message"]
    r = c.post(f"{base}/save", json={"head": {"doc_seq": key["doc_seq"], "doc_name": "d2", "need_amt": None},
                                      "sheets": {"lines": [{"_state": "A", "memo": "x", "line_amt": 1}]}})
    assert r.status_code == 403
    # 고치는 행은 금액을 비워 보내도(가려진 화면) 필수 오류 없이 기존 값이 남는다
    r = c.post(f"{base}/save", json={"head": {"doc_seq": key["doc_seq"], "doc_name": "d2", "need_amt": None},
                                      "sheets": {"lines": [{"_state": "U", "doc_seq": key["doc_seq"], "serl": 1,
                                                            "memo": "m2", "line_amt": None}]}})
    assert r.status_code == 200, r.text
    with system.database.session() as s:
        assert s.get(FrameDoc, key["doc_seq"]).need_amt == 5
        assert s.get(FrameLine, (key["doc_seq"], 1)).line_amt == 6


def test_1_action_masks_result_and_strips_sent_amounts(system):
    key = _new_doc(_as(_client(system), "tok-admin"))
    body = {"head": {"doc_name": "n", "amt": 1}, "sheets": {"lines": [{"_state": "U", "serl": 1, "line_amt": 9, "memo": "z"}]},
            "rows": [{"serl": 1, "line_amt": 9, "memo": "z"}]}
    r = _as(_client(system), "tok-noamt").post(f"{BASE}/actions/show", json=body).json()
    assert r["result"] == {"line_amt": None, "amt": None, "nested": [{"raw_amt": None, "other": 2}]}
    assert r["echo"]["head"] == {"doc_name": "n"}
    assert r["echo"]["sheets"] == {"lines": [{"_state": "U", "serl": 1, "memo": "z"}]}
    assert r["echo"]["rows"] == [{"serl": 1, "memo": "z"}]
    # 금액 권한이 있으면 그대로
    r = _as(_client(system), "tok-admin").post(f"{BASE}/actions/show", json=body).json()
    assert r["result"]["line_amt"] == 5 and r["echo"]["head"]["amt"] == 1 and r["echo"]["rows"][0]["line_amt"] == 9
    assert key


# ---------- 지적 2: 시트 플래그와 기본키 ----------
def test_2_sheet_flags_enforced_on_save(system):
    c = _as(_client(system), "tok-admin")
    key = _new_doc(c)
    h = {"doc_seq": key["doc_seq"], "doc_name": "x"}

    def post(sid, rows):
        return c.post(f"{BASE}/save", json={"head": h, "sheets": {sid: rows}})

    assert post("noadd", [{"_state": "A", "memo": "a"}]).status_code == 422
    assert post("nodel", [{"_state": "D", "doc_seq": key["doc_seq"], "serl": 1}]).status_code == 422
    for st in ("A", "U", "D"):
        assert post("ro", [{"_state": st, "doc_seq": key["doc_seq"], "serl": 1}]).status_code == 422
    # 허용된 쪽은 된다
    assert post("noadd", [{"_state": "U", "doc_seq": key["doc_seq"], "serl": 1, "memo": "u"}]).status_code == 200
    assert post("nodel", [{"_state": "A", "memo": "added"}]).status_code == 200
    e = post("noadd", [{"_state": "A"}]).json()["errors"][0]
    assert (e["block"], e["row"]) == ("noadd", 0)


def test_2_apply_does_not_overwrite_primary_key(system):
    with system.database.session() as s:
        d = FrameDoc(doc_name="a")
        s.add(d)
        s.flush()
        other = d.doc_seq + 1
        fields = [F("doc_seq", "문서", "int"), F("doc_name", "이름")]
        apply(d, {"doc_seq": other, "doc_name": "b"}, fields, is_new=False)
        assert d.doc_seq == other - 1 and d.doc_name == "b"  # 기존 행의 기본키는 그대로
        new = FrameDoc()
        apply(new, {"doc_seq": 12345, "doc_name": "c"}, fields, is_new=True)
        assert new.doc_seq is None  # 자동 증가 키는 요청 값을 받지 않는다
        line = FrameLine(doc_seq=d.doc_seq, serl=4)
        apply(line, {"doc_seq": 99, "serl": 77, "memo": "m"}, LINE_COLS + [F("doc_seq", "문서", "int")], is_new=True)
        assert (line.doc_seq, line.serl, line.memo) == (d.doc_seq, 4, "m")  # 부모 키·채번한 키는 덮지 않는다
        s.rollback()


def test_2_save_rows_serl_not_overwritten_by_blank_request(system):
    """serl 칸이 readonly가 아니어도 서버가 채번한 값을 요청의 빈 값이 지우지 않는다."""
    with system.database.session() as s:
        d = FrameDoc(doc_name="a")
        s.add(d)
        s.flush()
        cols = [F("serl", "순번", "int"), F("memo", "메모")]
        out = save_rows(s, FrameLine, [{"_state": "A", "serl": None, "memo": "x"}, {"_state": "A", "serl": 50, "memo": "y"}],
                        parent={"doc_seq": d.doc_seq}, fields=cols, block="lines")
        assert [x.serl for x in out] == [1, 50]
        s.rollback()


def test_2_readonly_and_hidden_fields(system):
    """readonly 칸은 요청 값을 받지 않는다(못박기). hidden이면서 readonly가 아닌 칸은 틀이 막지 않는다(화면이 정한다)."""
    c = _as(_client(system), "tok-admin")
    base = "/api/v1/tw/FrmWTWFrameCols"
    key = c.post(f"{base}/save", json={"head": {"doc_name": "a", "raw_amt": 5, "need_amt": 6}, "sheets": {}}).json()["key"]
    with system.database.session() as s:
        d = s.get(FrameDoc, key["doc_seq"])
        assert d.raw_amt is None and d.need_amt == 6
    # 기존 문서의 기본키(머리·행)를 요청이 바꿀 수 없다
    r = c.post(f"{base}/save", json={"head": {"doc_seq": key["doc_seq"], "doc_name": "b"},
                                     "sheets": {"lines": [{"_state": "A", "doc_seq": 999, "serl": None, "memo": "m"}]}})
    assert r.status_code == 200
    with system.database.session() as s:
        assert s.get(FrameLine, (key["doc_seq"], 1)).memo == "m" and s.get(FrameLine, (999, 1)) is None


# ---------- 지적 3: 엑셀 수식 주입 ----------
def test_3_excel_formula_injection_and_numbers(system):
    from openpyxl import load_workbook

    c = _as(_client(system), "tok-admin")
    key = c.post(f"{BASE}/save", json={"head": {"doc_name": "=1+1", "amt": -5, "raw_amt": 12},
                                       "sheets": {"lines": [
                                           {"_state": "A", "memo": "@SUM(A1)", "line_amt": -300},
                                           {"_state": "A", "memo": "-1+1", "line_amt": 0},
                                           {"_state": "A", "memo": "+cmd", "line_amt": 1},
                                           {"_state": "A", "memo": "\tx", "line_amt": 1},
                                           {"_state": "A", "memo": "\rx", "line_amt": 1},
                                           {"_state": "A", "memo": "정상", "line_amt": 1}]}}).json()["key"]


    from plant_common.screen.router import _xlsx

    res = {"head": {"doc_name": "=1+1", "amt": "-5", "raw_amt": "12.50"},
           "sheets": {"lines": {"rows": [{"memo": m, "line_amt": a} for m, a in [
               ("=A1", "-300"), ("+1", "1.5"), ("-x", "***"), ("@a", None), ("\tt", "7"), ("\rr", "8"), ("정상", "-2")]]}}}
    wb = load_workbook(io.BytesIO(_xlsx(FrameScreen(), res)))
    head = wb["머리"]
    assert head["A2"].value == "=1+1" and head["A2"].data_type == "s"
    assert head["B2"].value == -5 and head["B2"].data_type == "n"
    assert head["C2"].value == 12.5
    ws = wb["행"]
    rows = [(ws.cell(i, 2).value, ws.cell(i, 2).data_type, ws.cell(i, 3).value) for i in range(2, 9)]
    assert [x[1] for x in rows[:6]] == ["s"] * 6 and rows[6][1] == "s"
    assert [x[2] for x in rows] == [-300, 1.5, "***", "***", 7, 8, -2]  # 금액 칸의 null은 "***"(가린 값)
    assert all(ws.cell(i, 3).data_type in ("n", "s", "n") for i in range(2, 9))
    assert ws.cell(2, 3).data_type == "n" and ws.cell(8, 3).data_type == "n"
    # 파일 안에 수식 요소가 없다
    import zipfile

    raw = _xlsx(FrameScreen(), res)
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        xml = "".join(z.read(n).decode("utf-8") for n in z.namelist() if n.startswith("xl/worksheets/"))
    assert "<f>" not in xml and "<f " not in xml
    assert key


# ---------- 지적 4: 외부사원의 코드도움 ----------
def test_4_codehelp_for_external_user(system):
    ext = _as(_client(system), "tok-ext")
    url = "/api/v1/sy/codehelp/tw_frame_help"
    assert ext.get(url).status_code == 403  # program_id 없음
    assert ext.get(url, params={"program_id": "FrmWTWFrameReq"}).status_code == 403  # 읽기 권한 없는 화면
    r = ext.get(url, params={"program_id": "FrmWTWFrame", "ctx": '{"include_unused": true, "x": 1}'})
    assert r.status_code == 200 and r.json()["rows"][0]["ctx"] == ["x"]  # include_unused는 무시
    inner = _as(_client(system), "tok-noamt")
    r = inner.get(url, params={"ctx": '{"include_unused": true}'})  # 내부 사용자는 지금대로
    assert r.status_code == 200 and r.json()["rows"][0]["ctx"] == ["include_unused"]


# ---------- 지적 5: 요청 모양 오류는 500이 아니라 422 ----------
def test_5_malformed_requests_are_422(system):
    c = _as(_client(system), "tok-admin")
    assert c.get(f"{BASE}/excel", params={"cond": "{not json"}).status_code == 422
    assert c.get(f"{BASE}/excel", params={"cond": "[1]"}).status_code == 422
    assert c.get("/api/v1/sy/codehelp/tw_frame_help", params={"ctx": "[1]"}).status_code == 422
    for body in ({"cond": [1]}, {"cond": "x"}, {"key": [1]}, {"key": "x"}):
        assert c.post(f"{BASE}/query", json=body).status_code == 422, body
    for body in ({"head": [1]}, {"head": "x"}, {"sheets": [1]}, {"sheets": {"lines": {"a": 1}}},
                 {"sheets": {"lines": [1]}}, {"sheets": {"lines": "x"}}):
        assert c.post(f"{BASE}/save", json=body).status_code == 422, body
    assert c.post(f"{BASE}/delete", json={"key": [1]}).status_code == 422
    for body in ({"key": [1]}, {"rows": {"a": 1}}, {"rows": [1]}, {"params": [1]}, {"head": [1]}, {"sheets": {"lines": [1]}}):
        assert c.post(f"{BASE}/actions/show", json=body).status_code == 422, body


# ---------- 검사 순서: 권한(403) → 요청 모양·시트 제한(422) → 화면의 save ----------
def test_permission_is_checked_before_shape_and_sheet_limits(system):
    class ReadOnlyProvider(Provider):
        def screen_auth(self, session, user, program_id):
            return ScreenAuth(can_read=True, can_rw=False, can_excel=True, can_amount=False)

    sa = SessionAuth(database=system.database, cookie_name="toy_session", secret="s3",
                     loader=lambda s, raw: USERS.get(raw))
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(ScreenApi(database=system.database, session_auth=sa, provider=ReadOnlyProvider()).router())
    c = _as(TestClient(app), "tok-noamt")
    # 읽기 권한만 있는 사용자는 시트 제한을 어기거나 모양이 틀린 요청에도 422가 아니라 403을 받는다
    assert c.post(f"{BASE}/save", json={"head": {}, "sheets": {"noadd": [{"_state": "A"}]}}).status_code == 403
    assert c.post(f"{BASE}/save", json={"head": [1], "sheets": "x"}).status_code == 403
    assert c.post(f"{BASE}/delete", json={"key": [1]}).status_code == 403
