"""용량 기록(`capacity.py`): 만들기, 바뀔 때만 보내기, 폴더 읽기, 설정 오류. 실제 SQL Server 없이 읽기 함수를 바꿔 끼운다."""

import os
import re
from datetime import timedelta

import pytest

from plantcollect import capacity
from plantcollect.capacity import DbLog, FolderScan, SqlSnap, Tran
from plantcollect.checks.mail import ReadError
from plantcollect.config import Config, ConfigError, parse_folders
from plantcollect.records import collect, enabled

from .test_records import HUB_WORD, NOW, fake_io

GB = 1024 ** 3


def sql_cfg(**kw):
    return Config(mssql_host="db", mssql_password="x", **kw)


def snap(pct=92.0, wait="LOG_BACKUP", last=310, trans=()):
    return SqlSnap([DbLog("erp", pct, 1024.0, wait, last, wait)], list(trans))


def io_with(s, **kw):
    return fake_io(sql_cap=lambda cfg: s, **kw)


def tran(sid=57, open_min=95, log_mb=410.0, **kw):
    return Tran("erp", sid, kw.get("login", "erp_app"), "app01", kw.get("program", "batch"), "sleeping", open_min, log_mb)


def check_rules(rows):
    for r in rows:
        assert r["kind"] == "용량" and r["source_id"].startswith("cap-")
        for k in ("host", "service"):
            assert HUB_WORD.fullmatch(r[k]), (k, r[k])
        assert len(r["text"]) <= 1000 and "://" not in r["text"]
        assert all(isinstance(v, (int, float)) and not isinstance(v, bool) or isinstance(v, str) and len(v) <= 60 for v in r["values"].values())


# ---------------------------------------------------------------- DB 로그

def test_db_log_글과_값은_설계_그대로():
    b = collect(sql_cfg(), {}, NOW, io_with(snap()))
    (r,) = b.records
    assert (r["host"], r["service"], r["level"]) == ("erp", "db-log", "오류")
    assert r["text"] == "로그 1024MB 중 92% 사용 · 비우지 못하는 이유 LOG_BACKUP · 마지막 로그 백업 310분 전"
    assert r["values"] == {"used_pct": 92, "log_mb": 1024, "wait": "LOG_BACKUP", "wait_raw": "LOG_BACKUP", "last_log_min_ago": 310}
    check_rules(b.records)


def test_db_log_단계는_80과_90에서_바뀌고_이력이_없으면_칸을_뺀다():
    def lv(p):
        return collect(sql_cfg(), {}, NOW, io_with(snap(p, last=None))).records[0]
    assert [lv(p)["level"] for p in (79.9, 80, 89.9, 90)] == ["정보", "경고", "경고", "오류"]
    r = lv(50)
    assert "last_log_min_ago" not in r["values"] and "마지막 로그 백업" not in r["text"]


def test_같은_값이면_보내지_않고_1퍼센트_변화나_이유_변화나_10분_뒤에는_보낸다():
    cfg, s = sql_cfg(), snap(92)
    cur: dict = {}
    b = collect(cfg, cur, NOW, io_with(s))
    cur.update(b.commit)
    assert len(b.records) == 1
    soon = NOW + timedelta(minutes=1)
    assert collect(cfg, cur, soon, io_with(snap(92.5))).records == []
    assert len(collect(cfg, cur, soon, io_with(snap(93))).records) == 1  # 1%p
    assert len(collect(cfg, cur, soon, io_with(snap(92, wait="ACTIVE_TRANSACTION"))).records) == 1
    assert len(collect(cfg, cur, NOW + timedelta(minutes=10), io_with(snap(92))).records) == 1


def test_커서는_done으로만_앞으로_간다_받지_못하면_다시_보낸다():
    cfg, cur = sql_cfg(), {}
    b = collect(cfg, cur, NOW, io_with(snap()))  # 허브가 받지 않아 commit을 cur에 반영하지 않았다
    assert cur == {} and len(collect(cfg, cur, NOW + timedelta(minutes=1), io_with(snap())).records) == 1
    assert "cap:db:erp" in b.commit


# ---------------------------------------------------------------- 열린 트랜잭션

def test_db_tran은_글과_값이_설계_그대로():
    b = collect(sql_cfg(), {}, NOW, io_with(snap(trans=[tran()])))
    r = next(x for x in b.records if x["service"] == "db-tran")
    assert r["text"] == "세션 57 · 로그인 erp_app · 접속한 곳 app01 · 프로그램 batch · 95분째 열림 · 로그 410MB · 상태 sleeping"
    assert r["level"] == "경고" and r["host"] == "erp"
    assert r["values"] == {"session_id": 57, "open_min": 95, "log_mb": 410, "status": "sleeping", "login": "erp_app",
                           "client": "app01", "program": "batch"}
    check_rules(b.records)


