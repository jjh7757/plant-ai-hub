"""허브 감시 `OP.WATCH`(AI 22): 수집기 침묵·허브 예약 작업 미실행·백업 실패를 허브가 스스로 판정해 경보로 만든다.
상태가 바뀔 때만 만들고, 상 경보라 IT-OPS에게 바로 가며, 조사 건은 열지 않는다."""

import json
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code, code_name
from plant_common.jobs import run_job
from plant_common.mail import mailer

from hub.modules.op import services as op
from hub.modules.op import watch
from hub.modules.op.models import OpAlert, OpBackupRun, OpCheckReport, OpRecord
from hub.modules.op.monitor import SILENT_MIN, is_silent
from hub.modules.sy.models import SyJob, SyJobRun

from .test_alert_notify import add
from .test_investigate import agent, go, itops  # noqa: F401  (픽스처)

MIN = timedelta(minutes=1)
TARGETS = ("erp", "pms", "mes", "gw", "hub")


@pytest.fixture(autouse=True)
def _no_override(request):
    """설정 덮어쓰기를 비우고, DB를 쓰는 시험은 시계를 시드 바로 뒤로 고정한다.

    시험 DB는 세션 처음에 한 번 시드한 판을 시험마다 되살린다. 그래서 작업 행·백업 기록의 시각은 세션 시작에 묶여 있다.
    실제 시계를 쓰면 전체 시험이 길어질 때(8분 넘게: 1분 주기 × 3 + 5분) 작업 지연·백업 초과 경보가 섞여 경보 수를 세는 시험이 깨진다.
    시드 시각(작업 행의 가장 늦은 작성 시각) + 1분으로 고정하면 전체 시험이 얼마나 걸리든 같은 조건이다.
    """
    watch.set_override(None)
    if "db" in request.fixturenames:
        with request.getfixturevalue("db")() as s:
            seeded = s.scalar(select(func.max(SyJob.created_at)))
        if seeded is not None:
            clock.set_frozen(seeded + MIN)
    yield
    watch.set_override(None)


def report(db, account="ops-to-hub", ago=timedelta(0)):
    with db() as s:
        row = s.get(OpCheckReport, account)
        at = clock.now() - ago
        if row is None:
            s.add(OpCheckReport(account_id=account, received_at=at, checks=3))
        else:
            row.received_at = at


def backup(db, kind, target, result="성공", ago=timedelta(hours=1)):
    with db() as s:
        n, at = s.query(OpBackupRun).count(), clock.now() - ago
        s.add(OpBackupRun(run_id=f"w{n}", kind=code("1042", kind, session=s), target=target, started_at=at, ended_at=at,
                          result=code("1028", result, session=s), received_at=at))


def all_backups(db):
    for t in TARGETS:
        backup(db, "전체", t)
    backup(db, "복구시험", "erp")


def run(db, only=None):
    """한 번 본다. 만든 경보를 (점검 ID, 단계, 심각도) 목록으로 돌려준다(only: 점검 ID 앞부분)."""
    clock.set_frozen(clock.now() + timedelta(seconds=1))  # 실제로는 5분 간격이라 출처 사건 ID(시각 초)가 겹치지 않는다. 시험에서는 한 걸음씩 옮긴다
    with db() as s:
        before = {a.alert_seq for a in s.scalars(select(OpAlert))}
        watch.run(s)
    with db() as s:
        rows = [a for a in s.scalars(select(OpAlert).order_by(OpAlert.alert_seq)) if a.alert_seq not in before]
        return [(a.source_event_id.rsplit("|", 2)[0], a.source_event_id.rsplit("|", 2)[1], code_name(a.severity))
                for a in rows if not only or a.source_event_id.startswith(only)]


def mine(db, prefix):
    with db() as s:
        return list(s.scalars(select(OpAlert).where(OpAlert.source_event_id.startswith(prefix)).order_by(OpAlert.alert_seq)))


# ---------------------------------------------------------------- 수집기 침묵
def test_수집기_침묵_판정은_화면과_같은_함수다():
    t = clock.now()
    assert not is_silent(t - (SILENT_MIN * 60 - 1) * timedelta(seconds=1), t) and is_silent(t - SILENT_MIN * MIN, t)


