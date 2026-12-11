"""ERP 사본 가져오기 (01 7.11절 `attach_import_erp`·`attach_import_status`·`SY.ATTACH.FETCH`, 9.3절 주소). ERP는 `peer_erp`로 흉내 낸다."""

from __future__ import annotations

import hashlib
from datetime import datetime, timedelta

import httpx
import pytest
from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.errors import Conflict, Invalid
from plant_common.integration.signing import H_ACCOUNT, H_SIGNATURE, derive_sign_key, signature
from plant_common.jobs import run_task_now

from gw import core
from gw.modules.ifm import notify
from gw.modules.ifm.models import IfLog
from gw.modules.sy.models import SyAttachFile, SyJobRun, SyAttachViewLog
from gw.modules.sy.services import env_set

from tests.ifhelp import ERP_KEY, peer_erp

DATA = b"%PDF-1.4 erp copy"
HASH = hashlib.sha256(DATA).hexdigest()


def ref(name="견적비교표.pdf", data=DATA, key="12-1", **kw):
    return {"file_name": name, "size": len(data), "hash": hashlib.sha256(data).hexdigest(),
            "url": f"/if/v1/erp/files/{key}", **kw}


@pytest.fixture()
def notified():
    got: list = []
    hook = lambda rule, ctx: got.append((rule, ctx))  # noqa: E731
    notify.NOTIFY_HOOKS.append(hook)
    yield got
    notify.NOTIFY_HOOKS.remove(hook)


def importing(db, refs, grade="대외비"):
    with db():
        return core.attach_import_erp(refs, grade, "자사", "04", "ex_draft", 5)


def serving(files: dict[str, bytes], status=200):
    def handler(req: httpx.Request) -> httpx.Response:
        key = req.url.path.rsplit("/", 1)[-1]
        if key not in files:
            return httpx.Response(404, json={"result": "error", "code": "not_found"})
        return httpx.Response(status, content=files[key])

    return handler


def row(db, gseq, serl=1):
    with db() as s:
        f = s.get(SyAttachFile, (gseq, serl))
        s.expunge(f)
        return f


# ---------------------------------------------------------------- attach_import_erp / status


def test_import_creates_group_and_pending_rows(db):  # 7.11 attach_import_erp: 묶음과 파일 행을 바로 만든다(대기, ERP사본)
    gseq = importing(db, [ref(), ref("b.xlsx", b"B", key="12-2")], grade="대외비")
    with db() as s:
        from gw.modules.sy.models import SyAttachGroup

        g = s.get(SyAttachGroup, gseq)
        assert (g.owner_doc, g.src_table, g.src_seq, g.sec_grade, g.data_origin) == (
            "04", "ex_draft", 5, code("1508", "대외비"), code("1509", "자사"))
        assert g.retain_until.year == clock.today().year + 10
        f1, f2 = (s.get(SyAttachFile, (gseq, i)) for i in (1, 2))
        assert (f1.file_name, f1.file_size, f1.erp_file_ref, f1.erp_hash, f1.erp_size) == ("견적비교표.pdf", len(DATA), "12-1", HASH, len(DATA))
        assert f2.erp_file_ref == "12-2"
        assert f1.src_kind == code("1512", "ERP사본") and f1.fetch_status == "대기" and f1.fetch_try == 0
        assert f1.storage_key is None and f1.file_hash is None and f1.sec_grade == code("1508", "대외비")


def test_import_validation(db):  # 7.11 attach_import_erp: 형식·확장자·주소가 틀리면 Invalid(04가 `첨부형식`으로 거절)
    with db():
        assert core.attach_import_erp([], "사내", "자사", "04", "t", 1) is None
        for bad in (ref(url="/if/v1/other/12-1"), ref(url="/if/v1/erp/files/"), ref(url="/if/v1/erp/files/a/b"),
                    ref(hash="zz"), ref(size="x"), ref(name="run.exe"), ref(name="")):
            with pytest.raises(Invalid):
                core.attach_import_erp([bad], "사내", "자사", "04", "t", 1)
        env_set("att.max_file_mb", "1")
        with pytest.raises(Invalid, match="너무 큽니다"):
            core.attach_import_erp([{**ref(), "size": 2 * 1024 * 1024}], "사내", "자사", "04", "t", 1)
        # 주소의 호스트는 보지 않고 경로의 파일 키만 쓴다
        g = core.attach_import_erp([ref(url="http://evil.example/if/v1/erp/files/9-9")], "사내", "자사", "04", "t", 1)
        assert core.attach_import_status(g)["pending"] == 1