def test_db_tran은_기준_이하를_빼고_로그_많은_순_다섯까지():
    small = [tran(1, open_min=5, log_mb=10.0), tran(2, open_min=1, log_mb=9)]  # 5분 "넘어야", 10MB "넘어야"
    big = [tran(10 + i, open_min=6, log_mb=100 + i) for i in range(7)]
    b = collect(sql_cfg(), {}, NOW, io_with(snap(trans=small + big)))
    ids = [r["values"]["session_id"] for r in b.records if r["service"] == "db-tran"]
    assert ids == [16, 15, 14, 13, 12]
    b = collect(sql_cfg(), {}, NOW, io_with(snap(trans=[tran(3, open_min=1, log_mb=10.5)])))  # 로그를 많이 쓴 것은 짧아도
    assert [r["values"]["session_id"] for r in b.records if r["service"] == "db-tran"] == [3]
    assert [r for r in collect(sql_cfg(), {}, NOW, io_with(snap(trans=small))).records if r["service"] == "db-tran"] == []


def test_db_tran은_목록이_바뀔_때만_보내고_끝나면_비운다():
    cfg, cur = sql_cfg(), {}
    b = collect(cfg, cur, NOW, io_with(snap(trans=[tran()])))
    cur.update(b.commit)
    later = NOW + timedelta(minutes=2)
    grown = snap(trans=[tran(open_min=97, log_mb=500)])
    assert [r for r in collect(cfg, cur, later, io_with(grown)).records if r["service"] == "db-tran"] == []  # 시간·크기만 달라진 것
    other = collect(cfg, cur, later, io_with(snap(trans=[tran(58)])))
    assert [r["values"]["session_id"] for r in other.records if r["service"] == "db-tran"] == [58]
    gone = collect(cfg, cur, later, io_with(snap()))
    cur.update(gone.commit)
    assert cur["cap:tran:erp"]["sig"] == ""
    assert len([r for r in collect(cfg, cur, later, io_with(snap(trans=[tran()]))).records if r["service"] == "db-tran"]) == 1


def test_남이_정한_이름은_가리고_글_구분자를_바꾼다():
    t = tran(login="a·b https://x.test/p?password=hunter2", program="x" * 100 + "·y")
    r = next(x for x in collect(sql_cfg(), {}, NOW, io_with(snap(trans=[t]))).records if x["service"] == "db-tran")
    assert "hunter2" not in r["text"] and "hunter2" not in str(r["values"]) and "://" not in r["text"]
    assert len(r["values"]["program"]) <= 60 and r["text"].count(" · ") == 6
    check_rules([r])


# ---------------------------------------------------------------- 폴더

def make_files(d, spec):
    """spec: {이름: (크기, 며칠 전)}"""
    for name, (size, days) in spec.items():
        p = d / name
        p.write_bytes(b"x" * size)
        t = NOW.timestamp() - days * 86400
        os.utime(p, (t, t))


def test_폴더_읽기는_바로_아래_일반_파일만_보고_링크와_하위_폴더는_건너뛴다(tmp_path):
    make_files(tmp_path, {"a.log": (3000, 10), "b.log": (1000, 1), "c.txt": (500, 30)})
    sub = tmp_path / "sub"
    sub.mkdir()
    make_files(sub, {"old.log": (9999, 99)})
    try:
        (tmp_path / "link.log").symlink_to(tmp_path / "a.log")
    except (OSError, NotImplementedError):
        pass  # 윈도우에서 링크를 못 만들면 링크 없이 본다
    s = capacity.scan_folder(str(tmp_path), "*.log", 7, NOW.timestamp())
    assert (s.total_bytes, s.files, s.largest) == (4500, 3, ("a.log", 3000))
    assert (s.old_files, s.old_bytes) == (1, 3000)  # c.txt는 패턴 밖, b.log는 새 것
    with pytest.raises(ReadError):
        capacity.scan_folder(str(tmp_path / "없음"), "*", 7, 0)


def test_폴더_글과_값은_설계_그대로():
    scan = FolderScan(int(12.3 * GB), 120, ("a.log", int(2.1 * GB)), 80, int(9.4 * GB))
    cfg = Config(folders=parse_folders("applog=D:D:/applog|*.log|7"))
    cur = {"cap:folder:applog": {"at": "2027-01-01T00:00:00", "bytes": int(4.2 * GB), "old": 0}}
    b = collect(cfg, cur, NOW, fake_io(scan_folder=lambda *a: scan))
    (r,) = b.records
    assert (r["host"], r["service"], r["level"]) == ("D", "folder", "경고")
    assert r["text"] == "폴더 applog · 12.3GB · 파일 120개 · 지난 기록보다 +8.1GB · 가장 큰 파일 a.log 2.1GB · 보관 7일 지난 것 80개 9.4GB"
    v = r["values"]
    assert (v["folder"], v["files"], v["keep_days"], v["old_files"]) == ("applog", 120, 7, 80)
    assert v["gb"] == 12.3 and v["old_gb"] == 9.4 and v["grew_gb"] == 8.1
    check_rules([r])


