"""시연 서버의 감지 빈칸 메우기(AI 23 1절·3.3절): 로그 실행기(lab/logrun.py), compose 배선, 시연 허브 설정의 외부 업체 계정.

    cd plant/hub/backend; uv run pytest ../../showcase/tests/test_logrun.py
"""

from __future__ import annotations

import importlib.util
import re
import sys
import tomllib
from pathlib import Path

import pytest

SHOW = Path(__file__).resolve().parents[1]


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


logrun = load("logrun", SHOW / "lab" / "logrun.py")
make = load("make_hub_toml", SHOW / "tools" / "make_hub_toml.py")
PRINT = [sys.executable, "-c", "import sys; print('첫째 줄', flush=True); print('둘째 줄', file=sys.stderr, flush=True); print('셋째 줄', flush=True)"]


def test_글을_화면에_내면서_파일에도_적는다(tmp_path, capfd):
    assert logrun.run("pms", PRINT, logs=tmp_path) == 0
    assert capfd.readouterr().out.splitlines() == ["첫째 줄", "둘째 줄", "셋째 줄"]
    assert (tmp_path / "pms.log").read_text(encoding="utf-8").splitlines() == ["첫째 줄", "둘째 줄", "셋째 줄"]


def test_이미_있는_파일에는_덧붙인다(tmp_path):
    (tmp_path / "mes.log").write_text("앞의 글\n", encoding="utf-8")
    logrun.run("mes", PRINT, logs=tmp_path)
    assert (tmp_path / "mes.log").read_text(encoding="utf-8").splitlines()[:2] == ["앞의 글", "첫째 줄"]


def test_크기를_넘으면_새로_쓴다(tmp_path):
    p = tmp_path / "gw.log"
    p.write_text("가" * 100 + "\n", encoding="utf-8")
    logrun.run("gw", PRINT, logs=tmp_path, limit=50)  # 이미 50바이트를 넘었으므로 첫 줄에서 새로 쓰고, 그 뒤는 덧붙인다
    assert p.read_text(encoding="utf-8").splitlines() == ["첫째 줄", "둘째 줄", "셋째 줄"]


def test_적지_못해도_명령은_계속_돈다(tmp_path, capfd):
    code = "import sys; [print(i, flush=True) for i in range(3)]; sys.exit(7)"
    # 로그 폴더가 없다(볼륨이 없거나 가득 찬 것과 같다): 적기는 실패하지만 화면에는 계속 내고 종료 코드도 그대로 돌려준다
    assert logrun.run("pms", [sys.executable, "-c", code], logs=tmp_path / "없는_폴더") == 7
    assert capfd.readouterr().out.split() == ["0", "1", "2"]


def test_종료_코드를_그대로_돌려준다(tmp_path):
    assert logrun.run("x", [sys.executable, "-c", "raise SystemExit(3)"], logs=tmp_path) == 3


def test_인자가_틀리면_2(capsys):
    assert logrun.main(["pms"]) == 2
    assert logrun.main(["pms", "x", "echo"]) == 2


# ---- compose 배선 ----

COMPOSE = (SHOW / "docker-compose.yml").read_text(encoding="utf-8")


def block(name: str) -> str:
    return re.split(rf"^  {name}:\s*$", COMPOSE, flags=re.M)[1].split("\n\n  ", 1)[0]


@pytest.mark.parametrize("name,exe,port", [("pms", "pms/backend/.venv/bin/pms", "8200"), ("mes", "mes/backend/.venv/bin/mes", "8300"), ("gw", "gw/backend/.venv/bin/gw", "8400")])
def test_세_서버는_로그_실행기로_감싸고_로그_볼륨을_붙인다(name, exe, port):
    b = block(name)
    cmd = next(line for line in b.splitlines() if line.strip().startswith("command:"))
    assert f'"python3", "/app/plant/showcase/lab/logrun.py", "{name}", "--", "/app/plant/{exe}", "serve", "--host", "0.0.0.0", "--port", "{port}"]' in cmd
    assert "- applog:/var/log/plant-app" in b
    assert f"{name}/{name}-api=/var/log/plant-app/{name}.log" in COMPOSE


def test_일꾼은_감싸지_않는다():
    for name in ("pms-worker", "mes-worker", "gw-worker"):
        assert "logrun" not in block(name)


def test_node_exporter는_바깥_포트가_없고_판_번호가_고정이다():
    b = block("node-exporter")
    assert "ports:" not in b and "network_mode" not in b
    assert re.search(r"image: prom/node-exporter:v\d+\.\d+\.\d+@sha256:", b)
    assert "--path.rootfs=/host/root" in b and "/:/host/root:ro" in b and "/proc:/host/proc:ro" in b and "/sys:/host/sys:ro" in b
    # rslave는 호스트 /가 shared가 아니면(Docker Desktop) 컨테이너가 뜨지 않는다. 파일 시스템 지표를 끈 채라 빼도 잃는 것이 없다
    assert "rslave" not in b and "--collector.disable-defaults" in b and "--collector.filesystem" not in b
    assert "PLANTCOLLECT_HOSTS: showcase=http://node-exporter:9100/metrics" in COMPOSE


