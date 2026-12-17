"""시연 서버의 실습 자리(lab/lab.py). DB와 컨테이너 없이 폴더와 다시 채우는 때만 본다.

    cd plant/hub/backend; uv run pytest ../../showcase/tests
"""

from __future__ import annotations

import importlib
import re
import sys
import time
from datetime import date
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lab"))


@pytest.fixture()
def lab(tmp_path, monkeypatch):
    monkeypatch.setenv("LAB_LOG_DIR", str(tmp_path))
    return importlib.reload(importlib.import_module("lab"))


class Fs:
    """작은 가짜 파일 시스템(총 1,000,000바이트). 쓴 파일의 크기를 더해 여유를 센다."""

    def __init__(self, folder, total=1_000_000):
        self.folder, self.total = folder, total

    def __call__(self, _path):
        used = sum(p.stat().st_size for p in self.folder.iterdir())
        return type("U", (), {"total": self.total, "used": used, "free": self.total - used})


@pytest.fixture()
def disk(lab, tmp_path, monkeypatch):
    monkeypatch.setattr(lab, "MB", 1000)  # 1MB를 1000바이트로
    monkeypatch.setattr(lab.shutil, "disk_usage", Fs(tmp_path))
    return tmp_path


def test_평소_로그_볼륨은_보관_기간이_지난_열네_개와_작은_오늘_로그이고_여유가_20퍼센트_넘는다(lab, disk):
    now = time.time()
    lab.make_files(now)
    assert lab.old_files(now) == 14 and len(list(disk.glob("app-*.log"))) == 15 and not lab.disk_bad()
    assert lab.free_pct() >= lab.FREE_PCT and sum(p.stat().st_size > 0 for p in disk.glob("app-*.log")) == 15  # 구멍이 아니라 쓴 글
    for p in disk.glob("app-*.log"):
        if p.stat().st_mtime < now - lab.KEEP_DAYS * 86400:
            p.unlink()  # 방문자가 정리했다
    assert lab.old_files(now) == 0 and lab.disk_bad()
    lab.make_files(now)
    next(p for p in disk.glob("app-*.log") if p.stat().st_mtime < now - 86400 * 8).unlink()
    assert lab.disk_bad()  # 만들다 만 상태
    lab.make_files(now)
    assert lab.old_files(now) == 14


def test_로그_볼륨_문제를_시작하면_오늘_로그를_키워_여유를_20퍼센트_밑으로_줄인다(lab, disk):
    naps = []
    lab.set_disk("")  # 평소 상태를 처음 만든다
    lab.set_disk("erpconf", sleep=naps.append)  # 다른 문제를 시작할 때 이상이 없으면 손대지 않는다
    assert not lab.disk_bad() and naps == [] and lab.old_files() == 14
    before = {p.name: p.stat().st_size for p in disk.glob("app-*.log")}
    lab.set_disk("disklog", sleep=naps.append)
    assert 10 < lab.free_pct() <= lab.FREE_FILL and lab.disk_bad() and naps == [lab.SEEN_SEC]  # 방금 만든 폴더라 수집기가 정상을 볼 때까지 기다린다
    grown = [p.name for p in disk.glob("app-*.log") if p.stat().st_size > before[p.name]]
    assert grown == [f"app-{date.today()}.log"] and lab.old_files() == 14  # 오래된 파일은 그대로, 오늘 로그만 자랐다
    lab.set_disk("erpconf", sleep=naps.append)  # 다른 문제를 시작하면 평소로
    assert not lab.disk_bad() and lab.free_pct() >= lab.FREE_PCT


def test_로그_볼륨이_가득_차_있어도_정리하면_여유가_돌아온다(lab, disk):
    lab.make_files()
    lab.set_disk("disklog", sleep=lambda _: None)
    for p in disk.glob("app-*.log"):
        if p.stat().st_mtime < time.time() - lab.KEEP_DAYS * 86400:
            p.unlink()  # 조치 서버의 "오래된 파일 정리"와 같은 조건(보관 기간이 지난 파일만)
    assert lab.free_pct() > 80 and not lab.old_files()