def test_폴더_처음에는_grew를_빼고_오래된_것이_없으면_정보():
    cfg = Config(folders=parse_folders("applog=D:D:/applog|*.log|7"))
    b = collect(cfg, {}, NOW, fake_io(scan_folder=lambda *a: FolderScan(GB, 2, ("a.log", GB), 0, 0)))
    r = b.records[0]
    assert r["level"] == "정보" and "grew_gb" not in r["values"] and "지난 기록보다" not in r["text"]


def test_폴더는_1퍼센트_변화나_오래된_파일_수가_바뀔_때나_10분_뒤에만_보낸다():
    cfg = Config(folders=parse_folders("applog=D:D:/applog|*.log|7"))
    scans = [FolderScan(100 * GB, 5, ("a", GB), 1, GB)]
    cur: dict = {}
    b = collect(cfg, cur, NOW, fake_io(scan_folder=lambda *a: scans[0]))
    cur.update(b.commit)
    t = NOW + timedelta(minutes=1)
    scans[0] = FolderScan(int(100.5 * GB), 5, ("a", GB), 1, GB)
    assert collect(cfg, cur, t, fake_io(scan_folder=lambda *a: scans[0])).records == []
    scans[0] = FolderScan(102 * GB, 5, ("a", GB), 1, GB)
    assert len(collect(cfg, cur, t, fake_io(scan_folder=lambda *a: scans[0])).records) == 1
    scans[0] = FolderScan(100 * GB, 5, ("a", GB), 2, GB)
    assert len(collect(cfg, cur, t, fake_io(scan_folder=lambda *a: scans[0])).records) == 1
    scans[0] = FolderScan(100 * GB, 5, ("a", GB), 1, GB)
    assert len(collect(cfg, cur, NOW + timedelta(minutes=10), fake_io(scan_folder=lambda *a: scans[0])).records) == 1


def test_한_곳을_못_읽어도_다른_곳은_보내고_커서는_옮기지_않는다():
    cfg = sql_cfg(folders=parse_folders("applog=D:D:/applog|*.log|7"))

    def boom(*_):
        raise ReadError("폴더를 읽지 못함 FileNotFoundError")
    b = collect(cfg, {}, NOW, io_with(snap(), scan_folder=boom))
    assert [r["service"] for r in b.records] == ["db-log"] and "cap:folder:applog" not in b.commit
    assert any("applog" in n for n in b.notes)

    def sql_boom(_):
        raise ReadError("SQL 연결 실패 OperationalError")
    b = collect(cfg, {}, NOW, fake_io(sql_cap=sql_boom, scan_folder=lambda *a: FolderScan(GB, 1, None, 0, 0)))
    assert [r["service"] for r in b.records] == ["folder"] and b.notes


# ---------------------------------------------------------------- 설정

def test_설정이_없으면_돌지_않고_호스트와_비밀번호가_있으면_돈다():
    assert not enabled(Config()) and not enabled(Config(mssql_host="db"))
    assert enabled(sql_cfg()) and enabled(Config(folders=parse_folders("a=D:D:/x|*|1")))


def test_폴더_설정_형식():
    f = parse_folders("applog=D:D:/applog|*.log|7; tmp=C:C:\\temp|*.tmp|30")
    assert [(x.name, x.label, x.path, x.pattern, x.keep_days) for x in f] == [("applog", "D", "D:/applog", "*.log", 7),
                                                                              ("tmp", "C", "C:\\temp", "*.tmp", 30)]
    assert parse_folders("") == [] and parse_folders(" ; ") == []


@pytest.mark.parametrize("bad", ["applog", "applog=D:/x", "applog=D:/x|*.log", "applog=D:/x|*.log|0", "applog=D:/x|*.log|x",
                                 "applog=D:/x|*.log|-3", "=D:D:/x|*|1", "a=D:D:/x||1", "a=:D:/x|*|1", "a=D:|*|1",
                                 "a=D:\\logs|*|1", "a=D:D:/x|*|1;a=D:D:/y|*|1", "a b=D:D:/x|*|1"])
def test_폴더_설정이_틀리면_분명한_문장으로_멈춘다(bad):
    with pytest.raises(ConfigError) as e:
        parse_folders(bad)
    assert re.search(r"[가-힣]", str(e.value))


def test_환경_변수에서_읽는다():
    assert Config.from_env({"PLANTCOLLECT_FOLDERS": "a=D:D:/x|*|1"}).folders[0].keep_days == 1
    with pytest.raises(ConfigError):
        Config.from_env({"PLANTCOLLECT_FOLDERS": "깨짐"})


