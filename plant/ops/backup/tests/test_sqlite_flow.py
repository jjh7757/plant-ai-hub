"""sqlite 엔진의 전 절차: 백업(백업 API) → 목록 → 복구 시험 ⓪~⑦ → 보고 본문."""
import json
import sqlite3

from plantbackup import anchors as anc
from plantbackup import files as filesmod
from plantbackup import sqlite_engine as eng
from plantbackup.runner import backup_payload, restore_payload
from plantbackup.store import list_manifests, read_manifest
from plantbackup.util import manifest_hash, sha256_file

from .conftest import make_erp, make_hub


def test_backup_manifest_and_restore_test(cfg, tmp_path):
    make_erp(cfg.sqlite["erp"], rows=4)
    m = eng.backup(cfg, "erp", "전체")
    assert m["result"] == "성공" and m["rows"]["hr_emp"] == 4 and m["encrypted"] is False
    f = m["files"][0]
    assert f["sha256"] == sha256_file(cfg.target_dir("erp") / f["name"]) and f["size"] > 0
    assert manifest_hash(m) == m["manifest_hash"]  # 목록 해시는 목록(해시 칸 제외)의 정규 JSON 해시
    r = eng.restore_test(cfg, "erp")
    assert r["result"] == "성공", r["message"]
    assert r["checks"]["checkdb"] == "통과" and r["checks"]["row_compare"] == "통과" and r["checks"]["verifyonly"] == "통과"
    assert r["checks"]["encrypted"] == "안함"  # sqlite는 암호화하지 않는다
    assert r["rto_sec"] is not None and any(s.startswith("⑦") for s in r["steps"])
    # 보고 본문은 허브가 받는 모양(IF-AI-21)
    p = backup_payload(m)
    assert p["kind"] == "전체" and p["target"] == "erp" and p["location"] == "로컬" and p["manifest_hash"] == m["manifest_hash"]
    q = restore_payload(r)
    assert q["kind"] == "복구시험" and q["rto_sec"] == r["rto_sec"] and set(q["checks"]) <= {"checksum", "verifyonly", "checkdb", "row_compare", "sample_files", "encrypted"}


def test_changed_manifest_is_detected(cfg):
    make_erp(cfg.sqlite["erp"])
    m = eng.backup(cfg, "erp", "전체")
    path = cfg.manifest_dir / f"{m['run_id']}.json"
    body = json.loads(path.read_text(encoding="utf-8"))
    body["rows"]["hr_emp"] = 999
    path.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    try:
        read_manifest(path)
        raise AssertionError("목록이 바뀐 것을 잡지 못했다")
    except ValueError as e:
        assert "목록 해시" in str(e)


def test_corrupted_copy_fails_restore_test(cfg):
    make_erp(cfg.sqlite["erp"])
    m = eng.backup(cfg, "erp", "전체")
    (cfg.target_dir("erp") / m["files"][0]["name"]).write_bytes("깨진 사본".encode("utf-8"))
    r = eng.restore_test(cfg, "erp")
    assert r["result"] == "실패" and "해시 불일치" in r["message"]


def test_row_count_mismatch_fails(cfg):
    make_erp(cfg.sqlite["erp"], rows=50)
    m = eng.backup(cfg, "erp", "전체")
    # 목록의 행 수를 어긋나게 고치고 목록 해시를 다시 맞춘다(목록 변조는 별도 시험): 복원본과 달라야 실패한다
    body = json.loads((cfg.manifest_dir / f"{m['run_id']}.json").read_text(encoding="utf-8"))
    body["rows"]["hr_emp"] = 500
    body["manifest_hash"] = manifest_hash(body)
    (cfg.manifest_dir / f"{m['run_id']}.json").write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    r = eng.restore_test(cfg, "erp")
    assert r["result"] == "실패" and r["checks"]["row_compare"] == "실패"


def test_non_full_not_supported(cfg):
    make_erp(cfg.sqlite["erp"])
    m = eng.backup(cfg, "erp", "로그")
    assert m["result"] == "실패" and "전체 사본만" in m["message"]