def test_처음에는_바로_채우고_비운_뒤에는_기다린다(lab):
    t, empty, filled = [0.0], [True], []
    s = lab.Spot("x", lambda: empty[0], lambda: (filled.append(t[0]), empty.__setitem__(0, False)), clock=lambda: t[0])
    assert s.tick() and filled == [0.0]
    assert not s.tick()
    empty[0] = True  # 방문자가 비웠다
    t[0] = 100
    assert not s.tick()
    t[0] = 100 + lab.AGAIN_SEC - 1
    assert not s.tick()
    t[0] = 100 + lab.AGAIN_SEC
    assert s.tick() and len(filled) == 2


def test_조사가_시작되면_기다리지_않고_채운다(lab):
    empty, filled = [False], []
    s = lab.Spot("x", lambda: empty[0], lambda: (filled.append(1), empty.__setitem__(0, False)), clock=lambda: 0.0)
    assert not s.tick(at_once=True)  # 차 있으면 손대지 않는다
    empty[0] = True
    assert not s.tick() and s.tick(at_once=True) and len(filled) == 1


def test_허브가_알리면_기다림을_끝낸다(lab, tmp_path, monkeypatch):
    monkeypatch.setattr(lab, "SIGNAL", tmp_path / "want")
    naps = []
    assert lab.asked() == 0.0 and not lab.wait(0.0, 5, sleep=naps.append) and len(naps) == 5
    assert lab.wait(0.0, 5, sleep=lambda _: lab.SIGNAL.write_text("1"))
    assert not lab.wait(lab.asked(), 2, sleep=naps.append)


def test_채우지_못하면_다음에_다시_해_본다(lab):
    n = []

    def fill():
        n.append(1)
        if len(n) < 2:
            raise RuntimeError("아직 DB가 없다")
    s = lab.Spot("x", lambda: len(n) < 2, fill, clock=lambda: 0.0)
    with pytest.raises(RuntimeError):
        s.tick()
    assert s.tick() and len(n) == 2


# ---------------------------------------------------------------- 실습용 ERP와 DNS(svc.py)


@pytest.fixture()
def svc(tmp_path, monkeypatch, lab):
    import svc as m

    conf, ack = tmp_path / "conf", tmp_path / "ack"
    conf.mkdir(), ack.mkdir()
    monkeypatch.setattr(m, "CONF", conf)
    monkeypatch.setattr(m, "ACK", ack)
    return m


class Child:
    def __init__(self):
        self.alive = True

    def poll(self):
        return None if self.alive else 1

    def terminate(self):
        self.alive = False

    def wait(self, *_):
        return 0


def test_부탁이_바뀔_때만_띄우고_멈춘다(svc):
    made = []
    k = svc.Keeper("dns", lambda: (made.append(Child()), made[-1])[1])
    assert not k.tick()  # 부탁이 없다
    assert not svc.ask("dns", True, wait_sec=0) and k.tick() and not k.tick() and len(made) == 1
    made[0].alive = False  # 설정이 틀려 스스로 죽은 것은 살리지 않는다
    assert not k.tick() and len(made) == 1
    svc.ask("dns", True, wait_sec=0)
    assert k.tick() and len(made) == 2 and int((svc.ACK / "dns.ack").read_text()) == k.seen
    svc.ask("dns", False, wait_sec=0)
    assert k.tick() and not made[1].alive and k.child is None


@pytest.fixture()
def erp(svc, lab, tmp_path, monkeypatch):
    """업무 ERP의 설정 폴더와, 다시 시작 부탁을 세는 자리."""
    conf, run = tmp_path / "erp-conf", tmp_path / "erp-run"
    conf.mkdir(), run.mkdir()
    monkeypatch.setattr(svc, "ERP_CONF", conf)
    monkeypatch.setattr(svc, "ERP_RUN", run)
    asked = []
    monkeypatch.setattr(svc, "ask", lambda name, go: asked.append((name, svc.read_env((conf / "erp.env").read_text(encoding="utf-8")).get("ERP_SECRET_KEY"))) or True)
    monkeypatch.setattr(lab, "erp_up", lambda: True)
    return conf, asked


def test_고른_문제가_ERP일_때만_업무_ERP를_멈추고_다른_문제를_시작하면_되돌린다(erp, lab):
    conf, asked = erp
    naps = []
    lab.set_erp()  # 처음 켰을 때: 설정 파일만 만들고 ERP는 다시 시작하지 않는다
    assert asked == [] and not lab.erp_changed()
    lab.set_erp("dblog")
    assert asked == []
    lab.set_erp("erpconf", sleep=naps.append, now=lambda: time.time() + 3600)
    assert asked == [("erp", "change-me-long-random-secret")] and lab.erp_changed() and naps == []
    lab.set_erp("disklog")
    assert asked[-1] == ("erp", None) and not lab.erp_changed()


