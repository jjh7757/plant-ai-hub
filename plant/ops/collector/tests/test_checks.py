from datetime import datetime, timedelta

import httpx

from plantcollect.checks import disk, mail, services, sqlserver
from plantcollect.config import Config


def test_서비스_응답과_메일_중계_SMTP(cfg):
    cfg.services = [("erp", "http://erp.test/api/v1/health"), ("pms", "http://pms.test/api/v1/pms/health")]
    cfg.mail_smtp = "127.0.0.1:2525"

    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200 if "erp" in req.url.host else 503)

    res = services.check_services(cfg, transport=httpx.MockTransport(handler), probe=lambda h, p: (False, "거부"))
    by = {r.check_id: r for r in res}
    assert by["svc:erp"].level == "정상" and not by["svc:erp"].failed
    assert by["svc:pms"].level == "상" and by["svc:pms"].failed and by["svc:pms"].fail_threshold == 2
    assert by["svc:mail-relay"].failed and "2525" in by["svc:mail-relay"].detail


def test_서버점검_경보에는_링크를_적지_않는다(cfg):
    """허브는 글에 링크가 있는 경보를 주입 의심으로 보고 제목까지 가린다. 우리 점검의 경보가 그렇게 가려지면 안 된다."""
    from plantcollect.checks import host

    def boom(req):
        raise httpx.ConnectError("x")

    cfg.hosts = [("docker01", "http://127.0.0.1:9110/metrics")]
    res = services.check_services(cfg, transport=httpx.MockTransport(boom), probe=lambda h, p: (False, "거부"))
    res += host.check_hosts(cfg, {}, transport=httpx.MockTransport(boom))
    assert len(res) >= 2 and not [r.detail for r in res if "://" in r.detail + r.title]
    assert res[-1].detail == "127.0.0.1:9110/metrics → ConnectError"


def test_서비스_연결_오류도_실패(cfg):
    def boom(req):
        raise httpx.ConnectError("x")

    r = services.check_services(cfg, transport=httpx.MockTransport(boom))[0]
    assert r.failed and r.level == "상"


class U:
    def __init__(self, free_pct):
        self.total, self.free = 100 * 1024 ** 3, free_pct * 1024 ** 3


def test_디스크_여유율_경계(cfg):
    cases = {50: "정상", 20: "정상", 19.9: "중", 10: "중", 9.9: "상", 0: "상"}
    for pct, want in cases.items():
        r = disk.check_disks(cfg, usage=lambda p, pct=pct: U(pct))[0]
        assert r.level == want, pct
    r = disk.check_disks(cfg, usage=lambda p: U(8))[0]
    assert r.metrics["free_pct"] == 8.0


def test_SQL_판정():
    now = datetime(2027, 1, 18, 12, 0)
    snap = sqlserver.SqlSnapshot(now, [
        sqlserver.DbInfo("erp", "FULL", last_full=now - timedelta(hours=3), last_log=now - timedelta(minutes=90), log_used_pct=85.0),
        sqlserver.DbInfo("pms", "FULL", last_full=now - timedelta(hours=3), last_log=now - timedelta(minutes=10), log_used_pct=5.0),
        sqlserver.DbInfo("mes", "SIMPLE", log_used_pct=1.0),  # 백업 없음, SIMPLE: 판정 안 함
        sqlserver.DbInfo("gw", "FULL", log_used_pct=1.0),  # 전체 백업 전: 로그 백업을 할 수 없다
    ])
    by = {r.check_id: r.level for r in sqlserver.evaluate(snap)}
    assert by["sql:conn"] == "정상"
    assert by["sql:erp:logused"] == "중" and by["sql:erp:logbackup"] == "중"
    assert by["sql:pms:logused"] == "정상" and by["sql:pms:logbackup"] == "정상"
    assert by["sql:mes:logbackup"] == "정상" and by["sql:gw:logbackup"] == "정상"


def test_SQL_연결_실패는_바로_상(cfg):
    cfg.mssql_host = "x"

    def boom(c):
        raise sqlserver.SqlError("연결 실패: OperationalError")

    r = sqlserver.check_sql(cfg, fetcher=boom)
    assert len(r) == 1 and r[0].check_id == "sql:conn" and r[0].level == "상" and r[0].failed and r[0].fail_threshold == 1