def test_attach_hash_skip_and_sample(cfg):
    a = filesmod.backup_files(cfg, "erp")
    assert a["result"] == "성공" and a["copied"] == 6 and a["skipped"] == 0
    b = filesmod.backup_files(cfg, "erp")
    assert b["copied"] == 0 and b["skipped"] == 6  # 같은 해시는 다시 복사하지 않는다
    src = next(iter(__import__("pathlib").Path(cfg.attach["erp"]).glob("f0.txt")))
    src.write_text("바뀐 내용", encoding="utf-8")
    c = filesmod.backup_files(cfg, "erp")
    assert c["copied"] == 1 and c["skipped"] == 5
    assert {f["path"] for f in c["files"]} == {"f0.txt", "f1.txt", "f2.txt", "f3.txt", "f4.txt", "sub/g.bin"}
    # 복구 시험 ⑤: DB의 첨부 행이 가리키는 파일이 사본에 있어야 한다
    hashes = [f["sha256"] for f in c["files"][:3]]
    make_erp(cfg.sqlite["erp"], attach_hashes=hashes)
    eng.backup(cfg, "erp", "전체")
    r = eng.restore_test(cfg, "erp")
    assert r["result"] == "성공" and r["checks"]["sample_files"] == "통과", r["message"]
    # 사본이 변조되면 표본 검사가 실패한다
    (cfg.files_dir / "erp" / "sub" / "g.bin").write_bytes(b"x")
    r2 = eng.restore_test(cfg, "erp")
    assert r2["checks"]["sample_files"] == "실패" and r2["result"] == "실패"


def test_attach_db_link_missing_is_failure_unless_relaxed(cfg):
    filesmod.backup_files(cfg, "erp")
    make_erp(cfg.sqlite["erp"], attach_hashes=["0" * 64])
    eng.backup(cfg, "erp", "전체")
    assert eng.restore_test(cfg, "erp")["checks"]["sample_files"] == "실패"
    cfg.attach_link_strict = False
    assert eng.restore_test(cfg, "erp")["checks"]["sample_files"] == "통과"


def test_hub_chain_against_anchors_and_tamper(cfg):
    anchors = make_hub(cfg.sqlite["hub"], n=6)
    anc.append(cfg.anchor_path, anchors)
    eng.backup(cfg, "hub", "전체")
    r = eng.restore_test(cfg, "hub")
    assert r["result"] == "성공", r["message"]
    assert any(s.startswith("⑥") and "앵커 2개 대조" in s for s in r["steps"])
    # 허브 DB의 사건을 고친 뒤의 백업은 복구 시험 ⑥이 잡는다
    c = sqlite3.connect(cfg.sqlite["hub"])
    c.execute("UPDATE au_event SET detail = '{}' WHERE seq = 2")
    c.commit()
    c.close()
    eng.backup(cfg, "hub", "전체")
    r2 = eng.restore_test(cfg, "hub")
    assert r2["result"] == "실패" and "줄 해시가 맞지 않습니다" in r2["message"]


def test_hub_chain_recomputed_is_caught_by_anchor(cfg):
    """사슬을 통째로 다시 계산해(줄 해시까지 맞춰) 고쳐도 백업 구역의 앵커 사본과 해시가 달라 드러난다."""
    import hashlib

    from plantbackup.checks import GENESIS, event_hash
    anchors = make_hub(cfg.sqlite["hub"], n=6)
    anc.append(cfg.anchor_path, anchors)
    c = sqlite3.connect(cfg.sqlite["hub"])
    c.row_factory = sqlite3.Row
    rows = [dict(r) for r in c.execute("SELECT * FROM au_event ORDER BY seq")]
    prev = GENESIS
    for r in rows:
        if r["seq"] == 2:
            r["detail"] = '{"n":"위조"}'
        r["prev_hash"] = prev
        r["row_hash"] = event_hash(prev, r)
        c.execute("UPDATE au_event SET detail=?, prev_hash=?, row_hash=? WHERE seq=?", (r["detail"], r["prev_hash"], r["row_hash"], r["seq"]))
        prev = r["row_hash"]
    c.commit()
    c.close()
    eng.backup(cfg, "hub", "전체")
    r = eng.restore_test(cfg, "hub")
    assert r["result"] == "실패" and "앵커" in r["message"] and "사슬을 다시 계산" in r["message"]
