"""`@pop_api`·`pop_ctx`(01 9.5절), 관리 화면과의 분리(7.4절), POP에서 막는 것(8.5절 표의 줄마다), 문서 뷰어(P01-04, 7.10절)·
POP 첨부·작업반 알림 주소(9.4절)."""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi import APIRouter, Body
from fastapi.testclient import TestClient
from sqlalchemy import select

from plant_common import clock
from plant_common import context as ctxmod
from plant_common.codes import code, code_name
from plant_common.db import current_session
from plant_common.errors import Conflict

from mes.modules.md import doc_services as ds
from mes.modules.md.models import MdDrawingItem, MdWorker
from mes.modules.sy import attach_services as att
from mes.modules.sy.models import (
    SyAccountChangeLog, SyDocViewLog, SyPopSession, SyPopTerminal, SyProgUseLog, SyUser,
)
from mes.modules.sy.pop_services import PopCtx, pop_api, pop_ctx
from mes.modules.sy.services import system_user, user_of_worker

from ..conftest import POP_PIN
from ..md.docs_util import as_user, make_std_doc, mk_item, pdf

P = "/api/v1/pop"

# ---------------------------------------------------------------- 시험용 POP 라우터 (03~06이 쓰는 모양 그대로)

_router = APIRouter(prefix="/api/v1/pop/ztest", tags=["pop-test"])


@_router.get("/whoami")
@pop_api(program="P01-04")
def whoami(ctx: PopCtx, q: int | None = None):
    assert current_session() is ctx.session and pop_ctx() is ctx
    return {"ctx": ctx.as_dict(), "q": q, "user_seq": ctxmod.current().user_seq, "program": ctxmod.current().program_id}


@_router.post("/write")
@pop_api("POP.PIN.UNLOCK", program="P01-02", action="저장")
def write(ctx: PopCtx, body: dict = Body(default={})):
    from mes.modules.sy.services import account_log

    account_log(ctx.session, "단말등록", "단말", 990000 + ctx.term_seq, {"mark": body.get("mark")})
    if body.get("fail"):
        if body.get("keep"):
            ctx.keep_writes()
        raise Conflict("일부러 낸 오류입니다.")
    return {"ok": True}


@_router.get("/open")
@pop_api(need_session=False)
def open_(ctx: PopCtx):
    return {"worker_seq": ctx.worker_seq, "term_seq": ctx.term_seq}


@pytest.fixture()
def tapp(app):
    # 정적 파일 마운트(`/`)보다 앞에 두어야 잡힌다(앱을 만든 뒤 붙이는 시험 라우터이므로)
    before = list(app.router.routes)
    app.include_router(_router)
    new = [r for r in app.router.routes if r not in before]
    app.router.routes[:] = new + before
    return app


def _marks(db, mark):
    with db() as s:
        return [l for l in s.scalars(select(SyAccountChangeLog).where(SyAccountChangeLog.target_kind == "단말"))
                if f'"mark": "{mark}"' in l.detail]


# ---------------------------------------------------------------- @pop_api (9.5절)


def test_pop_api_injects_ctx_and_logs_use(tapp, pop_worker, pop_login, db):  # 01 9.5 @pop_api·pop_ctx, 7.15 사용 기록(경로 POP)
    w = pop_worker("TA0001")
    c = pop_login("TA0001")
    r = c.get(f"{P}/ztest/whoami?q=3")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ctx"] == {"term_seq": c.term_seq, "term_no": c.term_no, "plant_seq": c.plant_seq, "crew_seq": c.crew_seq,
                           "worker_seq": w, "emp_no": "TA0001", "pop_session": body["ctx"]["pop_session"]}
    assert len(body["ctx"]["pop_session"]) == 64 and body["q"] == 3 and body["program"] == "P01-04"
    with db() as s:
        assert body["user_seq"] == system_user("SYSTEM", session=s)  # 관리 화면 계정이 없는 작업자 → SYSTEM
        logs = [l for l in s.scalars(select(SyProgUseLog).where(SyProgUseLog.term_seq == c.term_seq))]
        assert len(logs) == 1 and code_name(logs[0].channel) == "POP" and code_name(logs[0].action) == "조회"
        assert logs[0].worker_seq == w and "q=3" in logs[0].params_summary


