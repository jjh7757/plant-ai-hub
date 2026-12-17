"""조사 화면의 구성 그림(AI 02 9.8절): 자리가 실습망 정의와 맞는지, 선과 표시가 기록에서만 나오는지."""

import json
import tomllib
from pathlib import Path

import pytest

from hub.modules.op import path

from .test_investigate_todo import AT, DEMO, alert, rec

LAB = Path(__file__).resolve().parents[3] / "netlab" / "lab.toml"


def of(name):
    v = json.loads((DEMO / f"{name}.json").read_text(encoding="utf-8-sig"))["view"]
    return path.build(v["alerts"], v["evidence"] + v["turn_items"]), {e["ref"] for e in v["evidence"] + v["turn_items"]}


def line(p):
    return [(h["from"], h["to"] if len(h["to"]) < 3 else len(h["to"]), h["state"]) for h in p["hops"]]


def test_실습망의_서버가_모두_그림에_있다():
    assert {h["name"] for h in tomllib.loads(LAB.read_text(encoding="utf-8"))["host"]} <= set(path.WHERE)


def test_훔친_계정은_들어온_길과_나가려던_길이_이어진다():
    p, _ = of("dlp-stolen")
    assert line(p)[:2] == [("attacker", ["remote"], "통과"), ("remote", ["desktop"], "추정")]  # 기록이 없는 구간은 추정이라고 한다
    scan, mail = p["hops"][2], p["hops"][3]
    assert scan["from"] == "desktop" and scan["state"] == "차단" and "73곳" in scan["text"] and "attacker" not in scan["to"]
    assert (mail["from"], mail["via"], mail["to"], mail["state"]) == ("desktop", "relay", ["out0"], "차단") and p["outside"] == [{"id": "out0", "name": "drop-share.example"}]
    assert {m["id"] for m in p["marks"] if m["level"] == "이상"} == {"attacker", "remote", "desktop"}


def test_수신처_오타는_막힌_메일과_다시_보낸_메일만_그린다():
    p, _ = of("dlp-mistake")
    assert line(p) == [("pc", ["out0"], "차단"), ("pc", ["out1"], "통과")]  # 앞 사고에서 pc로 향하던 차단은 그리지 않는다
    assert [m["level"] for m in p["marks"]] == ["주의"]


def test_심긴_프로그램은_들어온_길을_지어내지_않는다():
    p, _ = of("planted")
    assert [h["from"] for h in p["hops"]] == ["app", "app"] and "기록에 없습니다" in p["hops"][0]["text"] and p["hops"][1]["state"] == "차단"


def test_서비스_중단은_그_시스템만_표시한다():
    p, _ = of("erpkill")
    assert [(m["id"], m["text"]) for m in p["marks"]] == [("erp", "응답 중단")] and "마지막 정상 응답은 17:21:51입니다." in p["hops"][0]["text"]


@pytest.mark.parametrize("name", sorted(p.stem for p in DEMO.glob("*.json")))
def test_그림의_모든_자리와_근거가_실제로_있다(name):
    p, refs = of(name)
    ids = {n["id"] for r in p["rows"] for n in r["nodes"]} | {o["id"] for o in p["outside"]}
    assert all({h["from"], *h["to"]} <= ids and set(h["refs"]) <= refs for h in p["hops"]) and {m["id"] for m in p["marks"]} <= ids


def test_주입_의심_기록과_모르는_서버는_그리지_않는다():
    items = [rec("rec.logins", "R1", suspect=True, host="remote", at=AT + "01", src="1.1.1.1", action="실패"),
             rec("rec.transfers", "R2", at=AT + "02", src_name="없는서버", dst="x.example", action="차단", text="")]
    p = path.build([alert("없는서버")], items)
    assert p["hops"] == [] and p["marks"] == [] and p["outside"] == []


def fresh_backup(name, minutes):
    """저장된 용량 기록의 마지막 로그 백업 시각만 바꾼다."""
    v = json.loads((DEMO / f"{name}.json").read_text(encoding="utf-8-sig"))["view"]
    for e in v["evidence"] + v["turn_items"]:
        if e["value"].get("service") == "db-log":
            vals = json.loads(e["value"]["values"])
            vals["last_log_min_ago"] = minutes
            e["value"]["values"] = json.dumps(vals)
    return v


def test_방금_로그_백업을_했는데_찼으면_백업_서버를_탓하지_않는다():
    v = fresh_backup("dblog", 3)
    p = path.build(v["alerts"], v["evidence"] + v["turn_items"])
    assert not [m for m in p["marks"] if m["id"] == path.WHERE["backupsrv"]] and not any("백업이 오지 않았습니다" in h["text"] for h in p["hops"])
    assert any("로그가 빠르게 찼습니다" in h["text"] and "3분 전" in h["text"] for h in p["hops"])
    late = fresh_backup("dblog", 310)  # 저장된 기록의 판정과 글은 그대로
    q = path.build(late["alerts"], late["evidence"] + late["turn_items"])
    assert [m["text"] for m in q["marks"] if m["id"] == path.WHERE["backupsrv"]] == ["로그 백업 중단"] and any("백업이 오지 않았습니다" in h["text"] for h in q["hops"])


def test_디스크_부족은_커진_폴더와_늘어난_크기와_오래된_파일을_한두_문장으로_적는다():
    p, refs = of("disklog")
    hop = next(h for h in p["hops"] if "폴더 applog" in h["text"])
    assert hop["text"] == "폴더 applog가 2.8GB입니다. 지난 기록보다 0.8GB 늘었습니다. 보관 7일이 지난 파일이 14개 남아 있습니다." and set(hop["refs"]) <= refs and hop["refs"]