def test_방금까지_멈춰_있었으면_수집기가_정상을_볼_때까지_기다렸다가_멈춘다(erp, lab):
    _, asked = erp
    naps = []
    lab.set_erp()
    lab.set_erp("erpconf", sleep=naps.append, now=lambda: time.time() + 3600)
    lab.set_erp("erpconf", sleep=naps.append)
    assert [k for _, k in asked] == ["change-me-long-random-secret", None, "change-me-long-random-secret"] and sum(naps) == lab.SEEN_SEC


def test_아무도_조치하지_않으면_8분_뒤_되돌린다(erp, lab):
    _, asked = erp
    t = [0.0]
    s = lab.Spot("업무 ERP", lab.erp_changed, lab.set_erp, clock=lambda: t[0], always=True, again=lab.ERP_BACK_SEC)
    assert s.tick() and not s.tick()
    lab.svc.put(lab.svc.ERP_CONF / "erp.env", lab.ERP_BAD)
    assert not s.tick()
    t[0] = 470
    assert not s.tick() and lab.erp_changed()
    t[0] = 480
    assert s.tick() and not lab.erp_changed() and asked == [("erp", None)]


def test_업무_ERP의_관리_프로그램(erp, svc, tmp_path):
    import json

    import erp_run
    conf, _ = erp
    t = [0.0]
    code = "import os, sys; print('키', os.environ.get('ERP_SECRET_KEY')); sys.stdout.flush(); sys.exit(1) if os.environ.get('ERP_SECRET_KEY') == 'bad' else sys.stdin.read() or __import__('time').sleep(30)"
    logs = tmp_path / "plant-app"  # 로그 볼륨
    logs.mkdir()
    e = erp_run.Erp(conf, svc.ERP_RUN, [sys.executable, "-c", code], clock=lambda: t[0], logs=logs)
    read = lambda: (logs / "erp.log").read_text(encoding="utf-8") if (logs / "erp.log").exists() else ""  # noqa: E731

    def until(ok):
        end = time.monotonic() + 15
        while not ok() and time.monotonic() < end:
            time.sleep(0.05)
        assert ok()

    try:
        e.tick()  # 부탁도 설정 파일도 없으면 그냥 띄운다
        first = e.child
        e.tick()
        assert first.poll() is None and e.child is first
        svc.put(conf / "erp.env", "ERP_SECRET_KEY=bad\n")
        svc.put(conf / "erp.want", json.dumps({"n": 7, "run": True}))
        e.tick()  # 새 설정으로 다시 띄운다
        assert e.child is not first and first.poll() is not None and (svc.ERP_RUN / "erp.ack").read_text() == "7"
        until(lambda: e.child.poll() is not None)
        e.tick()
        assert e.child is None and "종료 코드 1" in read() and "bad" in read()
        e.tick()
        assert e.child is None  # 5초를 기다린다
        t[0] = 5
        e.tick()
        assert e.child is not None
    finally:
        e.stop()


def test_메일_DNS를_틀리게_한다(svc, lab, monkeypatch):
    monkeypatch.setattr(svc, "ask", lambda name, run: True)
    lab.break_dns()
    good, bad = ((svc.CONF / f"dnsmasq.conf{x}").read_text(encoding="utf-8") for x in (".good", ""))
    look = lambda text: lambda name: next((ln.encode() for ln in text.splitlines() if ln.startswith(f"txt-record={name},")), b"")  # noqa: E731
    assert svc.mail_records_ok(look(good)) and not svc.mail_records_ok(look(bad))


def test_조사가_시작되면_고른_문제에_맞게_다시_만든다(lab, tmp_path, monkeypatch):
    monkeypatch.setattr(lab, "SIGNAL", tmp_path / "want")
    assert lab.case_now() == ""
    lab.SIGNAL.write_text("1797430000 erpconf")
    made = []
    s = lab.Spot("x", lambda: False, made.append, clock=lambda: 0.0, always=True)
    assert s.tick() and not s.tick() and s.tick(True, lab.case_now()) and made == ["", "erpconf"]