def test_pop_api_actor_is_worker_account(tapp, pop_login, db):  # 01 6.0 POP에서 만든 행의 작성자 = 작업자(의 계정)
    c = pop_login("190027", crew="WC150-A")  # 박서준: 관리 화면 계정 있음, POP.PIN.UNLOCK 있음
    assert c.post(f"{P}/ztest/write", json={"mark": "m1"}).status_code == 200
    with db() as s:
        u = s.scalars(select(SyUser).where(SyUser.user_id == "190027")).one().user_seq
        log = _marks(db, "m1")[0]
        assert log.created_by == u and log.actor_user_seq == u
        assert code_name(s.scalars(select(SyProgUseLog).order_by(SyProgUseLog.log_seq.desc())).first().action) == "저장"


def test_pop_api_transaction_rollback_and_keep(tapp, pop_login, db):  # 01 9.5 요청 하나 = 트랜잭션 하나, 오류는 {code, message}
    c = pop_login("190027", crew="WC150-A")
    r = c.post(f"{P}/ztest/write", json={"mark": "m2", "fail": True})
    assert r.status_code == 409 and r.json() == {"code": "conflict", "message": "일부러 낸 오류입니다."}
    assert _marks(db, "m2") == []  # 되돌림
    r = c.post(f"{P}/ztest/write", json={"mark": "m3", "fail": True, "keep": True})
    assert r.status_code == 409 and len(_marks(db, "m3")) == 1  # keep_writes()


def test_pop_api_no_terminal_401(tapp, app):  # 01 9.5 단말 없음 401
    r = TestClient(app).get(f"{P}/ztest/whoami")
    assert r.status_code == 401 and r.json()["code"] == "term_unknown"


def test_pop_api_no_session_401(tapp, pop_terminal):  # 01 9.5 세션 없음 401, 단말 키만으로 여는 주소
    c = pop_terminal()
    r = c.get(f"{P}/ztest/whoami")
    assert r.status_code == 401 and r.json()["code"] == "login_required"
    assert c.get(f"{P}/ztest/open").json() == {"worker_seq": None, "term_seq": c.term_seq}


def test_pop_api_function_403(tapp, pop_worker, pop_login, db):  # 01 9.5 기능 없음 403
    pop_worker("TA0002")
    c = pop_login("TA0002")
    r = c.post(f"{P}/ztest/write", json={"mark": "m4"})
    assert r.status_code == 403 and r.json()["code"] == "forbidden" and "기능 권한" in r.json()["message"]
    assert _marks(db, "m4") == []


def test_pop_api_updates_last_input(tapp, pop_worker, pop_login, db):  # 01 9.5 무입력 시각 갱신, 7.4 last_seen
    w = pop_worker("TA0003")
    t0 = clock.now()
    with clock.freeze(t0):
        c = pop_login("TA0003")
    with clock.freeze(t0 + timedelta(minutes=2)):
        c.get(f"{P}/ztest/whoami")
    with db() as s:
        sess = s.scalars(select(SyPopSession).where(SyPopSession.worker_seq == w)).one()
        assert sess.last_input_at == t0 + timedelta(minutes=2)
        assert s.get(SyPopTerminal, c.term_seq).last_seen_at == t0 + timedelta(minutes=2)


def _last_input(db, c):
    with db() as s:
        return s.scalars(select(SyPopSession).where(SyPopSession.term_seq == c.term_seq,
                                                    SyPopSession.ended_at.is_(None))).one().last_input_at