def test_수집기가_끊기면_상_한_건_돌아오면_정보_한_건(db, itops):  # noqa: F811
    report(db, ago=5 * MIN)
    assert run(db, "hub:collector") == []  # 5분: 정상
    report(db, ago=20 * MIN)
    assert run(db, "hub:collector") == [("hub:collector:ops-to-hub", "상", "상")]
    assert run(db, "hub:collector") == [] and run(db, "hub:collector") == []  # 5분마다 다시 만들지 않는다
    report(db, ago=timedelta(0))
    assert run(db, "hub:collector") == [("hub:collector:ops-to-hub", "정상", "정보")]
    assert run(db, "hub:collector") == []
    report(db, ago=30 * MIN)  # 다시 끊기면 새 경보
    assert run(db, "hub:collector") == [("hub:collector:ops-to-hub", "상", "상")]
    a = mine(db, "hub:collector")
    assert [x.sample for x in a] == [False] * 3 and a[0].category == "허브 감시" and "20분째" in a[0].title
    assert json.loads(a[1].metrics)["level"] == "정상" and "(복구)" in a[1].title
    assert len(a[0].source_event_id) <= 100 and a[0].source_event_id.count("|") == 2


def test_보고가_한_번도_없으면_아무것도_만들지_않는다(db, itops):  # noqa: F811
    assert run(db, "hub:collector") == []


def test_상_경보라서_IT_OPS에게_바로_가고_조사_건은_열지_않는다(app, db, agent, itops):  # noqa: F811
    report(db, ago=40 * MIN)
    assert run(db, "hub:collector")
    with db() as s:
        r = op.notify_high(s)
    assert r["new"] == 1 and r["mailed"] == 1 and "수집기" in mailer().sent[-1].subject  # R1과 같은 길
    with db() as s:
        for a in s.scalars(select(OpAlert)):
            a.received_at = clock.now() - 2 * MIN  # 수집기가 이어 보내는 동안 기다리는 시간을 지난 것으로
    add(db, ago=2 * MIN)  # 사람이 조사해야 하는 보통의 상 경보
    r = go(app)
    assert r["opened"] == 1 and len(agent.calls) == 1 and agent.calls[0][1]["alert_seqs"] == [2]  # 허브 감시 경보(1번)는 빠진다
    assert go(app)["opened"] == 0


def test_허브_감시_경보만_있으면_조사_건을_열지_않는다(app, db, agent, itops):  # noqa: F811
    report(db, ago=40 * MIN)
    run(db, "hub:collector")
    with db() as s:
        s.scalars(select(OpAlert)).first().received_at = clock.now() - 5 * MIN
    assert go(app)["opened"] == 0 and not agent.calls


# ---------------------------------------------------------------- 허브 예약 작업
def test_작업이_제때_돌지_않으면_한_번_알리고_돌면_복구한다(db, itops):  # noqa: F811
    soon = clock.now() + timedelta(hours=2)
    with clock.freeze(soon):
        got = run(db, "hub:job:")
    names = {c.split("hub:job:")[1] for c, _, _ in got}
    assert {"OP.ALERT.NOTIFY", "OP.ALERT.INVESTIGATE"} <= names and "OP.WATCH" not in names  # 1분 간격 작업은 두 시간이면 늦다. 감시 작업 자신은 보지 않는다
    assert "OP.CHECK.PURGE" not in names  # 매일 작업은 두 시간으로는 늦지 않다
    assert all(level == "상" and sev == "상" for _, level, sev in got)
    with clock.freeze(soon + 5 * MIN):
        assert run(db, "hub:job:") == []  # 같은 이상은 다시 알리지 않는다
    with db() as s:  # 정상 실행
        j = s.scalars(select(SyJob).where(SyJob.task_name == "OP.ALERT.NOTIFY")).one()
        s.add(SyJobRun(job_seq=j.job_seq, started_at=soon, ended_at=soon, hub_result="성공"))
    with clock.freeze(soon + 6 * MIN):
        got = run(db, "hub:job:")
    assert got == [("hub:job:OP.ALERT.NOTIFY", "정상", "정보")]


