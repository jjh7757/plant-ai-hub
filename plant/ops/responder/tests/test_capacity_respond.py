"""로그 백업과 파일 정리 조치. SQL Server와 백업 명령은 가짜다(실제 SQL Server는 주 세션이 따로 확인한다)."""

import os
import time

import pytest

from plantrespond import devices
from plantrespond.app import Refused, Responder
from plantrespond.config import Config, parse_clean
from plantrespond.devices import DeviceError, Folders, LogBackup, LogState, TranInfo, judge_wait

NOW = time.time()


def act(kind, target, op="적용"):
    return {"action_no": 1, "kind": kind, "op": op, "target": target, "minutes": None, "requested_by": "120015"}


class Sql:
    """읽을 때마다 순서대로 다음 값을 준다(마지막 값은 계속)."""

    def __init__(self, *seq):
        self.seq, self.n = list(seq), 0

    def __call__(self):
        v = self.seq[min(self.n, len(self.seq) - 1)]
        self.n += 1
        if isinstance(v, Exception):
            raise v
        return v


def ls(pct, wait="LOG_BACKUP"):
    return {"erp": LogState(pct, 1024.0, wait, wait)}


def backup(sql, rc=0, err="", **kw):
    calls = []

    def run(args, stdin):
        calls.append(args)
        return rc, "", err
    return LogBackup(("plantbackup",), ("erp",), sql, run, verify_sec=0.05, poll_sec=0, sleep=lambda _: None, **kw), calls


def resp(tmp_path, **kw):
    return Responder(Config(data_dir=tmp_path), **kw)


# ---------------------------------------------------------------- 이유 판정

@pytest.mark.parametrize(("raw", "rec", "pct", "mb", "last", "trans", "want"), [
    ("NOTHING", "FULL", 67, 1000, 30, [], "LOG_BACKUP"),
    ("LOG_BACKUP", "FULL", 80, 1000, 30, [TranInfo(60, 1)], "ACTIVE_TRANSACTION"),
    ("LOG_BACKUP", "FULL", 80, 1000, 30, [TranInfo(30, 1)], "LOG_BACKUP"),
    ("NOTHING", "FULL", 80, 1000, None, [TranInfo(9999, 1)], "LOG_BACKUP"),
    ("NOTHING", "FULL", 80, 1000, None, [TranInfo(1, 400)], "ACTIVE_TRANSACTION"),
    ("NOTHING", "FULL", 80, 1000, None, [TranInfo(1, 399.9)], "LOG_BACKUP"),
    ("NOTHING", "SIMPLE", 80, 1000, 30, [], "NOTHING"),
    ("REPLICATION", "FULL", 80, 1000, 30, [], "REPLICATION"),
    ("CHECKPOINT", "FULL", 80, 1000, 30, [], "LOG_BACKUP"),
    ("", "FULL", 80, 1000, 30, [], "LOG_BACKUP"),
])
def test_이유는_직접_판정한다(raw, rec, pct, mb, last, trans, want):
    assert judge_wait(raw, rec, pct, mb, last, trans) == want


# ---------------------------------------------------------------- 로그 백업

def test_로그_백업은_명령을_셸_없이_부르고_내려간_것을_확인해야_성공(tmp_path):
    b, calls = backup(Sql(ls(92), ls(92), ls(4)))  # 전, (아직 안 내려감), 후
    r = resp(tmp_path, backup=b)
    out = r.act(act("로그백업", "erp"))
    assert out == {"result": "ok", "verified": True, "message": "로그 사용률이 92%에서 4%로 내려갔습니다."}
    assert calls == [["plantbackup", "log", "--only", "erp"]]


def test_내려가지_않으면_성공이라_하지_않고_이유를_문장으로(tmp_path):
    r = resp(tmp_path, backup=backup(Sql(ls(80, "ACTIVE_TRANSACTION")))[0])
    with pytest.raises(Refused) as e:
        r.act(act("로그백업", "erp"))
    assert (e.value.status, e.value.code) == (502, "not_verified") and "끝나지 않은 작업이 로그를 붙잡고 있습니다" in e.value.message
    r = resp(tmp_path, backup=backup(Sql(ls(80, "REPLICATION")))[0])
    with pytest.raises(Refused) as e:
        r.act(act("로그백업", "erp"))
    assert "REPLICATION" in e.value.message and e.value.code == "not_verified"


