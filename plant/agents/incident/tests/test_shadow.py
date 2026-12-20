"""그림자 기록(AI 27 3절): `INCIDENT_SHADOW`가 있을 때만 규칙만 쓴 기록을 파일로 남기고, 올리는 기록은 어느 쪽이든 같다."""

import json

from incident import run as run_mod

from .test_incident import alert
from .test_investigate_loop import PMS, SCAN9, InvHub, concludes, go

DISK = [alert(1, "disk:data", asset="data")]  # 규칙이 판단을 미루는 용량 경보(조사 필요, 용량 기록을 조회한다)


def shadow_files(folder):
    return sorted(folder.glob("*.json")) if folder.exists() else []


def test_스위치가_꺼져_있으면_파일도_추가_조회도_없다(tmp_path, monkeypatch):
    monkeypatch.delenv(run_mod.SHADOW_ENV, raising=False)
    hub = InvHub(PMS, [concludes()])
    go(hub)
    assert not list(tmp_path.iterdir())
    assert hub.n("investigations") == 1 and hub.posted["model_note"]


def test_켜면_파일이_생기고_올리는_기록은_꺼졌을_때와_같다(tmp_path, monkeypatch):
    monkeypatch.delenv(run_mod.SHADOW_ENV, raising=False)
    off = InvHub(PMS, [concludes()])
    go(off)
    monkeypatch.setenv(run_mod.SHADOW_ENV, str(tmp_path / "sh"))
    on = InvHub(PMS, [concludes()])
    go(on)
    assert on.posted == off.posted
    [f] = shadow_files(tmp_path / "sh")
    rec = json.loads(f.read_text(encoding="utf-8"))
    assert f.name == "a1.json" and rec["run_id"] == "a1" and rec["needed"] is True and rec["model_ran"] is True
    titles = [s["title"] for s in rec["sections"]]
    assert titles[0].startswith("pms") and "원인 후보" in titles and not any(t.startswith("[모델 의견] 조사 과정") or t.startswith("[모델 의견] 원인") for t in titles)
    assert rec["sections"][-1] == {"title": "[모델 의견]", "lines": ["모델 요약을 생략했습니다(측정: 규칙만)."]}  # 요약 호출은 하지 않는다
    assert on.n("converse") == 0
    assert rec["top"] == {"name": "해당 서비스만 중단", "likelihood": "높음"}
    assert rec["causes"][0]["name"] == "해당 서비스만 중단" and len(rec["evidence"]) <= 200
    # M 기록의 첫 원인은 모델 결론, R은 규칙의 첫 원인이다
    assert on.posted["causes"][0]["name"] != rec["causes"][0]["name"]


def test_조사가_필요_없는_사고에서는_R과_올리는_기록이_같다(tmp_path, monkeypatch):
    monkeypatch.setenv(run_mod.SHADOW_ENV, str(tmp_path))
    hub = InvHub(SCAN9, [])
    go(hub)
    rec = json.loads(shadow_files(tmp_path)[0].read_text(encoding="utf-8"))
    assert rec["needed"] is False and rec["model_ran"] is False
    assert rec["sections"][:-1] == hub.posted["sections"][:-1]  # 요약 구역만 다르다
    assert rec["sections"][-1]["lines"] == ["모델 요약을 생략했습니다(측정: 규칙만)."] and hub.posted["sections"][-1]["title"].startswith("[모델 의견] 요약")
    assert rec["evidence"] == hub.posted["refs"] and rec["causes"] == hub.posted["causes"]
    assert rec["top"]["name"] == "점검 도구 실행"


def test_그림자_조회는_모델_조사_뒤_업로드_앞에서_일어난다(tmp_path, monkeypatch):
    monkeypatch.delenv(run_mod.SHADOW_ENV, raising=False)
    off = InvHub(DISK, [concludes(evidence=[{"ref": "RS1", "says": "x"}])])
    go(off)
    monkeypatch.setenv(run_mod.SHADOW_ENV, str(tmp_path))
    on = InvHub(DISK, [concludes(evidence=[{"ref": "RS1", "says": "x"}])])
    go(on)
    names = [k for k, _ in on.calls]
    assert on.n("rec.space") == off.n("rec.space") + 1  # 모델이 끝난 기록은 용량 조회를 하지 않으므로 그림자가 새로 조회한다
    first_space = names.index("rec.space")
    assert names.index("investigate") < first_space < names.index("investigations")
    assert on.posted == off.posted  # 조회가 늘어도 올리는 기록은 같다


def test_조사가_끝나지_않았으면_이미_한_조회를_다시_하지_않는다(tmp_path, monkeypatch):
    monkeypatch.setenv(run_mod.SHADOW_ENV, str(tmp_path))
    hub = InvHub(DISK, [(503, {"code": "investigate_disabled", "message": "x", "fallback": True})])
    go(hub)
    assert hub.n("rec.space") == 1  # 본 흐름의 else 가지가 이미 조회했다
    rec = json.loads(shadow_files(tmp_path)[0].read_text(encoding="utf-8"))
    assert not any("끝내지 못했습니다" in x for s in rec["sections"] for x in s["lines"])  # 단계별 조사의 안내 줄은 R에 넣지 않는다


def test_그림자를_쓰지_못해도_본_조사는_올라간다(tmp_path, monkeypatch):
    blocker = tmp_path / "file"
    blocker.write_text("x", encoding="utf-8")
    monkeypatch.setenv(run_mod.SHADOW_ENV, str(blocker / "sub"))  # 폴더를 만들 수 없는 자리
    hub = InvHub(PMS, [concludes()])
    out = go(hub)
    assert hub.n("investigations") == 1 and out.inv_seq == 1