def test_실패만_한_작업도_늦은_것이고_꺼_둔_작업은_보지_않는다(db, itops):  # noqa: F811
    soon = clock.now() + timedelta(hours=2)
    with db() as s:
        a = s.scalars(select(SyJob).where(SyJob.task_name == "OP.ALERT.INVESTIGATE")).one()
        b = s.scalars(select(SyJob).where(SyJob.task_name == "OP.ALERT.NOTIFY")).one()
        s.add(SyJobRun(job_seq=a.job_seq, started_at=soon, ended_at=soon, hub_result="실패"))  # 돌았지만 정상 실행이 아니다
        b.use_yn = False
    with clock.freeze(soon + MIN):
        names = {c for c, _, _ in run(db, "hub:job:")}
    assert "hub:job:OP.ALERT.INVESTIGATE" in names and "hub:job:OP.ALERT.NOTIFY" not in names


def test_경고로_끝난_실행과_도는_중인_작업은_늦은_것이_아니다(db, itops):  # noqa: F811
    soon = clock.now() + timedelta(hours=2)
    with db() as s:
        a = s.scalars(select(SyJob).where(SyJob.task_name == "OP.ALERT.INVESTIGATE")).one()
        b = s.scalars(select(SyJob).where(SyJob.task_name == "OP.ALERT.NOTIFY")).one()
        s.add(SyJobRun(job_seq=a.job_seq, started_at=soon, ended_at=soon, hub_result="경고"))
        b.locked_until = soon + timedelta(minutes=20)
    with clock.freeze(soon + MIN):
        names = {c for c, _, _ in run(db, "hub:job:")}
    assert not names & {"hub:job:OP.ALERT.INVESTIGATE", "hub:job:OP.ALERT.NOTIFY"}


def test_꺼_둔_작업이_이상으로_남아_있으면_이상이_풀린_것으로_본다(db, itops):  # noqa: F811
    soon = clock.now() + timedelta(hours=2)
    with clock.freeze(soon):
        assert ("hub:job:OP.ALERT.NOTIFY", "상", "상") in run(db, "hub:job:")
    with db() as s:
        s.scalars(select(SyJob).where(SyJob.task_name == "OP.ALERT.NOTIFY")).one().use_yn = False
    with clock.freeze(soon + 5 * MIN):
        assert ("hub:job:OP.ALERT.NOTIFY", "정상", "정보") in run(db, "hub:job:")


# ---------------------------------------------------------------- 백업
def test_백업이_없거나_실패하면_알리고_다음에_성공하면_복구한다(db, itops):  # noqa: F811
    assert run(db, "hub:backup") == []  # 백업 보고가 한 번도 없으면 기준이 없다(화면은 점검 없음)
    all_backups(db)
    assert run(db, "hub:backup") == []  # 모두 정상
    backup(db, "로그", "pms", "실패", 30 * MIN)
    assert run(db, "hub:backup") == [("hub:backup:pms:로그", "상", "상")]
    assert run(db, "hub:backup") == []
    backup(db, "로그", "pms", "성공", 10 * MIN)
    assert run(db, "hub:backup") == [("hub:backup:pms:로그", "정상", "정보")]
    assert run(db, "hub:backup") == []


def test_전체_백업_24시간_초과는_대상마다_알린다(db, itops):  # noqa: F811
    all_backups(db)
    with clock.freeze(clock.now() + timedelta(hours=25)):
        got = run(db, "hub:backup")
    assert sorted(c for c, _, _ in got) == sorted(f"hub:backup:{t}:full" for t in TARGETS) and {s for _, _, s in got} == {"상"}
    a = mine(db, "hub:backup:erp:full")[0]
    assert "24시간 초과" in a.title and a.asset == "erp"
    with clock.freeze(clock.now() + timedelta(hours=26)):
        assert run(db, "hub:backup") == []


def test_복구_시험_실패는_알리지만_오래된_것은_알리지_않는다(db, itops):  # noqa: F811
    for t in TARGETS:
        backup(db, "전체", t)
    assert run(db, "hub:backup") == []  # 복구 시험 미실시(중)는 경보가 아니다
    backup(db, "복구시험", "erp", "실패", 5 * MIN)
    assert run(db, "hub:backup") == [("hub:backup:restore", "상", "상")]