def test_import_status(db):  # 7.11 attach_import_status: {all_done, pending, failed}
    with db() as s:
        gseq = core.attach_import_erp([ref(), ref("b.pdf", b"B", key="12-2"), ref("c.pdf", b"C", key="12-3")],
                                      "사내", "자사", "04", "t", 1)
        assert core.attach_import_status(gseq) == {"all_done": False, "pending": 3, "failed": 0}
        s.get(SyAttachFile, (gseq, 1)).fetch_status = "완료"
        s.get(SyAttachFile, (gseq, 2)).fetch_status = "실패"
        assert core.attach_import_status(gseq) == {"all_done": False, "pending": 1, "failed": 1}
        core.attach_delete(gseq, 2, "x")  # 삭제 표시한 것은 세지 않는다
        s.get(SyAttachFile, (gseq, 3)).fetch_status = "완료"
        assert core.attach_import_status(gseq) == {"all_done": True, "pending": 0, "failed": 0}
        # ERP 사본이 아닌 묶음, 묶음 없음
        g2, _ = core.attach_put(None, [{"file_name": "a.pdf", "data": b"x"}], "사내", "자사", "03", "t", 1)
        assert core.attach_import_status(g2)["all_done"] is True and core.attach_import_status(None)["all_done"] is True


# ---------------------------------------------------------------- SY.ATTACH.FETCH


def test_fetch_success_signed_get_and_log(app, db):  # 7.11 SY.ATTACH.FETCH: 서명 GET(본문 자리 빈 문자열), 크기·해시 같으면 완료 + 연동 기록
    gseq = importing(db, [ref()])
    sent = peer_erp(app, serving({"12-1": DATA}))
    run_seq = run_task_now("SY.ATTACH.FETCH")
    (req,) = sent
    assert req.method == "GET" and req.url.path == "/if/v1/erp/files/12-1" and req.content == b""
    assert req.headers[H_ACCOUNT] == "gw-to-erp"
    ts, rid = req.headers["X-IF-Timestamp"], req.headers["X-IF-Request-Id"]
    # 서명 v2: 메서드·경로·쿼리가 든다(본문 자리 빈 문자열)
    assert req.headers[H_SIGNATURE] == signature(derive_sign_key(ERP_KEY), ts, rid, "GET", "/if/v1/erp/files/12-1", "", "")
    f = row(db, gseq)
    assert f.fetch_status == "완료" and f.fetch_try == 1 and f.fetch_error is None and f.file_hash == HASH
    assert f.storage_key
    with db() as s:
        assert core.attach_import_status(gseq)["all_done"] is True
        run = s.get(SyJobRun, run_seq)
        assert run.processed_count == 1 and run.error_count == 0
        (lg,) = s.scalars(select(IfLog).where(IfLog.if_no == "IF-GW-02", IfLog.direction == code("1515", "보냄"))).all()
        assert lg.call_kind == code("1518", "동기") and lg.http_status == 200 and lg.request_id == rid
        assert "12-1" in lg.if_key and "견적비교표.pdf" in lg.if_key and lg.job_run_seq == run_seq and lg.body is None
        assert lg.gw_result == code("1517", "성공") and lg.agent_result == code("1517", "성공")


def test_fetched_copy_is_served_by_get(app, db, make_user):  # 7.11: 받은 사본은 일반 파일처럼 `attach_get`을 거쳐 나간다(대외비 → 화면 보기)
    gseq = importing(db, [ref(name="견적.xlsx")], grade="사내")
    peer_erp(app, serving({"12-1": DATA}))
    run_task_now("SY.ATTACH.FETCH")
    u = make_user("fetchv", name="박열람", emp_no="E300")
    with db():
        r = core.attach_get(gseq, 1, u.user_seq, "D")
        assert r["mode"] == "내려받기" and r.read() == DATA