def test_pop_poll_get_keeps_last_input(tapp, pop_worker, pop_login, db):  # 01 7.5 주기적 읽기(X-Pop-Poll)는 "화면 입력"이 아니다
    pop_worker("TA0003")
    t0 = clock.now()
    with clock.freeze(t0):
        c = pop_login("TA0003")
    with clock.freeze(t0 + timedelta(minutes=2)):
        assert c.get(f"{P}/ztest/whoami", headers={"X-Pop-Poll": "1"}).status_code == 200
    assert _last_input(db, c) == t0  # 무입력 시각은 그대로
    with db() as s:
        assert s.get(SyPopTerminal, c.term_seq).last_seen_at == t0 + timedelta(minutes=2)  # 접속 기록은 갱신
        assert not list(s.scalars(select(SyProgUseLog).where(SyProgUseLog.term_seq == c.term_seq)))  # 사용 기록은 없다
    with clock.freeze(t0 + timedelta(minutes=3)):
        c.get(f"{P}/ztest/whoami")  # 헤더 없는 GET은 입력
    assert _last_input(db, c) == t0 + timedelta(minutes=3)


@pytest.mark.parametrize("path", ["/qi/point?wo=999999", "/ht/panel?wo=999999", "/pp/main"])
def test_pop_poll_header_applies_to_all_pop_gets(tapp, pop_login, db, path):  # 01 7.5 헤더 처리는 pp/main만이 아니라 모든 POP GET(패널 주소 포함)
    c = pop_login("190027", crew="WC150-A")
    t0 = clock.now()
    with clock.freeze(t0 + timedelta(minutes=1)):
        r = c.get(f"/api/v1/pop{path}", headers={"X-Pop-Poll": "1"})
    assert r.status_code < 500, r.text  # 없는 작업지시여도 오류 본문만 다르고, 무입력 시각은 갱신되지 않아야 한다
    assert _last_input(db, c) <= t0
    with clock.freeze(t0 + timedelta(minutes=2)):
        c.get(f"/api/v1/pop{path}")  # 헤더가 없으면 입력
    assert _last_input(db, c) == t0 + timedelta(minutes=2)


def test_pop_poll_header_ignored_on_write(tapp, pop_login, db):  # 쓰기 요청은 헤더가 있어도 입력이다
    c = pop_login("190027", crew="WC150-A")
    t0 = clock.now()
    with clock.freeze(t0 + timedelta(minutes=2)):
        r = c.post(f"{P}/ztest/write", json={"mark": "poll-post"}, headers={"X-Pop-Poll": "1"})
        assert r.status_code == 200, r.text
    assert _last_input(db, c) == t0 + timedelta(minutes=2)
    with db() as s:
        assert len(list(s.scalars(select(SyProgUseLog).where(SyProgUseLog.term_seq == c.term_seq)))) >= 1


def test_pop_poll_only_session_goes_idle(tapp, pop_worker, pop_login, db):  # 주기적 읽기만 계속해도 SY.POP.IDLE이 끝낸다
    from mes.modules.sy.pop_services import pop_idle_sweep

    w = pop_worker("TA0004")
    t0 = clock.now()
    with clock.freeze(t0):
        c = pop_login("TA0004")
    for m in (1, 2, 3, 4):
        with clock.freeze(t0 + timedelta(minutes=m)):
            assert c.get(f"{P}/ztest/whoami", headers={"X-Pop-Poll": "1"}).status_code == 200
    with clock.freeze(t0 + timedelta(minutes=5)):
        with db() as s:
            assert pop_idle_sweep(session=s) == 1
        r = c.get(f"{P}/ztest/whoami", headers={"X-Pop-Poll": "1"})
        assert r.status_code == 401 and r.json()["code"] == "session_ended"
    with db() as s:
        sess = s.scalars(select(SyPopSession).where(SyPopSession.worker_seq == w)).one()
        assert code_name(sess.end_kind) == "자동(무입력)"