# ---------------------------------------------------------------- 설정과 작업 등록
def test_꺼_두면_아무것도_만들지_않는다(db, itops):  # noqa: F811
    report(db, ago=40 * MIN)
    watch.set_override(watch.parse({"enabled": False}))
    assert run(db) == []
    watch.set_override(watch.parse({"collector": False, "jobs": False}))
    all_backups(db)
    backup(db, "로그", "pms", "실패", 5 * MIN)
    assert run(db) == [("hub:backup:pms:로그", "상", "상")]  # 켜 둔 백업만 본다


def test_설정을_검사한다():
    assert watch.parse(None) == watch.WatchConfig()
    assert watch.parse({"job_late_factor": 4, "job_grace_min": 0}).job_late_factor == 4
    for bad in ({"모르는키": 1}, {"enabled": "yes"}, {"job_late_factor": 1}, {"job_late_factor": True}, {"job_grace_min": -1}, {"job_grace_min": 1.5}, [1]):
        with pytest.raises(SystemExit):
            watch.parse(bad)
    from hub.config import load_toml

    assert watch.from_settings(type("S", (), {"toml": load_toml()[0]})()).enabled is True  # 저장소의 hub.toml이 검사를 통과한다


def test_예약_작업으로_등록되어_돈다(db, itops):  # noqa: F811
    report(db, ago=40 * MIN)
    with db() as s:
        j = s.scalars(select(SyJob).where(SyJob.task_name == "OP.WATCH")).one()
        seq, every, use = j.job_seq, j.interval_min, j.use_yn
    assert every == 5 and use
    run_job(seq, manual_by=0)
    with db() as s:
        r = s.scalars(select(SyJobRun).where(SyJobRun.job_seq == seq)).one()
        assert r.hub_result == "성공" and "새 경보" in r.hub_detail
    assert len(mine(db, "hub:collector")) == 1


# ---------------------------------------------------------------- 조사 도구 ops.backups (G-4)
def test_백업_결과를_단계별_조사_도구로_쓴다():
    from pathlib import Path

    from hub.modules.tl.registry import INVESTIGATE_TOOLS, TOOLS

    assert "ops.backups" in INVESTIGATE_TOOLS and "ops.backups" in TOOLS and INVESTIGATE_TOOLS[-2:] == ("kb.search", "kb.related")
    assert "성공했다는 뜻이 아니다" in TOOLS["ops.backups"].description  # 줄이 없는 것을 성공으로 읽지 않게 한다
    manifest = json.loads((Path(__file__).resolve().parents[3] / "agents" / "incident" / "manifest.json").read_text(encoding="utf-8"))
    assert "ops.backups" in manifest["tools"]  # 설치 때 허용하는 도구


# ---------------------------------------------------------------- 외부 업체 계정의 원격 접속 대 승인된 작업 (AI 23 3절)
def login(db, user="ext01", ago=5 * MIN, *, host="remote", action="성공", kind="로그인", src="10.90.99.7"):
    with db() as s:
        n, at = s.query(OpRecord).count(), clock.now() - ago
        s.add(OpRecord(account_id="ops-to-hub", source_id=f"l{n}", kind=kind, at=at, host=host, src=src, action=action, user_ref=user, service="guacamole", received_at=at))
        return at


def approved(db, hosts=("remote",), *, starts=-120, ends=120, approved_ago=60, canceled_ago=None):
    """승인된 작업. starts·ends는 지금 기준 분(음수는 과거)."""
    from hub.modules.op.models import OpWork

    now = clock.now()
    with db() as s:
        s.add(OpWork(kind="점검", title="원격 점검", starts_at=now + starts * MIN, ends_at=now + ends * MIN, hosts=json.dumps(list(hosts)),
                     registered_by="120015", registered_at=now - (approved_ago + 10) * MIN, approved_by="120016", approved_at=now - approved_ago * MIN,
                     canceled_by="120016" if canceled_ago is not None else None, canceled_at=now - canceled_ago * MIN if canceled_ago is not None else None))


def remote_on(**kw):
    watch.set_override(watch.parse({"remote_accounts": ["ext01"], **kw}))