# ---------------------------------------------------------------- 업무 DB의 로그(dblog)와 로그 백업 부탁


class Db:
    """로그 사용률과 마지막 로그 백업 시각을 가진 가짜 DB. 백업 부탁이 성공하면 사용률이 내려간다."""

    def __init__(self, lab, monkeypatch, pct=5, back=1e9, ok=True):
        self.pct, self.back, self.ok, self.asks, self.fills = pct, back, ok, 0, 0
        monkeypatch.setattr(lab, "log_pct", lambda: self.pct)
        monkeypatch.setattr(lab, "log_bad", lambda: self.pct >= lab.LOW_PCT)
        monkeypatch.setattr(lab.ask_backup, "ask", self.ask)
        monkeypatch.setattr(lab, "fill_log", self.fill)
        monkeypatch.setattr(lab, "connect", lambda db: self)
        monkeypatch.setattr(lab, "back_age", lambda cur: self.back)

    def ask(self):
        self.asks += 1
        if self.ok:
            self.pct, self.back = 3, 0
        return self.ok, "" if self.ok else "잠금 시간 초과"

    def fill(self):
        self.fills += 1
        self.pct = 86

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def cursor(self):
        return self


@pytest.fixture()
def db(lab, monkeypatch):
    return lambda **k: Db(lab, monkeypatch, **k)


def test_DB_로그_문제를_시작하면_로그를_채우고_다른_문제를_시작하면_백업을_부탁해_되돌린다(lab, db):
    d, naps = db(), []
    lab.set_db("erpconf", sleep=naps.append)
    assert d.asks == d.fills == 0  # 평소에는 손대지 않는다
    lab.set_db("dblog", sleep=naps.append)
    assert d.fills == 1 and d.pct == 86 and d.asks == 0 and naps == []
    lab.set_db("disklog", sleep=naps.append)  # 다른 문제를 시작하면 먼저 되돌린다
    assert d.asks == 1 and d.pct == 3 and d.fills == 1


def test_방금_비워졌으면_수집기가_정상을_볼_때까지_기다렸다가_채운다(lab, db):
    d, naps = db(pct=86), []
    lab.set_db("dblog", sleep=naps.append)
    assert d.asks == 1 and d.fills == 1 and naps == [lab.SEEN_SEC]  # 찬 채로 시작했다: 비우고, 기다리고, 다시 채운다


def test_백업_부탁이_실패하면_새_부탁으로_다시_하고_끝내_실패하면_알린다(lab, db):
    d = db(pct=90, ok=False)
    with pytest.raises(RuntimeError, match="잠금 시간 초과"):
        lab.set_db("erpconf")
    assert d.asks == 2 and d.fills == 0  # 찬 로그에 입력하지 않는다


def test_채운_뒤_90퍼센트를_넘으면_바로_백업을_부탁한다(lab, db, monkeypatch):
    d = db()
    monkeypatch.setattr(lab, "fill_log", lambda: setattr(d, "pct", 92) or 92)
    lab.set_db("dblog", sleep=lambda _: None)
    assert d.asks == 1 and d.pct == 3


def test_채우기는_86퍼센트에서_멈추고_자료는_비운다(lab, monkeypatch):
    pct, sql = [10], []

    class Cur:
        def execute(self, q, *a):
            sql.append(q)
            if q.startswith("INSERT"):
                pct[0] += 1.0

    class Conn(Cur):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def cursor(self):
            return self

    monkeypatch.setattr(lab, "connect", lambda db: Conn())
    monkeypatch.setattr(lab, "used_pct", lambda cur: pct[0])
    assert lab.fill_log() == 86
    assert sql[-1] == "TRUNCATE TABLE lab.bulk_in" and sum(q.startswith("INSERT") for q in sql) == 76 and all("lab.bulk_in" in q for q in sql)


# ---------------------------------------------------------------- 로그 백업 부탁(ask_backup.py)


@pytest.fixture()
def ask(tmp_path, monkeypatch):
    import ask_backup as m

    a, o = tmp_path / "ask", tmp_path / "out"
    a.mkdir(), o.mkdir()
    monkeypatch.setattr(m, "ASK", a)
    monkeypatch.setattr(m, "OUT", o)
    return m


