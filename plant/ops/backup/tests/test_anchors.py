"""앵커 쌓기(추가 전용, 중복 없음)와 어긋남 감지, IF-AI-23·21 서명."""
import json

import httpx
import pytest
from plant_common.integration import client as ifclient
from plant_common.integration import signing
from plant_common.integration.client import IfClient

from plantbackup import anchors as anc
from plantbackup import hubclient
from plantbackup.runner import anchors_run

A = [{"anchor_seq": i, "last_event_seq": i * 10, "hash": f"{i:064x}", "event_count": i * 10, "anchored_at": f"2027-01-18T0{i}:00:00"} for i in (1, 2, 3)]


def test_append_only_without_duplicates(cfg):
    n, c = anc.append(cfg.anchor_path, A[:2])
    assert (n, c) == (2, [])
    n, c = anc.append(cfg.anchor_path, A)  # 겹치게 다시 줘도
    assert (n, c) == (1, [])
    n, c = anc.append(cfg.anchor_path, A)
    assert (n, c) == (0, [])
    rows = anc.read_all(cfg.anchor_path)
    assert [r["anchor_seq"] for r in rows] == [1, 2, 3]
    assert anc.verify_file(cfg.anchor_path) == []
    # 해시 사슬로 이어진 줄이라 가운데를 고치거나 지우면 드러난다
    lines = cfg.anchor_path.read_text(encoding="utf-8").splitlines()
    cfg.anchor_path.write_text("\n".join([lines[0], lines[2]]) + "\n", encoding="utf-8")
    assert anc.verify_file(cfg.anchor_path)
    tampered = [json.loads(x) for x in lines]
    tampered[1]["hash"] = "f" * 64
    cfg.anchor_path.write_text("\n".join(json.dumps(x, ensure_ascii=False, sort_keys=True) for x in tampered) + "\n", encoding="utf-8")
    assert any("해시가 맞지 않습니다" in p for p in anc.verify_file(cfg.anchor_path))


def test_mismatch_with_hub_is_detected(cfg):
    anc.append(cfg.anchor_path, A)
    changed = [dict(A[1], hash="e" * 64)]  # 허브가 같은 순번에 다른 해시를 준다
    n, conflicts = anc.append(cfg.anchor_path, changed)
    assert n == 0 and conflicts and "다릅니다" in conflicts[0]
    assert [r["hash"] for r in anc.read_all(cfg.anchor_path)][1] == A[1]["hash"]  # 보관본은 그대로


def _hub(handler):
    ifclient.set_transport(httpx.MockTransport(handler))
    return IfClient(base_url="http://hub.test", account_id="backup-to-hub", sign_key=signing.derive_sign_key("k" * 32))


@pytest.fixture(autouse=True)
def _reset_transport():
    yield
    ifclient.set_transport(None)


def test_fetch_pages_and_daily_report(cfg):
    key = signing.derive_sign_key("k" * 32)
    seen = {"get": [], "post": []}

    def handler(req: httpx.Request) -> httpx.Response:
        # 보내는 서명(v2)이 받는 쪽 식으로 확인되어야 한다
        signing.verify(dict(req.headers), req.content if req.method != "GET" else b"", [key], method=req.method,
                       path=req.url.path, query=req.url.query)
        assert req.headers["X-IF-Account"] == "backup-to-hub"
        if req.method == "GET":
            after = int(req.url.params["after_seq"])
            seen["get"].append(after)
            page = [a for a in A if a["anchor_seq"] > after][:2]
            return httpx.Response(200, json={"as_of": "x", "after_seq": after, "anchors": page, "has_more": len(page) == 2 and page[-1]["anchor_seq"] < 3})
        seen["post"].append(json.loads(req.content))
        return httpx.Response(200, json={"processed": 1})

    client = _hub(handler)
    hubclient_client = client
    res, sr, payload = anchors_run(cfg, client=hubclient_client)
    assert res.fetched == 3 and res.added == 3 and seen["get"] == [0, 2]  # 쪽 단위로 이어서 가져온다
    assert payload["kind"] == "앵커" and payload["result"] == "성공" and [a["anchor_seq"] for a in payload["anchors"]] == [1, 2, 3]
    assert sr.sent == 1 and seen["post"][0]["run_id"].startswith("hub-anchor-")
    # 같은 날 다시 돌리면 쌓지도 않고(새 것 없음) 보고도 하루 한 번이다
    res2 = anc.fetch(cfg, client)
    assert res2.added == 0 and anc.read_all(cfg.anchor_path).__len__() == 3
    state_report = hubclient.send_outbox(cfg, client)
    assert state_report.sent == 0


def test_fetch_conflict_marks_report_failed_without_anchor_list(cfg):
    anc.append(cfg.anchor_path, A)
    bad = [dict(A[0], hash="d" * 64)]
    posted = []

    def handler(req):
        if req.method == "GET":
            return httpx.Response(200, json={"anchors": bad, "has_more": False})
        posted.append(json.loads(req.content))
        return httpx.Response(200, json={"processed": 1})

    res, sr, payload = anchors_run(cfg, client=_hub(handler), from_start=True, force_report=True)
    assert res.conflicts and payload["result"] == "실패" and "anchors" not in payload and "앵커 어긋남" in payload["message"]
    assert "anchors" not in posted[0]


def test_report_queue_signature_retry_and_dedupe(cfg):
    key = signing.derive_sign_key("k" * 32)
    calls = []
    state = {"fail": True}

    def handler(req):
        signing.verify(dict(req.headers), req.content, [key], method="POST", path=req.url.path, query=req.url.query)
        body = json.loads(req.content)
        calls.append(body["run_id"])
        if state["fail"]:
            return httpx.Response(503)
        return httpx.Response(200, json={"processed": 1})

    client = _hub(handler)
    payload = {"run_id": "erp-전체-1", "kind": "전체", "target": "erp", "result": "성공"}
    sr = hubclient.report(cfg, payload, client=client)
    assert sr.retry_later and (cfg.outbox_dir / "erp-전체-1.json").exists()  # 5xx는 대기열에 남는다
    state["fail"] = False
    sr = hubclient.send_outbox(cfg, client)
    assert sr.sent == 1 and not list(cfg.outbox_dir.glob("*.json")) and (cfg.sent_dir / "erp-전체-1.json").exists()
    assert calls == ["erp-전체-1", "erp-전체-1"]  # 같은 실행 ID로 다시 보낸다(허브가 중복을 건너뛴다)


def test_business_rejection_goes_dead(cfg):
    client = _hub(lambda req: httpx.Response(422, json={"code": "invalid"}))
    sr = hubclient.report(cfg, {"run_id": "x-1", "kind": "전체", "target": "erp", "result": "성공"}, client=client)
    assert sr.dead == 1 and (cfg.data_dir / "dead" / "x-1.json").exists() and not sr.retry_later


def test_key_is_stored_encrypted_not_raw(cfg):
    raw = "A" * 43
    hubclient.store_key(cfg, raw, "http://hub.test")
    text = cfg.key_path.read_text(encoding="utf-8")
    assert raw not in text and "key_enc" in text
    c = hubclient.load_client(cfg)
    assert c.sign_key == signing.derive_sign_key(raw)