def test_원격_접속_계정_목록이_비면_판정이_돌지_않는다(db, itops):  # noqa: F811
    login(db)
    assert watch.parse(None).remote_accounts == () and run(db, "hub:remote") == []


def test_승인된_작업이_없으면_상_경보_한_건이고_같은_로그인은_다시_만들지_않는다(db, itops):  # noqa: F811
    remote_on()
    at = login(db)
    got = run(db, "hub:remote")
    assert got == [("hub:remote:ext01", "상", "상")]
    assert run(db, "hub:remote") == [] and run(db, "hub:remote") == []  # 두 번 돌려도 한 건
    a = mine(db, "hub:remote")[0]
    assert a.source_event_id == f"hub:remote:ext01|상|{int(at.timestamp())}" and a.title == "승인된 작업 없이 외부 업체 계정이 원격 접속했습니다"
    assert a.asset == "remote" and a.category == "허브 감시" and a.grade == 2 and a.sample is False and a.user_ref == "ext01"
    assert json.loads(a.metrics)["src"] == "10.90.99.7"
    with db() as s:  # 조사 건은 열지 않는다(`hub:` 출처)
        assert op.notify_high(s)["new"] == 1
    login(db, ago=2 * MIN)  # 새 로그인은 새 경보
    assert len(run(db, "hub:remote")) == 1


def test_승인된_작업이_덮으면_경보가_없다(db, itops):  # noqa: F811
    remote_on()
    approved(db)
    login(db)
    assert run(db, "hub:remote") == []


@pytest.mark.parametrize("kw, why", [
    ({"approved_ago": -10}, "승인이 로그인보다 늦음"),
    ({"canceled_ago": 10}, "취소 뒤 로그인"),
    ({"starts": 10, "ends": 60}, "시간대 앞"),
    ({"starts": -120, "ends": -30}, "시간대 뒤"),
    ({"hosts": ("app",)}, "hosts에 게이트웨이 없음"),
])
def test_승인된_작업이_맞지_않으면_경보가_난다(db, itops, kw, why):  # noqa: F811
    remote_on()
    approved(db, **kw)
    login(db)
    assert run(db, "hub:remote") == [("hub:remote:ext01", "상", "상")], why


def test_목록에_없는_계정_실패_다른_게이트웨이_다른_종류는_무시한다(db, itops):  # noqa: F811
    remote_on()
    login(db, "kim")
    login(db, action="실패")
    login(db, host="app")
    login(db, kind="통신")
    assert run(db, "hub:remote") == []
    login(db, "EXT01")  # 계정은 대소문자를 가리지 않는다
    assert len(run(db, "hub:remote")) == 1


def test_찾는_폭과_한_번에_만드는_수(db, itops):  # noqa: F811
    remote_on(remote_lookback_min=30)
    login(db, ago=45 * MIN)  # 폭 밖
    assert run(db, "hub:remote") == []
    for i in range(25):
        login(db, ago=(25 - i) * timedelta(seconds=40) + 2 * MIN)
    assert len(run(db, "hub:remote")) == 20  # 한 번에 20건
    assert len(run(db, "hub:remote")) == 5  # 나머지는 다음 차례에


def test_원격_접속_설정을_검사한다():
    c = watch.parse({"remote_accounts": ["ext01", "ext02"], "remote_gateway": "gw1", "remote_lookback_min": 5})
    assert c.remote_accounts == ("ext01", "ext02") and c.remote_gateway == "gw1"
    for bad in ({"remote_accounts": "ext01"}, {"remote_accounts": [1]}, {"remote_accounts": [""]}, {"remote_accounts": ["a|b"]},
                {"remote_accounts": ["a", "A"]}, {"remote_accounts": ["x" * 61]}, {"remote_gateway": ""}, {"remote_gateway": 3},
                {"remote_lookback_min": 4}, {"remote_lookback_min": 1441}, {"remote_lookback_min": True}):
        with pytest.raises(SystemExit):
            watch.parse(bad)


def test_기록의_계정은_가명이_아니라_원래_계정으로_저장된다():
    """허브는 기록을 받을 때 `user`를 그대로 저장한다(가명은 모델에 줄 때만 입힌다). 그래서 설정의 계정과 바로 견준다."""
    import inspect

    from hub.modules.op.interfaces import ops

    src = inspect.getsource(ops._record_row)
    assert 'user_ref=w["user"]' in src and "pseud" not in src.lower()