def test_처음부터_부족하지_않으면_그대로여도_성공():
    assert backup(Sql(ls(3, "NOTHING")))[0].backup("erp") == (True, "로그를 백업했습니다. 로그 사용률은 3%입니다.")


def test_내려갔어도_아직_기준을_넘으면_성공이_아니다():
    ok, msg = backup(Sql(ls(92), ls(88, "ACTIVE_TRANSACTION")))[0].backup("erp")
    assert not ok and "88%" in msg and "끝나지 않은 작업" in msg
    assert not backup(Sql(ls(92), ls(80)))[0].backup("erp")[0]  # 경계: 80%는 아직 부족하다
    assert backup(Sql(ls(92), ls(79)))[0].backup("erp") == (True, "로그 사용률이 92%에서 79%로 내려갔습니다.")


def test_방금_한_백업보다_먼저_열린_트랜잭션을_가려낸다():
    from plantrespond.devices import TranInfo, judge_wait

    assert judge_wait("LOG_BACKUP", "FULL", 80, 256, 0.02, [TranInfo(0.28, 59)]) == "ACTIVE_TRANSACTION"  # 1초 전 백업, 17초 전 시작(2026-12-16 실측)
    assert judge_wait("NOTHING", "FULL", 80, 256, 0.2, [TranInfo(0.1, 59)]) == "LOG_BACKUP"


def test_백업_명령이_실패하면_짧은_까닭만_낸다(tmp_path):
    b, _ = backup(Sql(ls(92)), rc=2, err="password=hunter2 연결 실패\n전체 출력")
    with pytest.raises(DeviceError) as e:
        b.backup("erp")
    assert str(e.value) == "로그 백업 명령이 실패했습니다(종료 코드 2)." and "hunter2" not in str(e.value)
    with pytest.raises(DeviceError, match="90초 안에 끝나지 않았습니다"):
        backup(Sql(ls(92)), rc=127, err="TimeoutExpired")[0].backup("erp")
    with pytest.raises(DeviceError, match="FileNotFoundError"):
        backup(Sql(ls(92)), rc=127, err="FileNotFoundError")[0].backup("erp")


def test_다시_읽지_못하거나_DB가_없으면_성공이_아니다():
    with pytest.raises(DeviceError, match="다시 읽지 못했습니다"):
        backup(Sql(ls(92), DeviceError("SQL Server에 연결하지 못했습니다(OperationalError).")))[0].backup("erp")
    with pytest.raises(DeviceError, match="찾지 못했습니다"):
        backup(Sql({}))[0].backup("erp")


def test_정해_둔_DB와_op만_된다(tmp_path):
    b, calls = backup(Sql(ls(92)))
    r = resp(tmp_path, backup=b)
    for target in ("hr", "erp; rm -rf /", ""):
        with pytest.raises(Refused) as e:
            r.act(act("로그백업", target))
        assert e.value.status == 409
    with pytest.raises(Refused) as e:
        r.act(act("로그백업", "erp", "해제"))
    assert e.value.status == 422 and calls == []
    with pytest.raises(Refused, match="정해 두지"):
        resp(tmp_path).act(act("로그백업", "erp"))


def test_상태는_장비마다_따로_읽고_백업이_죽으면_can에서_뺀다(tmp_path):
    r = resp(tmp_path, backup=backup(Sql(ls(92, "ACTIVE_TRANSACTION")))[0])
    d = r.state()
    assert d["db_logs"] == [{"name": "erp", "used_pct": 92, "log_mb": 1024, "wait": "ACTIVE_TRANSACTION"}] and d["can"] == ["로그백업"]
    r = resp(tmp_path, backup=backup(Sql(DeviceError("SQL Server에 연결하지 못했습니다(X).")))[0])
    d = r.state()
    assert d["can"] == [] and d["db_logs"] == [] and len(d["errors"]) == 1


def test_설정이_없으면_로그_백업을_만들지_않는다(tmp_path):
    cfg = Config(data_dir=tmp_path, log_backup_cmd=("x",), log_backup_dbs=("erp",))  # 로그인이 없다
    assert Responder(cfg).backup is None
    cfg = Config(data_dir=tmp_path, log_backup_cmd=("x",), log_backup_dbs=("erp",), mssql_host="db", mssql_password="p")
    assert Responder(cfg).backup is not None


# ---------------------------------------------------------------- 파일 정리