def test_cli는_설정이_틀리면_시작하지_않고_문장을_낸다(monkeypatch, capsys):
    from plantcollect import cli
    monkeypatch.setenv("PLANTCOLLECT_FOLDERS", "깨짐")
    assert cli.main(["status"]) == 2
    assert "PLANTCOLLECT_FOLDERS" in capsys.readouterr().err


# ---------------------------------------------------------------- 이유 판정(설계 1.1절)

def T(open_min, log_mb):
    return Tran("erp", 1, "u", "c", "p", "sleeping", open_min, log_mb)


@pytest.mark.parametrize(("raw", "rec", "pct", "log_mb", "last", "trans", "want"), [
    ("NOTHING", "FULL", 67, 1000, 30, [], "LOG_BACKUP"),  # 찼는데 NOTHING
    ("LOG_BACKUP", "FULL", 80, 1000, 30, [T(60, 1)], "ACTIVE_TRANSACTION"),  # 백업보다 먼저 열림인데 LOG_BACKUP
    ("LOG_BACKUP", "FULL", 80, 1000, 30, [T(20, 1)], "LOG_BACKUP"),  # 백업보다 나중에 열림
    ("LOG_BACKUP", "FULL", 80, 1000, 30, [T(30, 1)], "LOG_BACKUP"),  # 같은 분은 먼저가 아니다
    ("NOTHING", "FULL", 80, 1000, None, [T(9999, 1)], "LOG_BACKUP"),  # 백업 이력 없음: 먼저/나중을 가릴 수 없다
    ("NOTHING", "FULL", 80, 1000, None, [T(1, 400)], "ACTIVE_TRANSACTION"),  # 절반(400MB) 이상
    ("NOTHING", "FULL", 80, 1000, None, [T(1, 399.9)], "LOG_BACKUP"),
    ("NOTHING", "FULL", 80, None, None, [T(1, 400)], "LOG_BACKUP"),  # 로그 크기를 모르면 절반 규칙은 못 본다
    ("NOTHING", "SIMPLE", 80, 1000, 30, [], "NOTHING"),  # FULL이 아니면 2번 대신 원래 값
    ("LOG_BACKUP", "SIMPLE", 80, 1000, 30, [T(60, 1)], "ACTIVE_TRANSACTION"),  # 1번은 모델과 상관없다
    ("REPLICATION", "FULL", 80, 1000, 30, [], "REPLICATION"),
    ("AVAILABILITY_REPLICA", "FULL", 80, 1000, 30, [T(20, 1)], "AVAILABILITY_REPLICA"),
    ("CHECKPOINT", "FULL", 80, 1000, 30, [], "LOG_BACKUP"),
    ("ACTIVE_TRANSACTION", "FULL", 80, 1000, 30, [], "LOG_BACKUP"),  # 열린 작업이 없으면 지난 값일 뿐
    ("", "FULL", 80, 1000, 30, [], "LOG_BACKUP"),
])
def test_이유는_직접_판정한다(raw, rec, pct, log_mb, last, trans, want):
    assert capacity.judge_wait(raw, rec, pct, log_mb, last, trans) == want


def test_글의_이유는_판정값이고_원래_값은_wait_raw에_둔다():
    s = SqlSnap([DbLog("erp", 80.0, 1000.0, "ACTIVE_TRANSACTION", 30, "LOG_BACKUP")], [])
    (r,) = collect(sql_cfg(), {}, NOW, io_with(s)).records
    assert "비우지 못하는 이유 ACTIVE_TRANSACTION" in r["text"]
    assert r["values"]["wait"] == "ACTIVE_TRANSACTION" and r["values"]["wait_raw"] == "LOG_BACKUP"


def test_빼기로_한_DB는_점검도_기록도_하지_않는다(tmp_path):
    from plantcollect.checks.sqlserver import DbInfo, SqlSnapshot, check_sql

    cfg = Config(data_dir=tmp_path, mssql_host="h", mssql_password="x", mssql_skip=("erp_hist",))
    got = check_sql(cfg, fetcher=lambda _: SqlSnapshot(NOW, [DbInfo("erp", "FULL", log_used_pct=3), DbInfo("erp_hist", "FULL", log_used_pct=86)]))
    assert {r.asset for r in got} == {"erp", "mssql"}  # mssql은 연결 점검
    snap = SqlSnap([DbLog("erp", 3, 256, "LOG_BACKUP", 5), DbLog("erp_hist", 86, 128, "LOG_BACKUP", 5)], [Tran("erp_hist", 60, "lab_op", "h", "p", "sleeping", 20, 50)])
    rows = collect(cfg, {}, NOW, fake_io(sql_cap=lambda _: snap)).records
    assert {r["host"] for r in rows if r["kind"] == "용량"} == {"erp"}