def test_원격_접속_경보가_만들어도_수집기_복구_판정을_건드리지_않는다(db, itops):  # noqa: F811
    remote_on()
    report(db, ago=40 * MIN)
    login(db)
    got = run(db)
    assert ("hub:collector:ops-to-hub", "상", "상") in got and ("hub:remote:ext01", "상", "상") in got
    assert run(db) == []  # 둘 다 다시 만들지 않고, 원격 접속 경보를 "복구"로 보지도 않는다


# ---------------------------------------------------------------- 승인 없는 설정 변경 (AI 24 1절)
def change(db, host="erp", file="erp.env", ago=5 * MIN, *, action="추가", n=1, kind="변경"):
    """설정 파일 변경 기록 n줄(같은 시각). 시각을 돌려준다."""
    with db() as s:
        at = clock.now() - ago
        base = s.query(OpRecord).count()
        for i in range(n):
            s.add(OpRecord(account_id="ops-to-hub", source_id=f"c{base + i}", kind=kind, at=at, host=host, action=action, service=file,
                           body=f"SECRET_KEY=hunter{i}", received_at=at))
        return at


def acted(db, target="erp", *, done_ago=3 * MIN, kind="설정복구", run=1 * MIN, state="성공"):
    from hub.modules.op.models import OpAction, OpInvestigation

    now = clock.now()
    with db() as s:
        v = OpInvestigation(run_id=f"a{s.query(OpInvestigation).count()}", agent_cd="incident", status="완료", opened_at=now, expires_at=now + 60 * MIN)
        s.add(v)
        s.flush()
        s.add(OpAction(inv_seq=v.inv_seq, kind=kind, op="적용", target=target, state=state, requested_by="120015", requested_at=now - done_ago - run - MIN,
                       started_at=now - done_ago - run, done_at=now - done_ago))


def change_on(**kw):
    watch.set_override(watch.parse({"change_hosts": ["erp"], **kw}))


def test_변경_서버_목록이_비면_판정이_돌지_않는다(db, itops):  # noqa: F811
    change(db)
    assert watch.parse(None).change_hosts == () and run(db, "hub:change") == []


def test_승인된_작업이_없으면_상_경보_한_건이고_같은_변경은_다시_만들지_않는다(db, itops):  # noqa: F811
    change_on()
    at = change(db)
    assert run(db, "hub:change") == [("hub:change:erp/erp.env", "상", "상")]
    assert run(db, "hub:change") == [] and run(db, "hub:change") == []  # 두 번 돌려도 한 건
    a = mine(db, "hub:change")[0]
    assert a.source_event_id == f"hub:change:erp/erp.env|상|{int(at.timestamp())}" and len(a.source_event_id) <= 100
    assert a.title == "승인된 작업 없이 설정 파일이 바뀌었습니다" and a.asset == "erp" and a.category == "허브 감시" and a.grade == 2 and a.sample is False
    with db() as s:
        assert op.notify_high(s)["new"] == 1
    change(db, ago=2 * MIN)  # 다른 시각의 변경은 새 경보
    assert len(run(db, "hub:change")) == 1


def test_여러_줄_변경은_한_건으로_묶이고_경보에_바뀐_줄_내용이_없다(db, itops):  # noqa: F811
    change_on()
    change(db, n=3)
    change(db, action="삭제", n=2)
    change(db, action="수정", n=1)
    got = run(db, "hub:change")
    assert got == [("hub:change:erp/erp.env", "상", "상")]
    a = mine(db, "hub:change")[0]
    m = json.loads(a.metrics)
    assert (m["added"], m["deleted"], m["summary"]) == (3, 2, True)
    assert "추가 3줄" in a.detail and "삭제 2줄" in a.detail
    assert "hunter" not in a.detail and "hunter" not in a.metrics and "SECRET" not in a.detail  # 줄 내용은 싣지 않는다