def put(d, name, days, size=10):
    p = d / name
    p.write_bytes(b"x" * size)
    t = NOW - days * 86400
    os.utime(p, (t, t))
    return p


def rule(tmp_path, pattern="*.log", days=7):
    return parse_clean(f"applog={tmp_path}|{pattern}|{days}")


def test_조건에_맞는_파일만_지우고_나머지는_남는다(tmp_path):
    put(tmp_path, "old1.log", 30, 100)
    put(tmp_path, "old2.log", 8, 200)
    keep_new = put(tmp_path, "new.log", 1)
    keep_edge = put(tmp_path, "edge.log", 6.9)
    keep_other = put(tmp_path, "old.txt", 30)  # 패턴 밖
    sub = tmp_path / "sub"
    sub.mkdir()
    keep_sub = put(sub, "old.log", 99)
    (tmp_path / "dir.log").mkdir()  # 이름이 맞는 폴더
    try:
        (tmp_path / "link.log").symlink_to(keep_other)
        os.utime(tmp_path / "link.log", (NOW - 99 * 86400,) * 2, follow_symlinks=False)
        link = True
    except (OSError, NotImplementedError, NotADirectoryError):
        link = False  # 윈도우에서 링크를 못 만들면 링크 없이 본다
    f = Folders(rule(tmp_path), now=lambda: NOW)
    ok, msg = f.clean("applog")
    assert ok and msg == "파일 2개, 0.0MB를 지웠습니다."
    assert not (tmp_path / "old1.log").exists() and not (tmp_path / "old2.log").exists()
    for p in (keep_new, keep_edge, keep_other, keep_sub, tmp_path / "dir.log"):
        assert p.exists(), p
    if link:
        assert (tmp_path / "link.log").is_symlink() and keep_other.exists()


def test_지울_것이_없어도_성공이고_상태에_보인다(tmp_path):
    put(tmp_path, "new.log", 1)
    r = Responder(Config(data_dir=tmp_path), folders=Folders(rule(tmp_path), now=lambda: NOW))
    assert r.state()["folders"] == [{"name": "applog", "old_files": 0, "old_mb": 0.0, "keep_days": 7}] and r.state()["can"] == ["파일정리"]
    assert r.act(act("파일정리", "applog")) == {"result": "ok", "verified": True, "message": "지울 파일이 없습니다."}


def test_상태는_지울_수_있는_것만_센다(tmp_path):
    put(tmp_path, "a.log", 30, 1024 * 1024)
    put(tmp_path, "b.log", 30, 1024 * 1024)
    put(tmp_path, "c.txt", 30, 1024 * 1024)
    rows, errs = Folders(rule(tmp_path), now=lambda: NOW).state()
    assert rows == [{"name": "applog", "old_files": 2, "old_mb": 2.0, "keep_days": 7}] and errs == []


def test_지우지_못한_파일이_있으면_성공이라_하지_않고_몇_개인지_적는다(tmp_path, monkeypatch):
    put(tmp_path, "a.log", 30)
    put(tmp_path, "b.log", 30)
    real = os.unlink

    def unlink(p, *a, **k):
        if str(p).endswith("a.log"):
            raise PermissionError
        return real(p, *a, **k)
    monkeypatch.setattr(os, "unlink", unlink)
    r = Responder(Config(data_dir=tmp_path), folders=Folders(rule(tmp_path), now=lambda: NOW))
    with pytest.raises(Refused) as e:
        r.act(act("파일정리", "applog"))
    assert e.value.code == "not_verified" and e.value.message == "파일 1개를 지웠고 1개가 남았습니다(지우지 못한 것 1개)."


def test_지우기_직전에_바뀐_파일은_지우지_않는다(tmp_path, monkeypatch):
    p = put(tmp_path, "a.log", 30)
    f = Folders(rule(tmp_path), now=lambda: NOW)
    real = f._old

    def old(r):
        out = real(r)
        os.utime(p, (NOW, NOW))  # 목록을 만든 뒤 새로 쓰였다
        return out
    monkeypatch.setattr(f, "_old", old)
    ok, msg = f.clean("applog")
    assert ok and p.exists() and msg == "지울 파일이 없습니다."