def test_fetch_hash_mismatch_fails_once_and_notifies(app, db, notified):  # 7.11: 해시가 다르면 실패(다시 받지 않음)와 IF-FAILED
    gseq = importing(db, [ref()])
    sent = peer_erp(app, serving({"12-1": b"tampered content"}))
    run_task_now("SY.ATTACH.FETCH")
    f = row(db, gseq)
    assert f.fetch_status == "실패" and f.fetch_error.startswith("내용 불일치") and f.storage_key is None and f.file_hash is None
    fails = [c for rule, c in notified if rule == "IF-FAILED"]
    assert len(fails) == 1 and fails[0]["if_no"] == "IF-GW-02" and "12-1" in fails[0]["error"] and fails[0]["receivers"] == ["SYSADMIN"]
    run_task_now("SY.ATTACH.FETCH")
    assert len(sent) == 1  # 다시 받지 않는다
    with db():
        assert core.attach_import_status(gseq) == {"all_done": False, "pending": 0, "failed": 1}


def test_fetch_size_mismatch_fails(app, db):  # 7.11: 크기가 달라도 같다
    gseq = importing(db, [{**ref(), "size": 999}])
    peer_erp(app, serving({"12-1": DATA}))
    run_task_now("SY.ATTACH.FETCH")
    assert row(db, gseq).fetch_error.startswith("내용 불일치")


def test_fetch_4xx_fails_without_retry(app, db, notified):  # 7.13 결과 해석: 4xx는 업무 거절 → 재시도 없이 실패 + IF-FAILED
    gseq = importing(db, [ref(key="99-9")])
    sent = peer_erp(app, serving({}))
    run_task_now("SY.ATTACH.FETCH")
    f = row(db, gseq)
    assert f.fetch_status == "실패" and f.fetch_try == 1 and "404" in f.fetch_error and not f.fetch_error.startswith("내용 불일치")
    assert len(sent) == 1 and len([1 for r, _ in notified if r == "IF-FAILED"]) == 1


def test_fetch_5xx_retries_with_backoff_then_fails(app, db, notified):  # 7.11: 5xx·연결 오류는 1·2·4·8·16·32분 간격으로 6회까지, 그 뒤 실패
    clock.set_frozen(datetime(2027, 1, 18, 9, 0, 0))
    gseq = importing(db, [ref()])
    sent = peer_erp(app, lambda req: httpx.Response(503, text="busy"))
    t = clock.now()
    run_task_now("SY.ATTACH.FETCH")
    assert len(sent) == 1 and row(db, gseq).fetch_status == "대기" and row(db, gseq).fetch_try == 1
    run_task_now("SY.ATTACH.FETCH")  # 간격이 안 됐다
    assert len(sent) == 1
    for n, wait in enumerate((1, 2, 4, 8, 16, 32), start=1):
        t += timedelta(minutes=wait) - timedelta(seconds=30)
        clock.set_frozen(t)
        run_task_now("SY.ATTACH.FETCH")
        assert len(sent) == n  # 30초 모자라면 보내지 않는다
        t += timedelta(seconds=30)
        clock.set_frozen(t)
        run_task_now("SY.ATTACH.FETCH")
        assert len(sent) == n + 1
        f = row(db, gseq)
        assert f.fetch_try == n + 1
        assert f.fetch_status == ("대기" if n < 6 else "실패")
    assert "6회" in row(db, gseq).fetch_error and "503" in row(db, gseq).fetch_error
    assert len([1 for r, _ in notified if r == "IF-FAILED"]) == 1
    t += timedelta(hours=2)
    clock.set_frozen(t)
    run_task_now("SY.ATTACH.FETCH")
    assert len(sent) == 7  # 실패한 뒤에는 보내지 않는다
    with db() as s:
        logs = s.scalars(select(IfLog).where(IfLog.if_no == "IF-GW-02").order_by(IfLog.log_seq)).all()
        assert len(logs) == 7 and logs[0].gw_result == code("1517", "경고") and logs[-1].gw_result == code("1517", "실패")