def test_시작_중지와_다른_종류_다른_서버는_무시한다(db, itops):  # noqa: F811
    change_on()
    change(db, action="시작")
    change(db, action="중지")
    change(db, kind="로그인", action="성공")
    change(db, host="pms")
    change(db, ago=90 * MIN)  # 찾는 폭(60분) 밖
    assert run(db, "hub:change") == []
    change(db, host="ERP", file="b.env")  # 서버 이름은 대소문자를 가리지 않는다
    assert len(run(db, "hub:change")) == 1


@pytest.mark.parametrize("kw,why", [
    ({"starts": 30}, "아직 시작 전"), ({"ends": -10}, "이미 끝남"), ({"approved_ago": -5}, "변경 뒤에 승인됨"),
    ({"canceled_ago": 5}, "취소됨"), ({"hosts": ("pms",)}, "다른 서버 작업")])
def test_승인된_작업이_맞지_않으면_경보가_난다(db, itops, kw, why):  # noqa: F811
    change_on()
    change(db)
    approved(db, **{"hosts": ("erp",), **kw})
    assert run(db, "hub:change") == [("hub:change:erp/erp.env", "상", "상")], why


def test_승인된_작업이_덮으면_경보가_없다(db, itops):  # noqa: F811
    change_on()
    change(db)
    approved(db, hosts=("erp",))
    assert run(db, "hub:change") == []


def test_허브가_승인해_실행한_조치_뒤_10분_안이면_경보가_없고_11분이면_경보다(db, itops):  # noqa: F811
    change_on()
    acted(db, done_ago=15 * MIN, run=0 * MIN)
    change(db, file="a.env", ago=5 * MIN)  # 조치가 끝난 지 10분
    change(db, file="b.env", ago=4 * MIN)  # 11분
    assert run(db, "hub:change") == [("hub:change:erp/b.env", "상", "상")]


def test_조치가_도는_동안의_변경은_경보가_없다(db, itops):  # noqa: F811
    change_on()
    acted(db, done_ago=1 * MIN, run=4 * MIN)  # 5분 전에 시작해 1분 전에 끝남
    change(db, file="run.env", ago=3 * MIN)
    assert run(db, "hub:change") == []


@pytest.mark.parametrize("kw", [{"kind": "주소차단"}, {"state": "실패"}, {"target": "dns"}, {"kind": "로그백업"}])
def test_종류_상태_서버가_맞지_않는_조치는_변경을_덮지_않는다(db, itops, kw):  # noqa: F811
    change_on()
    acted(db, done_ago=2 * MIN, **kw)
    change(db, ago=1 * MIN)
    assert run(db, "hub:change") == [("hub:change:erp/erp.env", "상", "상")]


def test_서비스_다시_시작_조치도_덮는다(db, itops):  # noqa: F811
    change_on()
    acted(db, kind="서비스재시작", done_ago=2 * MIN)
    change(db, ago=1 * MIN)
    assert run(db, "hub:change") == []


def test_조치보다_앞선_변경은_덮지_않는다(db, itops):  # noqa: F811
    change_on()
    acted(db, done_ago=2 * MIN, run=1 * MIN)  # 3분 전에 시작
    change(db, ago=8 * MIN)
    assert len(run(db, "hub:change")) == 1


def test_한_번에_20건까지(db, itops):  # noqa: F811
    change_on()
    for i in range(25):
        change(db, file=f"f{i}.env", ago=timedelta(seconds=10 + i))
    assert len(run(db, "hub:change")) == 20
    assert len(run(db, "hub:change")) == 5


def test_변경_설정을_검사한다():
    c = watch.parse({"change_hosts": ["erp", "fw"], "change_lookback_min": 5, "change_action_grace_min": 0})
    assert c.change_hosts == ("erp", "fw") and c.change_lookback_min == 5 and c.change_action_grace_min == 0
    d = watch.parse(None)
    assert (d.change_lookback_min, d.change_action_grace_min, d.backup_scope, d.backup_ignore_dbs) == (60, 10, True, ())
    for bad in ({"change_hosts": "erp"}, {"change_hosts": [1]}, {"change_hosts": [""]}, {"change_hosts": ["a|b"]}, {"change_hosts": ["a/b"]},
                {"change_hosts": ["a", "A"]}, {"change_hosts": ["x" * 61]}, {"change_lookback_min": 4}, {"change_lookback_min": 1441},
                {"change_lookback_min": True}, {"change_action_grace_min": -1}, {"change_action_grace_min": 121}, {"change_action_grace_min": 1.5}):
        with pytest.raises(SystemExit):
            watch.parse(bad)