def test_정해_둔_폴더와_op만_된다(tmp_path):
    p = put(tmp_path, "a.log", 30)
    r = Responder(Config(data_dir=tmp_path), folders=Folders(rule(tmp_path), now=lambda: NOW))
    for target in ("other", "../x", str(tmp_path), ""):
        with pytest.raises(Refused) as e:
            r.act(act("파일정리", target))
        assert e.value.status == 409
    with pytest.raises(Refused) as e:
        r.act(act("파일정리", "applog", "해제"))
    assert e.value.status == 422 and p.exists()


def test_폴더가_없거나_링크면_거절하고_다른_폴더는_본다(tmp_path):
    good = tmp_path / "good"
    good.mkdir()
    put(good, "a.log", 30)
    rules = parse_clean(f"gone={tmp_path / 'gone'}|*|1;good={good}|*.log|7")
    r = Responder(Config(data_dir=tmp_path), folders=Folders(rules, now=lambda: NOW))
    d = r.state()
    assert [x["name"] for x in d["folders"]] == ["good"] and len(d["errors"]) == 1 and d["can"] == ["파일정리"]
    with pytest.raises(DeviceError, match="읽지 못했습니다"):
        r.act(act("파일정리", "gone"))
    link = tmp_path / "lnk"
    try:
        link.symlink_to(good, target_is_directory=True)
    except (OSError, NotImplementedError):
        return
    with pytest.raises(DeviceError, match="링크"):
        Folders(parse_clean(f"lnk={link}|*|1"), now=lambda: NOW).clean("lnk")
    assert (good / "a.log").exists()


# ---------------------------------------------------------------- 설정

def test_파일_정리_설정():
    d = os.path.abspath(os.sep + "data")
    (r,) = parse_clean(f"applog={d}{os.sep}app|*.log|7")
    assert (r.name, r.pattern, r.keep_days) == ("applog", "*.log", 7) and os.path.isabs(r.path)
    assert parse_clean("") == () and len(parse_clean(f"a={d}|*|1; b={d}x|*|2")) == 2


@pytest.mark.parametrize("bad", ["applog", "applog=/x|*.log", "applog=relative/dir|*.log|7", "applog=.|*.log|7", "applog=D:|*.log|7",
                                 f"a={os.path.abspath(os.sep)}|*|7", f"a={os.path.abspath(os.sep)}x|*|0", f"a={os.path.abspath(os.sep)}x|*|-1",
                                 f"a={os.path.abspath(os.sep)}x|*|abc", f"a={os.path.abspath(os.sep)}x||7", f"a={os.path.abspath(os.sep)}x|a/b|7",
                                 f"a={os.path.abspath(os.sep)}x|*|7;a={os.path.abspath(os.sep)}y|*|7", f"=x|*|7",
                                 f"a={os.path.abspath(os.sep)}x{os.sep}..|*|7"])
def test_파일_정리_설정이_틀리면_시작할_때_멈춘다(bad):
    with pytest.raises(SystemExit):
        parse_clean(bad)


def test_윈도우_드라이브_뿌리는_거절한다():
    if os.name != "nt":
        pytest.skip("윈도우 경로")
    for bad in ("a=C:\\|*|7", "a=C:/|*|7", "a=\\\\srv\\share|*|7"):
        with pytest.raises(SystemExit):
            parse_clean(bad)
    assert parse_clean("a=C:\\logs|*.log|7")[0].path == "C:\\logs"


def test_로그_백업_설정(monkeypatch):
    env = {"PLANTRESPOND_LOG_BACKUP_CMD": '["uv","run","plantbackup"]', "PLANTRESPOND_LOG_BACKUP_DBS": "erp, mes",
           "PLANTRESPOND_MSSQL_HOST": "db", "PLANTRESPOND_MSSQL_PASSWORD": "p"}
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    c = Config.from_env()
    assert c.log_backup_cmd == ("uv", "run", "plantbackup") and c.log_backup_dbs == ("erp", "mes") and c.mssql_user == "monitor_op"
    for k, v in (("PLANTRESPOND_LOG_BACKUP_CMD", "plantbackup"), ("PLANTRESPOND_LOG_BACKUP_CMD", '"x"'), ("PLANTRESPOND_LOG_BACKUP_DBS", "erp;drop"),
                 ("PLANTRESPOND_MSSQL_PASSWORD", "")):
        monkeypatch.setenv(k, v)
        with pytest.raises(SystemExit):
            Config.from_env()
        monkeypatch.setenv(k, env[k])


def test_pymssql은_늦게_불러온다():
    assert "pymssql" not in vars(devices)