def test_pop_api_rejects_foreign_origin(tapp, pop_login):  # 01 7.4 CSRF: SameSite=Strict + 출처 확인
    c = pop_login("190027", crew="WC150-A")
    r = c.post(f"{P}/ztest/write", json={"mark": "m5"}, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403 and r.json()["code"] == "bad_origin"
    r = c.post(f"{P}/ztest/write", json={"mark": "m5"}, headers={"Sec-Fetch-Site": "same-site"})
    assert r.status_code == 403
    assert c.post(f"{P}/ztest/write", json={"mark": "m5"}, headers={"Origin": "http://testserver",
                                                                    "Sec-Fetch-Site": "same-origin"}).status_code == 200


def test_pop_api_decorator_contract():  # 01 9.5: 쓰는 법을 어기면 등록 때 바로 알린다
    with pytest.raises(TypeError):
        pop_api()(lambda x: x)  # ctx 인자가 없다

    async def af(ctx: PopCtx):
        return {}

    with pytest.raises(TypeError):
        pop_api()(af)


# ---------------------------------------------------------------- 관리 화면과 분리 (7.4절 5행, 8.5절 마지막 줄)


def test_pop_cookies_do_not_open_admin_api(pop_login):  # 01 7.4 분리, 8.5 POP 세션으로 관리 화면 API → 401
    c = pop_login("190027", crew="WC150-A")
    assert c.get("/api/v1/mes/auth/me").status_code == 401
    assert c.get("/api/v1/mes/sy/menu").status_code == 401
    # 쿠키를 관리 화면 경로에 억지로 실어도 관리 화면은 `mes_session`만 읽는다
    forced = TestClient(c.app)
    forced.cookies.set("pop_sess", c.cookies.get("pop_sess"))
    forced.cookies.set("pop_term", "x")
    assert forced.get("/api/v1/mes/auth/me").status_code == 401


def test_admin_session_does_not_open_pop(admin):  # 01 7.4 분리: POP 주소는 관리 화면 세션 쿠키를 받지 않는다
    assert admin.get("/api/v1/mes/auth/me").status_code == 200
    r = admin.get(f"{P}/terminal")
    assert r.status_code == 401 and r.json()["code"] == "term_unknown"
    assert admin.get(f"{P}/notices").status_code == 401


def test_pop_cookies_are_path_scoped(pop_login):  # 01 7.4 쿠키 경로 `/api/v1/pop`
    c = pop_login("190027", crew="WC150-A")
    paths = {ck.name: ck.path for ck in c.cookies.jar}
    assert paths["pop_term"] == "/api/v1/pop" and paths["pop_sess"] == "/api/v1/pop"


# ---------------------------------------------------------------- 8.5절 POP에서 막는 것 (줄마다)


def test_85_unregistered_device(app):  # 8.5 등록되지 않은 기기 → P01-01(401 term_unknown)
    assert TestClient(app).post(f"{P}/auth/login", json={"emp_no": "190027", "pin": POP_PIN}).json()["code"] == "term_unknown"


@pytest.mark.parametrize("status", ["정지", "폐기"])
def test_85_stopped_or_discarded_terminal(pop_terminal, status):  # 8.5 정지·폐기 단말 → 로그인 불가
    c = pop_terminal(status=status)
    r = c.post(f"{P}/auth/login", json={"emp_no": "190027", "pin": POP_PIN})
    assert r.status_code in (401, 403) and r.json()["code"] in ("term_stopped", "term_unknown")


def test_85_pop_unused_plant(pop_terminal, db):  # 8.5 POP 미사용 공장 → 로그인 불가
    from mes.modules.md.models import MdPlant

    c = pop_terminal()
    with db() as s:
        s.get(MdPlant, c.plant_seq).pop_use_yn = False
    assert c.post(f"{P}/auth/login", json={"emp_no": "190027", "pin": POP_PIN}).status_code == 403


def test_85_worker_without_pop_auth(pop_worker, pop_terminal):  # 8.5 POP 권한 없는 작업자
    pop_worker("TA0010", groups=("PRODCTL",))
    assert pop_terminal().post(f"{P}/auth/login", json={"emp_no": "TA0010", "pin": POP_PIN}).json()["result"] == "POP권한없음"


def test_85_not_employed_contract_other_plant(pop_worker, pop_terminal):  # 8.5 재직 아님, 계약기간 밖 (다른 공장은 test_pop_login.test_login_other_plant)
    pop_worker("TA0011", work_status="퇴직")
    pop_worker("TA0012", ext=True, contract_to=clock.today() - timedelta(days=1))
    c = pop_terminal("WC150-A")
    assert c.post(f"{P}/auth/login", json={"emp_no": "TA0011", "pin": POP_PIN}).json()["result"] == "재직아님"
    assert c.post(f"{P}/auth/login", json={"emp_no": "TA0012", "pin": POP_PIN}).json()["result"] == "계약기간밖"


def test_85_pin_locked(pop_worker, pop_terminal):  # 8.5 PIN 잠김(실패 5회)
    pop_worker("TA0014")
    c = pop_terminal()
    for _ in range(5):
        c.post(f"{P}/auth/login", json={"emp_no": "TA0014", "pin": "000999"})
    assert c.post(f"{P}/auth/login", json={"emp_no": "TA0014", "pin": POP_PIN}).json()["result"] == "PIN잠김"


def test_85_idle(pop_worker, pop_login):  # 8.5 무입력 5분 → 자동 로그아웃
    pop_worker("TA0015")
    t0 = clock.now()
    with clock.freeze(t0):
        c = pop_login("TA0015")
    with clock.freeze(t0 + timedelta(minutes=5)):
        assert c.get(f"{P}/terminal").json()["worker"] is None


# ---------------------------------------------------------------- 문서 뷰어 (P01-04, 7.10절, 8.5 등급 상한·인쇄·내려받기)


@pytest.fixture()
def docs_world(db, make_user, pop_worker):
    """유효한 대외비 작업표준서(발췌본 사내, 공정 TDP1) + 대외비 도면(품목 TDP-I1). 보는 사람: 내부 작업자, 외부직원(WC150-A)."""
    author = make_user("pd_author", groups=["PRODCTL"])
    with db() as s:
        doc, rev = make_std_doc(s, "작업표준서", author=author, proc_cd="TDP1", grade="대외비")
        ds.rev_set_extract(rev.doc_rev_seq, "extract.pdf", pdf("발췌본"), "사내", session=s)
        rev.status = code("1510", "유효")
        doc.current_rev_seq = rev.doc_rev_seq
        it = mk_item(s, "TDP-I1", "대외비")
        dwg = ds.dwg_create("TDP-DWG-1", "시험 도면", session=s)
        s.add(MdDrawingItem(dwg_seq=dwg.dwg_seq, item_seq=it))
        with as_user(author):
            drev = ds.rev_create("도면", dwg.dwg_seq, rev_no="B", sec_grade="대외비", session=s)
        att.attach_put(drev.attach_group_seq, [("d.pdf", pdf(pages=3))], "대외비", "자사", "01", "md_drawing_rev",
                       drev.dwg_rev_seq, session=s)
        drev.status, dwg.current_rev_seq = code("1510", "유효"), drev.dwg_rev_seq
        s.flush()
        ids = {"rev": rev.doc_rev_seq, "drev": drev.dwg_rev_seq, "item": it}
    pop_worker("TA0100")
    pop_worker("TA0101", ext=True)
    return ids


def _view_logs(db, worker_seq=None):
    with db() as s:
        q = select(SyDocViewLog).order_by(SyDocViewLog.view_seq)
        if worker_seq is not None:
            q = q.where(SyDocViewLog.worker_seq == worker_seq)
        return [(code_name(l.result), l.term_seq, code_name(l.channel), l.foreman_worker_seq, l.ctx_ref) for l in s.scalars(q)]


def _w(db, emp_no):
    with db() as s:
        return s.scalars(select(MdWorker.worker_seq).where(MdWorker.emp_no == emp_no)).one()


def test_docs_allowed(docs_world, pop_login, db):  # 01 5.38·7.10 허용: 쪽 이미지 + no-store + 열람 기록(POP, 단말)
    c = pop_login("TA0100")
    r = c.get(f"{P}/docs?proc=TDP1&item={docs_world['item']}&ctx=WO-1")
    assert r.status_code == 200 and r.headers["cache-control"] == "no-store"
    docs = {d["doc_kind"]: d for d in r.json()["docs"]}
    wi = docs["작업표준서"]
    assert wi["view_result"] == "허용" and wi["rev_seq"] == docs_world["rev"] and wi["watermark"] and "url" not in wi
    assert docs["도면"]["view_result"] == "허용" and docs["도면"]["sheets"] == ["1", "2", "3"]
    r = c.get(f"{P}/docs/{wi['rev_seq']}/pages/1?kind=작업표준서&ctx=WO-1")
    assert r.status_code == 200 and r.content[:4] == b"\x89PNG" and r.headers["cache-control"] == "no-store"
    assert r.headers["content-type"] == "image/png" and r.headers["x-page-count"] == "2"
    assert c.get(f"{P}/docs/{docs_world['drev']}/pages/1?kind=도면&sheet=2").status_code == 200
    logs = _view_logs(db, _w(db, "TA0100"))
    assert logs[0] == ("보기", c.term_seq, "POP", None, "WO-1")
    assert c.get(f"{P}/docs/{wi['rev_seq']}/pages/1").status_code == 422  # 문서종류가 없으면


def test_docs_extract_with_foreman(docs_world, pop_login, db):  # 01 7.10 외부직원 발췌본: 거부 → 반장 확인 → 발췌본
    c = pop_login("TA0101")
    ext = _w(db, "TA0101")
    docs = {d["doc_kind"]: d for d in c.get(f"{P}/docs?proc=TDP1&item={docs_world['item']}").json()["docs"]}
    assert docs["작업표준서"]["view_result"] == "발췌본" and docs["도면"]["view_result"] == "거부"
    rev = docs_world["rev"]
    r = c.get(f"{P}/docs/{rev}/pages/1?kind=작업표준서")
    assert r.status_code == 403 and r.json()["code"] == "forbidden"
    assert ("거부", c.term_seq, "POP", None, None) in _view_logs(db, ext)  # 거부도 남는다(keep_writes)
    bad = c.post(f"{P}/auth/foreman-confirm", json={"emp_no": "X250031", "pin": POP_PIN, "func_cd": "POP.DOC.EXTRACT",
                                                     "rev_seq": rev}).json()
    assert bad["ok"] is False  # 송지호는 반장이 아니다
    ok = c.post(f"{P}/auth/foreman-confirm", json={"emp_no": "190027", "pin": POP_PIN, "func_cd": "POP.DOC.EXTRACT",
                                                    "rev_seq": rev}).json()
    assert ok["ok"] is True
    r = c.get(f"{P}/docs/{rev}/pages/1?kind=작업표준서&confirm_token={ok['confirm_token']}")
    assert r.status_code == 200 and r.content[:4] == b"\x89PNG" and r.headers["cache-control"] == "no-store"
    foreman = _w(db, "190027")
    assert ("발췌본보기", c.term_seq, "POP", foreman, None) in _view_logs(db, ext)
    # 다른 개정·다른 단말에서는 그 토큰이 통하지 않는다
    assert c.get(f"{P}/docs/{docs_world['drev']}/pages/1?kind=도면&confirm_token={ok['confirm_token']}").status_code == 403
    other = pop_login("TA0101")
    r = other.get(f"{P}/docs/{rev}/pages/1?kind=작업표준서&confirm_token={ok['confirm_token']}")
    assert r.status_code == 403
    with db() as s:  # 사용 기록에 토큰을 남기지 않는다(7.15절)
        assert all(ok["confirm_token"] not in l.params_summary for l in s.scalars(select(SyProgUseLog)))


def test_docs_denied_over_grade(docs_world, pop_login, db):  # 8.5 등급 상한을 넘는 문서 → 거부
    c = pop_login("TA0101")
    r = c.get(f"{P}/docs/{docs_world['drev']}/pages/1?kind=도면")
    assert r.status_code == 403 and "열람 등급 초과" in r.json()["message"]
    assert any(x[0] == "거부" for x in _view_logs(db, _w(db, "TA0101")))


def test_docs_need_login(docs_world, pop_terminal):  # 8.5 인쇄·내려받기: 원본 주소 없음, 로그인한 작업자만
    c = pop_terminal()
    assert c.get(f"{P}/docs?proc=TDP1").status_code == 401
    assert c.get(f"{P}/docs/{docs_world['rev']}/pages/1?kind=작업표준서").status_code == 401


def _issue_group(erp_call, db, out_no: str, files, grade: str) -> tuple[int, int]:
    """POP이 첨부 쪽 이미지를 내주는 문서(출고 통지 `mt_issue`)에 묶음을 단다. 문서를 풀 수 없는 묶음은 POP이 닫는다(attach_guard)."""
    from mes.modules.mt.models import MtIssue

    from ..mt.util import get_issue, row, send

    send(erp_call, db, out_no, [row(1, 1)])
    iss = get_issue(db, out_no).issue_seq
    with db() as s:
        g, serls = att.attach_put(None, files, grade, "자사", "03", "mt_issue", iss, session=s)
        i = s.get(MtIssue, iss)
        i.attach_group_seq = g
        i.sec_grade = code("1511", grade, session=s)
    return g, serls[0]


def test_attach_pop_page(pop_login, db, erp_call):  # 01 7.11 attach_get의 POP 주소 → 쪽 이미지
    c = pop_login("190027", crew="WC150-A")
    w = _w(db, "190027")
    g, serl = _issue_group(erp_call, db, "TO2026PA01", [("a.pdf", pdf(pages=2))], "사내")
    with db() as s:
        url = att.attach_get(g, serl, w, att.CH_POP, session=s)["url"]
    assert url == f"{P}/attach/{g}/{serl}/pages/1"
    r = c.get(url)
    assert r.status_code == 200 and r.content[:4] == b"\x89PNG" and r.headers["cache-control"] == "no-store"
    assert r.headers["x-page-count"] == "2"
    g2, s2 = _issue_group(erp_call, db, "TO2026PA02", [("b.pdf", pdf())], "통제기술")
    r = c.get(f"{P}/attach/{g2}/{s2}/pages/1")
    assert r.status_code == 403  # 문서 등급이 작업자 열람 상한을 넘어 문서 쪽에서 막힌다(열람 기록은 파일 판정이 남기므로 이 경우는 없음)


# ---------------------------------------------------------------- 작업반 알림 띠 (9.4절, 7.12절)


def test_notices_list_and_ack(pop_login, pop_terminal, db):  # 01 7.12 작업반 알림: 띠, [확인]하면 작업반 전체에서 읽음
    from mes.modules.nt.services import nt_put

    c = pop_login("190027", crew="WC150-A")
    with db() as s:
        ids = nt_put("SY-DOC-REV", [("C", c.crew_seq)], {"plant_seq": c.plant_seq},
                     {"title": "시험 표준", "doc_no": "WI-T-001", "rev_no": "1"}, "pop-test-1", session=s)
    assert ids
    t = c.get(f"{P}/terminal").json()
    assert t["notice"]["unread"] >= 1 and "WI-T-001" in t["notice"]["latest"]
    r = c.get(f"{P}/notices").json()
    assert r["unread"] >= 1 and any(n["item_seq"] == ids[0] and n["read_at"] is None for n in r["notices"])
    a = c.post(f"{P}/notices/{ids[0]}/ack", json={}).json()
    assert a["already"] is False and a["read_at"] and a["unread"] == r["unread"] - 1
    other = pop_login("X250031", crew="WC150-A")
    n = [x for x in other.get(f"{P}/notices").json()["notices"] if x["item_seq"] == ids[0]][0]
    assert n["read_at"] and n["read_by_name"] == "박서준"  # 작업반 전체에서 읽음
    w151 = pop_login("190027", crew="WC151-A")  # 다른 작업반 단말에서는 그 알림이 없다
    assert w151.post(f"{P}/notices/{ids[0]}/ack", json={}).status_code == 404