def reply(m, text, extra=""):
    """부탁을 읽는 대신 다음 한 번 기다리는 사이에 답을 적는다."""
    def sleep(_):
        id_ = (m.ASK / "want").read_text().split()[0]
        (m.OUT / "ack").write_text(extra + text.format(id=id_), encoding="utf-8")
    return sleep


def test_부탁은_한_줄로_적고_같은_id의_답만_받는다(ask):
    clock = iter(range(1000))
    assert ask.ask(sleep=reply(ask, "{id} ok\n", "0123456789abcdef fail 옛 답\n"), clock=lambda: next(clock)) == (True, "")
    assert re.fullmatch(r"[0-9a-f]{8,32} log erp\n", (ask.ASK / "want").read_text()) and not list(ask.ASK.glob(".want.*"))
    assert ask.ask(sleep=reply(ask, "{id} fail 잠금 시간 초과\n"), clock=lambda: next(clock)) == (False, "잠금 시간 초과")


def test_다른_id의_답뿐이거나_답이_없으면_시간이_지나_실패다(ask):
    t = [0.0]

    def tick(_):
        t[0] += 30
        (ask.OUT / "ack").write_text("deadbeefdeadbeef ok\n")
    ok, why = ask.ask(sleep=tick, clock=lambda: t[0])
    assert not ok and "답하지 않았습니다" in why and t[0] >= ask.WAIT_SEC


def test_로그_백업_말고는_부탁하지_않는다(ask):
    assert ask.main(["log", "--only", "pms"]) == 2 and ask.main(["full", "--only", "erp"]) == 2 and ask.main([]) == 2
    assert not (ask.ASK / "want").exists()


def test_업무_DB_로그인은_채우는_표_하나만_쓰고_백업_권한이_없다():
    sql = (Path(__file__).resolve().parents[1] / "sql" / "lab_db.sql").read_text(encoding="utf-8")
    grants = [ln for ln in sql.splitlines() if re.match(r"\s*GRANT", ln, re.I)]
    assert not re.search(r"ADD MEMBER lab_op", sql, re.I) and "db_datareader" not in sql and "db_owner" not in sql
    assert [g.split("--")[0].strip() for g in grants] == ["GRANT VIEW SERVER STATE TO lab_op;", "GRANT SELECT ON OBJECT::dbo.backupset TO lab_op;",
                                                          "GRANT INSERT, ALTER ON OBJECT::lab.bulk_in TO lab_op;"]
    assert "erp_hist" in sql and "DROP DATABASE erp_hist" in sql  # 옛 실습용 DB는 지운다


def test_로그_볼륨이_없거나_가득_차도_ERP는_멈추지_않는다(erp, svc, tmp_path):
    import erp_run

    conf, _ = erp
    e = erp_run.Erp(conf, svc.ERP_RUN, [sys.executable, "-c", "import time; print('시작'); time.sleep(30)"], logs=tmp_path / "없는 볼륨")
    try:
        e.tick()
        e.say("가득 차서 적지 못해도")  # OSError를 삼킨다
        assert e.child.poll() is None
    finally:
        e.stop()


def test_로그_볼륨이_정한_크기보다_크면_아무것도_쓰거나_지우지_않는다(lab, tmp_path, monkeypatch):
    (tmp_path / "app-2020-01-01.log").write_text("지우면 안 된다")
    big = type("U", (), {"total": 60 * 1024 ** 3, "used": 0, "free": 60 * 1024 ** 3})
    monkeypatch.setattr(lab.shutil, "disk_usage", lambda _p: big)
    assert not lab.volume_ok() and not lab.disk_bad()  # 파일이 14개 모자라도 손대지 않는다
    with pytest.raises(RuntimeError, match="쓰지 않습니다"):
        lab.make_files()
    lab.set_disk("")
    lab.set_disk("erpconf")
    with pytest.raises(RuntimeError, match="채우지 않습니다"):
        lab.set_disk("disklog")
    assert [p.name for p in tmp_path.iterdir()] == ["app-2020-01-01.log"] and (tmp_path / "app-2020-01-01.log").read_text() == "지우면 안 된다"


def test_채우는_글은_쓰는_때의_시각이다(lab):
    assert time.strftime("%Y-%m-%d %H:") in lab._block().decode()[:20] or time.strftime("%Y-%m-%d") in lab._block().decode()[:20]