# ---------------------------------------------------------------- 백업 대상 누락 (AI 24 2절)
def sqlcheck(db, check_id, ago=1 * MIN):
    from hub.modules.op.models import OpCheck

    with db() as s:
        at = clock.now() - ago
        s.add(OpCheck(account_id="ops-to-hub", check_id=check_id, source=code("1041", "기타", session=s), category="데이터베이스", asset=check_id.split(":")[1],
                      level="정상", title=check_id, checked_at=at, every_sec=300))


def scope(db):
    return run(db, "hub:backup-scope")


def test_백업_대상_밖_DB가_보이면_중_한_건이고_다음_차례엔_없다(db, itops):  # noqa: F811
    all_backups(db)
    sqlcheck(db, "sql:conn")
    sqlcheck(db, "sql:erp:logused")
    sqlcheck(db, "sql:erp_hist:logused")
    sqlcheck(db, "sql:erp_hist:logbackup")
    assert scope(db) == [("hub:backup-scope:erp_hist", "중", "중")]  # sql:conn은 DB가 아니고 erp는 대상이다
    assert scope(db) == [] and scope(db) == []
    a = mine(db, "hub:backup-scope")[0]
    assert a.asset == "erp_hist" and a.category == "허브 감시" and json.loads(a.metrics)["level"] == "중"
    with db() as s:
        assert op.notify_high(s)["new"] == 0  # 중은 즉시 알림이 아니다


def test_무시_목록에_넣으면_복구_한_건(db, itops):  # noqa: F811
    all_backups(db)
    sqlcheck(db, "sql:erp_hist:logused")
    assert len(scope(db)) == 1
    watch.set_override(watch.parse({"backup_ignore_dbs": ["ERP_HIST"]}))  # 이름은 대소문자를 가리지 않는다
    assert scope(db) == [("hub:backup-scope:erp_hist", "정상", "정보")]
    assert scope(db) == []
    watch.set_override(None)
    assert scope(db) == [("hub:backup-scope:erp_hist", "중", "중")]  # 다시 빠지면 다시 한 건


def test_24시간_넘게_안_보이면_복구하고_처음부터_24시간_넘은_DB는_세지_않는다(db, itops):  # noqa: F811
    all_backups(db)
    sqlcheck(db, "sql:old_db:logused", ago=25 * 60 * MIN)
    assert scope(db) == []
    sqlcheck(db, "sql:new_db:logused", ago=23 * 60 * MIN)
    assert scope(db) == [("hub:backup-scope:new_db", "중", "중")]
    clock.set_frozen(clock.now() + 2 * 60 * MIN)  # 25시간째
    assert scope(db) == [("hub:backup-scope:new_db", "정상", "정보")]


def test_백업_대상_누락_판정을_끄면_아무것도_만들지_않는다(db, itops):  # noqa: F811
    all_backups(db)
    sqlcheck(db, "sql:erp_hist:logused")
    assert len(scope(db)) == 1
    watch.set_override(watch.parse({"backup_scope": False}))
    assert scope(db) == []


def test_백업_대상_이름이_DB_이름과_같다():
    from hub.modules.op.monitor import BACKUP_TARGETS

    assert BACKUP_TARGETS == TARGETS


def test_백업_대상_누락_설정을_검사한다():
    c = watch.parse({"backup_scope": False, "backup_ignore_dbs": ["erp_hist", "tmp"]})
    assert c.backup_scope is False and c.backup_ignore_dbs == ("erp_hist", "tmp")
    for bad in ({"backup_scope": "yes"}, {"backup_ignore_dbs": "a"}, {"backup_ignore_dbs": [1]}, {"backup_ignore_dbs": [""]},
                {"backup_ignore_dbs": ["a:b"]}, {"backup_ignore_dbs": ["a", "A"]}, {"backup_ignore_dbs": ["x" * 61]}):
        with pytest.raises(SystemExit):
            watch.parse(bad)