def test_fetch_connection_error_retries_then_recovers(app, db):  # 7.11: 연결 오류도 재시도하고, 나중에 받으면 완료
    clock.set_frozen(datetime(2027, 1, 18, 9, 0, 0))
    gseq = importing(db, [ref()])
    state = {"up": False}

    def handler(req):
        if not state["up"]:
            raise httpx.ConnectError("refused")
        return httpx.Response(200, content=DATA)

    peer_erp(app, handler)
    run_task_now("SY.ATTACH.FETCH")
    f = row(db, gseq)
    assert f.fetch_status == "대기" and "ConnectError" in f.fetch_error
    state["up"] = True
    clock.set_frozen(clock.now() + timedelta(minutes=1))
    run_task_now("SY.ATTACH.FETCH")
    f = row(db, gseq)
    assert f.fetch_status == "완료" and f.fetch_try == 2 and f.fetch_error is None


def test_fetch_without_erp_settings_keeps_pending(app, db, notified):  # 연동 설정(주소·키)이 없으면 파일은 그대로 두고 IF-FAILED 한 번
    gseq = importing(db, [ref()])
    run_seq = run_task_now("SY.ATTACH.FETCH")  # peer_erp를 안 걸었다: 키 없음
    assert row(db, gseq).fetch_status == "대기" and row(db, gseq).fetch_try == 0
    assert [r for r, _ in notified] == ["IF-FAILED"]
    with db() as s:
        assert s.get(SyJobRun, run_seq).error_count == 1
    peer_erp(app, serving({"12-1": DATA}))  # 설정이 풀리면 이어서 받는다
    run_task_now("SY.ATTACH.FETCH")
    assert row(db, gseq).fetch_status == "완료"


def test_fetch_skips_deleted_and_other_kinds(app, db):  # 7.11: 삭제 표시한 사본·직접 올린 파일은 받지 않는다
    g1 = importing(db, [ref()])
    with db():
        core.attach_delete(g1, 1, "필요 없음")
        core.attach_put(None, [{"file_name": "a.pdf", "data": b"x"}], "사내", "자사", "03", "t", 1)
    sent = peer_erp(app, serving({"12-1": DATA}))
    run_task_now("SY.ATTACH.FETCH")
    assert sent == []


def test_job_row_is_the_seeded_one(db):  # 4.7 예약 작업 표: 작업명 SY.ATTACH.FETCH, 간격 1분
    from gw.modules.sy.models import SyJob

    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "SY.ATTACH.FETCH")).one()
        assert j.interval_min == 1 and j.job_name == "ERP 파일 가져오기"


# ---------------------------------------------------------------- [가져오기 다시]


def test_refetch_resets_failed_but_not_mismatch(app, db):  # 5.18 [가져오기 다시]: 실패 → 대기. 해시가 달라 실패한 것은 막는다
    g_net = importing(db, [ref(key="1-1")])
    g_bad = importing(db, [ref(key="2-1")])
    with db() as s:
        a = s.get(SyAttachFile, (g_net, 1))
        a.fetch_status, a.fetch_try, a.fetch_error = "실패", 7, "재시도 6회를 다 썼습니다: 503"
        b = s.get(SyAttachFile, (g_bad, 1))
        b.fetch_status, b.fetch_error = "실패", "내용 불일치: 받은 파일의 크기·해시가"
        with pytest.raises(Conflict, match="ERP에서 다시 상신"):
            core.attach_refetch(g_bad, 1)
        core.attach_refetch(g_net, 1)
        assert (a.fetch_status, a.fetch_try, a.fetch_error) == ("대기", 0, None)
        with pytest.raises(Conflict, match="실패한 파일만"):
            core.attach_refetch(g_net, 1)
    peer_erp(app, serving({"1-1": DATA}))
    run_task_now("SY.ATTACH.FETCH")
    assert row(db, g_net).fetch_status == "완료"