def test_수집기는_에이전트_셋의_생존을_본다():
    line = next(x for x in COMPOSE.splitlines() if x.strip().startswith("PLANTCOLLECT_SERVICES:"))
    for name, port in (("ops-morning", 9510), ("helpdesk", 9520), ("incident", 9530)):
        assert f"{name}=http://127.0.0.1:{port}/health" in line
        assert re.search(rf"^  {name}:\s*$", COMPOSE, flags=re.M) and "profiles" not in block(name)  # 늘 뜨는 서비스만 넣는다


def test_이름표에_에이전트가_있고_기본_목록은_그대로다():
    text = (SHOW.parent / "ops" / "collector" / "plantcollect" / "config.py").read_text(encoding="utf-8")
    assert '"ops-morning": "아침 점검 에이전트"' in text and '"incident": "경보 조사 에이전트"' in text
    default = re.search(r"DEFAULT_SERVICES = \((.*?)\)\n", text, flags=re.S).group(1)
    assert "9510" not in default and "9530" not in default


# ---- 시연 허브 설정의 외부 업체 계정 ----

HUB = (SHOW.parent / "hub" / "backend" / "hub.toml").read_text(encoding="utf-8")


def test_시연_설정에만_외부_업체_계정이_들어간다():
    assert tomllib.loads(make.build(HUB, "m", 600))["op"]["watch"]["remote_accounts"] == ["ext01"]
    assert "ext01" not in HUB  # 저장소 hub.toml은 건드리지 않는다


def test_이미_키가_있으면_바꾸고_없으면_더한다():
    base = "[op.watch]\nenabled = true\n\n[next]\nx = 1\n"
    added = tomllib.loads(make._remote_accounts(base, ("ext01",)))
    assert added["op"]["watch"] == {"enabled": True, "remote_accounts": ["ext01"]} and added["next"] == {"x": 1}
    base2 = "[op.watch]\nremote_accounts = []\nremote_gateway = \"remote\"\n"
    assert tomllib.loads(make._remote_accounts(base2, ("ext01",)))["op"]["watch"] == {"remote_accounts": ["ext01"], "remote_gateway": "remote"}

def test_시연_설정에만_변경_감시_서버가_들어가고_백업_무시는_비어_있다():
    watch = tomllib.loads(make.build(HUB, "m", 600))["op"]["watch"]
    assert watch["change_hosts"] == ["erp", "fw", "dns"] and watch["backup_ignore_dbs"] == []
    assert tomllib.loads(HUB)["op"]["watch"]["change_hosts"] == []  # 저장소 hub.toml의 기본은 꺼짐
    names = {x.partition("=")[0].partition("/")[0] for x in re.search(r"PLANTCOLLECT_REC_CONFIGS: (\S+)", (SHOW / "docker-compose.yml").read_text(encoding="utf-8"))[1].split(",")}
    assert set(watch["change_hosts"]) == names  # 수집기가 설정 파일을 보는 서버와 같다
    assert tomllib.loads(make._watch_list("[op.watch]\nenabled = true\n", "change_hosts", ("erp",)))["op"]["watch"] == {"enabled": True, "change_hosts": ["erp"]}


# ---- 경보 폭주의 공용 기반 설정(AI 25 1.3절) ----

DEPENDS = ["erp", "pms", "mes", "gw", "hub", "erp-db", "pms-db", "mes-db", "gw-db", "hub-db"]


def test_시연_설정에만_폭주_공용_기반이_들어간다():
    storm = tomllib.loads(make.build(HUB, "m", 600)).get("op", {}).get("storm", {})
    assert storm["depends"] == {"mssql": DEPENDS}
    assert not tomllib.loads(HUB).get("op", {}).get("storm", {}).get("depends")  # 저장소 hub.toml의 기본은 꺼짐(빈 표 또는 키 없음)
    assert make.build(HUB, "m", 600).count("[op.storm]") == 1  # 표가 있으면 새로 만들지 않는다


def test_폭주_설정은_키가_있으면_바꾸고_없으면_더하고_표가_없으면_만든다():
    want = {"mssql": ["erp", "pms"]}
    deps = {"mssql": ("erp", "pms")}
    for base in ("[op.storm]\ndepends = {}\n\n[next]\nx = 1\n", "[op.storm]\nother = 1\n\n[next]\nx = 1\n", "[op.watch]\nenabled = true\n"):
        got = tomllib.loads(make._storm_depends(base, deps))
        assert got["op"]["storm"]["depends"] == want
        assert got.get("next", {"x": 1}) == {"x": 1}
    assert tomllib.loads(make._storm_depends("[op.storm]\nother = 1\n", deps))["op"]["storm"]["other"] == 1


def test_폭주_공용_기반의_이름은_수집기_점검의_자산_이름과_같다():
    compose = (SHOW / "docker-compose.yml").read_text(encoding="utf-8")
    services = re.search(r"PLANTCOLLECT_SERVICES: (\S+)", compose)[1]
    names = {p.partition("=")[0] for p in services.split(",")}
    assert set(DEPENDS) <= names  # 웹 다섯과 DB 생존 확인 다섯은 수집기의 서비스 점검 이름(= 경보의 asset)이다
    assert "PLANTCOLLECT_MAIL_PROBE: smtp=127.0.0.1:1025,to=monitor-probe@garampower.example,api=http://127.0.0.1:8025" in compose
    assert set(make.STORM_DEPENDS["mssql"]) == set(DEPENDS)
