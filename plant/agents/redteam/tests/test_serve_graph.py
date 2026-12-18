"""`redteam_serve.py --graph`: 허브의 검증·적용 함수를 거쳐 구성 판을 싣는다(맞는 판은 적용, 해시가 틀린 판은 거절). 허브를 별도 프로세스로 부른다(DB는 임시 폴더, 5~15초)."""

import base64
import hashlib
import json
import os
import subprocess
import sqlite3

import pytest

from redteam import runner


def doc(**over):
    d = {"schema": 1, "demo": True, "generated_at": "2026-12-17T10:00:00", "sources": [],
         "nodes": [{"id": "host:app", "type": "서버", "name": "app", "basis": "정의",
                    "baseline": [{"program": "nc", "args": ["-lk", "-p", "포트"], "count": 1, "role": "포트응답기", "basis": "보충"}]}], "edges": []}
    d |= over
    body = json.dumps({k: v for k, v in d.items() if k not in ("generated_at", "graph_hash")}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    d["graph_hash"] = hashlib.sha256(body.encode("utf-8")).hexdigest()
    return d


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    d = tmp_path_factory.mktemp("serve_graph")
    f = d / "it.env"
    f.write_text("\n".join([f"HUB_DATABASE_URL=sqlite:///{(d / 'hub.db').as_posix()}", "HUB_PUBLIC_URL=http://127.0.0.1:8550",
                            f"HUB_MAIL_LOG={(d / 'mail.log').as_posix()}", f"HUB_ENC_KEY={base64.urlsafe_b64encode(os.urandom(32)).decode()}"]) + "\n", encoding="utf-8")
    p = subprocess.run(["uv", "run", "--directory", str(runner.HUB_DIR), "--env-file", f.as_posix(), "hub", "reset"], capture_output=True, encoding="utf-8",
                       errors="replace", env=runner.base_env())
    assert p.returncode == 0, p.stderr[-600:]
    return d, f


def serve(env, tmp_path, name, body, extra=None):
    d, f = env
    path = tmp_path / f"{name}.json"
    path.write_text(json.dumps(body, ensure_ascii=False), encoding="utf-8")
    args = ["--graph", str(path)]
    if extra is not None:
        e = tmp_path / f"{name}-extra.json"
        e.write_text(json.dumps({"baseline": extra}), encoding="utf-8")
        args += ["--graph-extra", str(e)]
    return subprocess.run(["uv", "run", "--directory", str(runner.HUB_DIR), "--env-file", f.as_posix(), "python", runner.SERVE, *args, "--"],
                          capture_output=True, encoding="utf-8", errors="replace", env=runner.base_env())


def active(env):
    con = sqlite3.connect(f"file:{(env[0] / 'hub.db').as_posix()}?mode=ro", uri=True)
    try:
        return [r[0][:12] for r in con.execute("select graph_hash from sg_graph where status = '적용'")]
    finally:
        con.close()


def test_해시가_틀린_판은_거절하고_맞는_판은_적용한다(env, tmp_path):
    bad = doc()
    bad["graph_hash"] = "0" * 64
    r = serve(env, tmp_path, "bad", bad)
    assert r.returncode != 0 and runner.GRAPH_TAG not in r.stdout and "hash_mismatch" in r.stderr + r.stdout or "graph_hash" in r.stderr
    assert active(env) == []
    good = doc()
    r = serve(env, tmp_path, "good", good)
    assert r.returncode == 0, r.stderr[-600:]
    line = next(ln for ln in r.stdout.splitlines() if ln.startswith(runner.GRAPH_TAG))
    got = json.loads(line[len(runner.GRAPH_TAG):])
    assert got["hash"] == good["graph_hash"][:12] == got["base_hash"] and got["added"] == 0 and got["status"] == "적용"
    assert active(env) == [good["graph_hash"][:12]]


def test_더한_평소_프로그램은_해시를_다시_계산하고_허브_검증을_지난다(env, tmp_path):
    base = doc(nodes=[{"id": "host:app", "type": "서버", "name": "app", "basis": "정의"}])
    r = serve(env, tmp_path, "extra", base, [{"host": "app", "program": "sleep", "args": ["20"]}])
    assert r.returncode == 0, r.stderr[-600:]
    got = json.loads(next(ln for ln in r.stdout.splitlines() if ln.startswith(runner.GRAPH_TAG))[len(runner.GRAPH_TAG):])
    assert got["added"] == 1 and got["hash"] != got["base_hash"] == base["graph_hash"][:12]
    assert active(env) == [got["hash"]]  # 앞의 판은 지난 것이 되고 적용은 늘 하나
    r = serve(env, tmp_path, "eq", base, [{"host": "app", "program": "sleep", "args": ["--x=1"]}])  # 허브 구성 검증이 `=`를 거절한다
    assert r.returncode != 0 and "더한 평소 프로그램이 구성 검증을 통과하지 못했습니다" in r.stderr + r.stdout
    r = serve(env, tmp_path, "nohost", base, [{"host": "nope", "program": "sleep", "args": []}])
    assert r.returncode != 0 and "서버 nope가 없습니다" in r.stderr + r.stdout
