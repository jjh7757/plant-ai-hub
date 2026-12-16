"""시연 서버의 실습 자리(lab/lab.py). DB와 컨테이너 없이 폴더와 다시 채우는 때만 본다.

    cd plant/hub/backend; uv run pytest ../../showcase/tests
"""

from __future__ import annotations

import importlib
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lab"))


@pytest.fixture()
def lab(tmp_path, monkeypatch):
    monkeypatch.setenv("LAB_LOG_DIR", str(tmp_path))
    return importlib.reload(importlib.import_module("lab"))


def test_파일은_보관_기간이_지난_열네_개와_오늘_것_하나(lab, tmp_path):
    monkey = lab
    monkey.OLD_SIZE, monkey.TODAY_SIZE = 1000, 5000  # 윈도우는 구멍 파일을 만들지 않을 수 있어 작게 본다
    now = time.time()
    lab.make_files(now)
    assert lab.old_files(now) == 14 and len(list(tmp_path.glob("*.log"))) == 15
    for p in tmp_path.glob("*.log"):
        if p.stat().st_mtime < now - lab.KEEP_DAYS * 86400:
            p.unlink()
    assert lab.old_files(now) == 0
    lab.make_files(now)
    assert lab.old_files(now) == 14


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
    k = svc.Keeper("erp", lambda: (made.append(Child()), made[-1])[1])
    assert not k.tick()  # 부탁이 없다
    assert not svc.ask("erp", True, wait_sec=0) and k.tick() and not k.tick() and len(made) == 1
    made[0].alive = False  # 설정이 틀려 스스로 죽은 것은 살리지 않는다
    assert not k.tick() and len(made) == 1
    svc.ask("erp", True, wait_sec=0)
    assert k.tick() and len(made) == 2 and int((svc.ACK / "erp.ack").read_text()) == k.seen
    svc.ask("erp", False, wait_sec=0)
    assert k.tick() and not made[1].alive and k.child is None


def test_문제에_맞게_ERP를_멈춘다(svc, lab, monkeypatch):
    asked = []
    monkeypatch.setattr(svc, "ask", lambda name, run: asked.append((name, run)) or True)
    lab.break_erp("erpconf")
    assert svc.read_env((svc.CONF / "erp.env").read_text(encoding="utf-8"))["ERP_ENV"] == "prod" and "ERP_ENV" not in (svc.CONF / "erp.env.good").read_text(encoding="utf-8")
    lab.break_erp("")  # 프로세스만 죽은 사고: 설정은 정상이라 다시 시작하면 산다
    assert (svc.CONF / "erp.env").read_text(encoding="utf-8") == (svc.CONF / "erp.env.good").read_text(encoding="utf-8") and asked == [("erp", True), ("erp", False)]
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