LOG = """\
2027-01-18T10:00:01.1+09:00 INFO    postfix/smtpd[10]: A1: client=unknown[172.28.10.1]
2027-01-18T10:00:01.2+09:00 INFO    postfix/qmgr[5]: A1: from=<alert@garampower.example>, size=424, nrcpt=1 (queue active)
2027-01-18T10:00:01.3+09:00 INFO    postfix/smtp[11]: A1: to=<ok1@garampower.example>, relay=mail-system[172.28.10.2]:1025, delay=0.08, dsn=2.0.0, status=sent (250 2.0.0 Ok)
2027-01-18T10:00:02.3+09:00 INFO    postfix/smtp[11]: B2: to=<ok2@garampower.example>, relay=mail-system[172.28.10.2]:1025, delay=0.08, dsn=2.0.0, status=sent (250 2.0.0 Ok)
2027-01-18T10:00:03.3+09:00 INFO    postfix/smtp[11]: C3: to=<bad@garampower.example>, relay=mail-system[172.28.10.2]:1025, delay=0.08, dsn=5.1.1, status=bounced (550 no such user)
2027-01-18T10:00:04.3+09:00 INFO    postfix/smtp[11]: D4: to=<bad@garampower.example>, relay=mail-system[172.28.10.2]:1025, delay=0.08, dsn=5.1.1, status=bounced (550 no such user)
2027-01-18T10:00:05.3+09:00 INFO    postfix/smtp[11]: E5: to=<slow@garampower.example>, relay=none, delay=30, dsn=4.4.1, status=deferred (connect refused)
2027-01-18T10:05:05.3+09:00 INFO    postfix/smtp[11]: E5: to=<slow@garampower.example>, relay=none, delay=330, dsn=4.4.1, status=deferred (connect refused)
2027-01-18T10:00:06.3+09:00 INFO    postfix/local[12]: F6: to=<>, relay=local, delay=0, status=sent (delivered)
2027-01-18T10:00:07.3+09:00 INFO    postfix/smtp[11]: A1: to=<ok1@garampower.example>, relay=mail-system, status=sent (dup)
2027-01-18T10:00:08.3+09:00 INFO    postfix/cleanup[9]: G7: message-id=<x@y>
"""


def test_메일_기록_파싱():
    st = mail.parse_log(LOG)
    # 같은 (큐 ID, 받는 주소, 결과)는 한 번(A1 두 줄, E5 지연 두 줄), 받는 주소가 빈 반송 통지는 제외
    assert (st.sent, st.bounced, st.deferred) == (2, 2, 1)
    assert st.top_bounced == [("bad@garampower.example", 2)]


def test_큐_길이_파싱():
    assert mail.parse_queue("Mail queue is empty\n") == 0
    assert mail.parse_queue("-Queue ID- --Size-- ...\n\n-- 12 Kbytes in 52 Requests.\n") == 52
    assert mail.parse_queue("엉뚱한 글") is None


def test_메일_판정_경계():
    ok = mail.evaluate(mail.MailStats(sent=8, bounced=2, queue=49), 15)  # 20% = 상(5건 이상)
    by = {r.check_id: r.level for r in ok}
    assert by == {"mail:bounce": "상", "mail:queue": "정상"}
    by = {r.check_id: r.level for r in mail.evaluate(mail.MailStats(sent=9, bounced=1, queue=50), 15)}
    assert by == {"mail:bounce": "정상", "mail:queue": "중"}
    # 시도가 5건 미만이면 비율을 보지 않는다
    assert mail.evaluate(mail.MailStats(sent=0, bounced=1), 15)[0].level == "정상"
    assert [r.check_id for r in mail.evaluate(mail.MailStats(sent=1), 15)] == ["mail:bounce"]  # 큐를 못 읽었으면 큐 판정 없음


def test_메일_기록을_못_읽으면_2회_연속_실패로_본다(cfg):
    def bad(a, b):
        raise mail.ReadError("docker 종료 코드 1")

    cfg.mail_container = "x"
    now = datetime(2027, 1, 18, 10, 15)
    res, stats = mail.check_mail(cfg, now - timedelta(minutes=15), now, log_reader=bad, queue_reader=lambda: "")
    assert stats is None and res[0].check_id == "mail:read" and res[0].failed and res[0].fail_threshold == 2
    res, stats = mail.check_mail(cfg, now - timedelta(minutes=15), now, log_reader=lambda a, b: LOG, queue_reader=lambda: "Mail queue is empty")
    assert stats.sent == 2 and {r.check_id for r in res} == {"mail:bounce", "mail:queue", "mail:read"}


def test_SQL_열린_작업_수는_숫자로_붙는다():
    now = datetime(2027, 1, 18, 12, 0)
    snap = sqlserver.SqlSnapshot(now, [sqlserver.DbInfo("erp", "FULL", log_used_pct=85.0, open_tran=0), sqlserver.DbInfo("pms", "FULL", log_used_pct=5.0)])
    m = {r.check_id: r.metrics for r in sqlserver.evaluate(snap)}
    assert m["sql:erp:logused"]["open_tran"] == 0 and "open_tran" not in m["sql:pms:logused"]  # 읽지 못한 값은 없는 채로
