"""조건 E(업무 질의 하이브리드 RAG, 설계 AI 37) 시험. 가짜 임베딩·가짜 클라이언트만 쓴다. 실제 API·임베딩 서버는 부르지 않는다."""

from __future__ import annotations

import hashlib
import json
import math
import sys
from pathlib import Path

import pytest

BIZQ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BIZQ))
sys.path.insert(0, str(BIZQ / "relay5"))
sys.path.append(str(BIZQ / "relay4"))
sys.path.append(str(BIZQ / "relay3"))

import chunks as chunks_mod  # noqa: E402
import collect_m5e  # noqa: E402
import eval_retrieval  # noqa: E402
import freeze_m5e  # noqa: E402
import retrieve  # noqa: E402
import rule_map  # noqa: E402
import run_m4  # noqa: E402
import run_m5e  # noqa: E402
from run_m4 import FakeClient  # noqa: E402

HAS_DB = (BIZQ / "db" / "erp.db").is_file()
needs_db = pytest.mark.skipif(not HAS_DB, reason="시드 DB가 없음(build_db.py)")
INDEX_MD = Path("C:/Users/jjh7757/AppData/Local/Temp/claude/s/227252159786/scratchpad/bizq-author35/rules/index.md")
DIM = 64


def fake_embed(texts: list[str]) -> list[list[float]]:
    """낱말을 해시해 64차원에 더하는 가짜 임베딩(접두어 `query: `/`passage: `는 낱말로 세지 않는다)."""
    out = []
    for t in texts:
        v = [0.0] * DIM
        for tok in retrieve.tokenize(t.split(": ", 1)[1] if t.startswith(("query: ", "passage: ")) else t):
            v[int(hashlib.md5(tok.encode()).hexdigest(), 16) % DIM] += 1.0
        out.append(retrieve.normalize(v))
    return out


def fake_vectors(chunks):
    return {c["id"]: v for c, v in zip(chunks, fake_embed(["passage: " + c["text"] for c in chunks]))}


def mini_chunks():
    return [{"id": f"c{i}", "kind": "def", "owner": f"o{i}", "text": t} for i, t in enumerate(
        ["용접부 검사대기 상태", "발주 품목 납기 지연", "직원 부서 소속", "검사 요구 대기 보류", "로트 히트 밀시트"])]


# ───────────── 조각 ─────────────

def test_chunks_file_matches_build_and_limits():
    built = chunks_mod.build()
    on_disk = retrieve.load_chunks()
    assert built == on_disk
    ids = [c["id"] for c in built]
    assert len(ids) == len(set(ids))
    kinds = {k: sum(1 for c in built if c["kind"] == k) for k in ("def", "class_summary", "class_props")}
    assert kinds["def"] == 20 and kinds["class_summary"] >= 33 and kinds["class_props"] >= 33
    assert all(len(c["text"]) <= chunks_mod.LIMIT for c in built)
    assert all(c["owner"] and c["text"].strip() for c in built)


def test_def_chunk_has_code_names_and_props_have_class_header():
    by = {c["id"]: c for c in retrieve.load_chunks()}
    assert "코드:" in by["def:AwaitingInspectionWeldJoint"]["text"] or "(=" in by["def:AwaitingInspectionWeldJoint"]["text"]
    p = by["cls:WeldJoint:props1"]["text"]
    assert p.startswith("### ") and "(`WeldJoint`)" in p and "테이블: " in p and "mes.wd_joint" in p


# ───────────── 글자·뜻·RRF ─────────────

def test_bm25_ranks_matching_chunk_first_and_tokenizer():
    r = retrieve.Retriever(mini_chunks(), mode="text")
    assert r.search("검사대기 용접부", 3)[0]["id"] == "c0"
    assert r.search("발주 납기", 3)[0]["id"] == "c1"
    t = retrieve.tokenize("wd_joint 용접부 4504004")
    assert "wd_joint" in t and "wd" in t and "joint" in t and "용접부" in t and "용접" in t and "접부" in t and "4504004" in t
    assert r.search("zzzz없는낱말", 3) == []


def test_text_mode_needs_no_server_or_vectors():
    r = retrieve.make_retriever("text")  # 파일의 조각만 읽는다
    assert r.search("불합격 용접부", 5)


def test_vector_uses_cosine_and_prefixes():
    ch = mini_chunks()
    seen: list[str] = []

    def spy(texts):
        seen.extend(texts)
        return fake_embed(texts)

    vecs = {c["id"]: v for c, v in zip(ch, fake_embed([retrieve.passage_text(c) for c in ch]))}
    r = retrieve.Retriever(ch, vecs, retrieve.make_query_embedder(embed_fn=spy), "vector")
    top = r.search("발주 품목 납기", 2)
    assert top[0]["id"] == "c1" and top[0]["score"] >= top[1]["score"]
    assert seen == ["query: 발주 품목 납기"]
    assert retrieve.passage_text(ch[0]).startswith("passage: ")


def test_rrf_scores_and_w_vec_changes_order():
    ch = mini_chunks()
    # 글자 순위와 뜻 순위를 직접 지정한 가짜 검색기
    class R(retrieve.Retriever):
        def __init__(self, w):
            super().__init__(ch, {c["id"]: [0.0] for c in ch}, lambda q: [0.0], "hybrid", w_vec=w)
            self.bm25 = type("B", (), {"search": staticmethod(lambda q, k: [{"id": "c0", "score": 3.0}, {"id": "c1", "score": 2.0}])})()

        def vector_search(self, q, k):
            return [{"id": "c1", "score": 0.9}, {"id": "c2", "score": 0.8}, {"id": "c0", "score": 0.1}]

    a = R(1.0).search("q", 5)
    sc = {x["id"]: x["score"] for x in a}
    assert sc["c0"] == pytest.approx(1 / 61 + 1 / 63, abs=1e-6)
    assert sc["c1"] == pytest.approx(1 / 62 + 1 / 61, abs=1e-6)
    assert sc["c2"] == pytest.approx(1 / 62, abs=1e-6)
    assert [x["id"] for x in a][:3] == ["c1", "c0", "c2"]
    b = R(0.1).search("q", 5)
    assert [x["id"] for x in b][0] == "c0"  # 뜻 쪽 가중치를 낮추면 글자 1위가 앞선다
    c = R(2.0).search("q", 5)
    assert [x["id"] for x in c][:3] == ["c1", "c0", "c2"] and c[2]["score"] == pytest.approx(2 / 62, abs=1e-6)  # 뜻 쪽 점수에 w_vec가 곱해진다


def test_hybrid_needs_vectors():
    with pytest.raises(ValueError):
        retrieve.Retriever(mini_chunks(), mode="hybrid")
    with pytest.raises(ValueError):
        retrieve.Retriever(mini_chunks(), mode="nope")


# ───────────── 벡터 파일·서버 ─────────────

def test_check_url_loopback_only():
    assert retrieve.check_url("http://127.0.0.1:8620/v1") == "http://127.0.0.1:8620/v1"
    for bad in ("http://localhost:8620/v1", "http://10.0.0.5:8620/v1", "http://8.8.8.8/v1", "ftp://127.0.0.1/v1", "http://example.com/v1"):
        with pytest.raises(retrieve.VectorError):
            retrieve.check_url(bad)
    with pytest.raises(retrieve.VectorError):
        retrieve.embed_texts("http://10.0.0.5:8620/v1", ["x"])  # 연결 시도 전에 거절


def test_build_load_vectors_and_hash(tmp_path):
    cp = tmp_path / "chunks.json"
    ch = mini_chunks()
    cp.write_text(json.dumps({"chunks": ch}, ensure_ascii=False), encoding="utf-8")
    vj, vb = tmp_path / "v.json", tmp_path / "v.bin"
    meta = retrieve.build_vectors(ch, fake_embed, cp, vj, vb)
    assert meta["dim"] == DIM and meta["ids"] == [c["id"] for c in ch]
    vecs = retrieve.load_vectors(ch, cp, vj, vb)
    assert len(vecs) == 5 and len(vecs["c0"]) == DIM
    assert vecs["c0"] == pytest.approx(fake_embed(["passage: " + ch[0]["text"]])[0], abs=1e-6)
    cp.write_text(json.dumps({"chunks": ch + [{"id": "x", "kind": "def", "owner": "x", "text": "t"}]}), encoding="utf-8")
    with pytest.raises(retrieve.VectorError, match="해시"):
        retrieve.load_vectors(ch, cp, vj, vb)


def test_embed_command_stops_without_server_and_writes_nothing(tmp_path):
    def down(texts):
        raise retrieve.VectorError("임베딩 서버 오류(가짜): 연결 거절")

    vj, vb = tmp_path / "v.json", tmp_path / "v.bin"
    with pytest.raises(retrieve.VectorError):
        retrieve.build_vectors(mini_chunks(), down, BIZQ / "relay5" / "chunks.json", vj, vb)
    assert not vj.exists() and not vb.exists()
    with pytest.raises(retrieve.VectorError, match="파일이 없다"):
        retrieve.load_vectors(mini_chunks(), BIZQ / "relay5" / "chunks.json", vj, vb)


# ───────────── 정답 조각 대응표 ─────────────

def test_rule_map_file_matches_derivation_and_has_chunks():
    derived = rule_map.with_chunks(rule_map.derive(), retrieve.load_chunks())
    assert rule_map.load() == derived
    assert sorted(derived) == [f"R{i:02d}" for i in range(1, 82)]
    assert sum(1 for v in derived.values() if v["kind"] == "def") == 20
    assert all(v["chunk_ids"] for v in derived.values())
    by = {c["id"]: c for c in retrieve.load_chunks()}
    for r, v in derived.items():
        assert all(by[i]["owner"] == v["owner"] for i in v["chunk_ids"]), r


@pytest.mark.skipif(not INDEX_MD.is_file(), reason="35번 근거 발췌(rules/index.md)가 없음")
def test_rule_map_matches_35_evidence_index_for_all_81():
    idx = rule_map.parse_index(INDEX_MD.read_text(encoding="utf-8"))
    mine = rule_map.load()
    assert len(idx) == 81 and len(mine) == 81
    bad = [r for r in mine if set(mine[r]["evidence"]) != idx[r]]
    assert bad == []


def test_questions_rules_all_mapped_and_targets_found():
    rules = rule_map.load()
    for split in ("m3", "m4"):
        qs = eval_retrieval.load_targets(split)
        assert len(qs) == 16 and all(q["rule"] in rules for q in qs)


# ───────────── 검색 평가 ─────────────

def test_choose_rule_prefers_hits_then_small_k_then_w1():
    g = [{"k": k, "w_vec": w, "hits": 5, "hit_at_k": 0.3, "mrr": 0.1} for k in (4, 6, 8) for w in (0.5, 1.0, 2.0)]
    assert eval_retrieval.choose(g) == {"k": 4, "w_vec": 1.0, "hits": 5, "hit_at_k": 0.3, "mrr": 0.1}
    g[5]["hits"] = 6  # k=6, w=2
    assert (eval_retrieval.choose(g)["k"], eval_retrieval.choose(g)["w_vec"]) == (6, 2.0)
    g[8]["hits"] = 6  # k=8 도 6이면 작은 k
    assert eval_retrieval.choose(g)["k"] == 6


def test_evaluate_hit_and_mrr():
    ch = mini_chunks()
    r = retrieve.Retriever(ch, mode="text")
    rules = {"R1": {"kind": "def", "owner": "o1", "chunk_ids": ["c1"]}, "R2": {"kind": "def", "owner": "o2", "chunk_ids": ["c2"]}}
    qs = [{"id": "a", "question": "발주 품목 납기", "rule": "R1"}, {"id": "b", "question": "발주 품목 납기", "rule": "R2"}]
    res = eval_retrieval.evaluate(r, qs, rules, 1)
    assert res["hits"] == 1 and res["per_question"][0]["first_rank"] == 1 and res["per_question"][1]["first_rank"] is None
    assert res["mrr"] == pytest.approx(0.5)


def test_m4_retrieval_eval_runs_once_only(tmp_path, monkeypatch):
    chunks = retrieve.load_chunks()
    monkeypatch.setattr(retrieve, "load_vectors", lambda ch, *a, **k: fake_vectors(ch))
    monkeypatch.setattr(retrieve, "make_query_embedder", lambda url=None, embed_fn=None: (lambda q: fake_embed(["query: " + q])[0]))
    st = tmp_path / "settings.json"
    st.write_text(json.dumps({"k": 6, "w_vec": 1.0}), encoding="utf-8")
    args = ["--split", "m4", "--results", str(tmp_path / "r"), "--settings", str(st)]
    assert eval_retrieval.main(args) == 0
    out = tmp_path / "r" / "retrieval_m4.json"
    first = out.read_text(encoding="utf-8")
    assert set(json.loads(first)["by_mode"]) == {"text", "vector", "hybrid"}
    with pytest.raises(eval_retrieval.AlreadyMeasured):
        eval_retrieval.main(args)
    assert out.read_text(encoding="utf-8") == first  # 덮어쓰지 않았다
    with pytest.raises(SystemExit):  # m4에는 격자도, 글자 하나만 재기도 없다
        eval_retrieval.main(["--split", "m4", "--grid", "--results", str(tmp_path / "r2")])
    with pytest.raises(SystemExit):
        eval_retrieval.main(["--split", "m4", "--modes", "text", "--results", str(tmp_path / "r3")])
    assert chunks  # 위에서 가짜 벡터가 실제 조각 전체에 대해 만들어졌다


def test_m3_grid_writes_settings(tmp_path, monkeypatch):
    monkeypatch.setattr(retrieve, "load_vectors", lambda ch, *a, **k: fake_vectors(ch))
    monkeypatch.setattr(retrieve, "make_query_embedder", lambda url=None, embed_fn=None: (lambda q: fake_embed(["query: " + q])[0]))
    st = tmp_path / "settings.json"
    assert eval_retrieval.main(["--split", "m3", "--grid", "--results", str(tmp_path / "r"), "--settings", str(st)]) == 0
    s = json.loads(st.read_text(encoding="utf-8"))
    assert s["k"] in (4, 6, 8) and s["w_vec"] in (0.5, 1.0, 2.0) and s["rrf_k"] == 60 and s["chosen_on"] == "m3"


# ───────────── 순서 ─────────────

def test_order_is_a2_runs_of_order_m4_renamed_in_same_order():
    e = run_m5e.load_order()
    a2 = [r for r in run_m4.load_order() if r["cond"] == "A2"]
    assert len(e) == 460 == len(a2)
    assert [(r["id"], r["rep"]) for r in e] == [(r["id"], r["rep"]) for r in a2]
    assert all(r["cond"] == "E" and r["run_id"] == f"{r['id']}-E-{r['rep']}" for r in e)
    assert [r["seq"] for r in e] == list(range(1, 461))
    assert run_m5e.make_order() == json.loads((BIZQ / "relay5" / "order_m5e.json").read_text(encoding="utf-8"))


# ───────────── 실행기 ─────────────

def text_retrieval(k=6):
    chunks = retrieve.load_chunks()
    return run_m5e.Retrieval(retrieve.Retriever(chunks, mode="text"), {"k": k, "w_vec": 1.0}, chunks=chunks)


def test_first_message_has_section_after_question():
    ret = text_retrieval()
    qs = run_m5e.load_questions()
    info = ret.for_question("G01", qs["G01"])
    msg = run_m5e.first_message(qs["G01"]["question"], info["texts"])
    assert msg.startswith(qs["G01"]["question"] + "\n\n## 참고: 업무 온톨로지에서 찾은 내용\n")
    assert msg.count("[조각 ") == 6 == len(info["chunk_ids"])
    assert all(t.rstrip() in msg for t in info["texts"])
    assert info["est_tokens"] > 0 and info["rule"] == "R04" and info["gold_chunk_ids"] == ["def:AwaitingInspectionWeldJoint"]
    # m2 질문은 rule이 없다
    n = ret.for_question("N11", qs["N11"])
    assert n["gold_in_top_k"] is None and n["gold_chunk_ids"] is None


@needs_db
def test_e_equals_a2_except_first_message(tmp_path):
    qs = run_m5e.load_questions()
    qid = "N11"
    question = qs[qid]["question"]
    ca, ce = FakeClient(), FakeClient()
    run_a = {"run_id": f"{qid}-A2-1", "id": qid, "cond": "A2", "rep": 1}
    run_e = {"run_id": f"{qid}-E-1", "id": qid, "cond": "E", "rep": 1}
    sys_a2 = run_m4.build_system("A2")
    run_m4.run_one(ca, run_a, question, sys_a2, tmp_path / "a", client_kind="fake")
    info = text_retrieval().for_question(qid, qs[qid])
    st = run_m5e.run_e(ce, run_e, question, info, sys_a2, tmp_path / "e", client_kind="fake")
    assert st["cond"] == "E" and st["run_id"] == f"{qid}-E-1"
    assert len(ca.calls) == len(ce.calls) >= 2
    for x, y in zip(ca.calls, ce.calls):
        assert {k: v for k, v in x.items() if k != "messages"} == {k: v for k, v in y.items() if k != "messages"}  # 시스템·도구·인자 모두 같다
        assert y["messages"][0]["content"] == run_m5e.first_message(question, info["texts"])
        assert x["messages"][0]["content"] == question
        assert x["messages"][1:] == y["messages"][1:] or len(x["messages"]) == len(y["messages"])
    ta = json.loads((tmp_path / "a" / "transcript.json").read_text(encoding="utf-8"))
    te = json.loads((tmp_path / "e" / "transcript.json").read_text(encoding="utf-8"))
    assert ta["system_sha256"] == te["system_sha256"] and ta["messages"][1:] == te["messages"][1:]
    assert ta["messages"][0]["content"] == question and te["messages"][0]["content"].startswith(question + "\n\n")
    assert "concept_get" not in json.dumps(ce.calls[0]["tools"]) and not (tmp_path / "e" / "onto_check.json").exists()
    rec = json.loads((tmp_path / "e" / "retrieved.json").read_text(encoding="utf-8"))
    assert rec["chunk_ids"] == info["chunk_ids"] and "texts" not in rec and rec["est_tokens"] == info["est_tokens"]
    # 둘째 호출부터는 첫 메시지만 다르고 나머지 메시지 열은 같다
    for x, y in zip(ca.calls, ce.calls):
        assert [m["role"] for m in x["messages"]] == [m["role"] for m in y["messages"]]


@needs_db
def test_run_all_resume_and_status_cond(tmp_path):
    ret = text_retrieval()
    runs = [r for r in run_m5e.load_order() if r["id"] in ("N11", "G01")][:3]
    logs = []
    done = run_m5e.run_all(FakeClient(), runs, tmp_path, ret, log=logs.append)
    assert len(done) == 3 and all(s["cond"] == "E" for s in done)
    again = run_m5e.run_all(FakeClient(), runs, tmp_path, ret, log=logs.append)
    assert again == []  # 이어 돌리기: 끝난 것은 건너뛴다
    st = json.loads((tmp_path / runs[0]["run_id"] / "status.json").read_text(encoding="utf-8"))
    assert st["cond"] == "E" and st["client"] == "fake" and "chunk_ids" in st


def test_no_run_when_embedding_server_is_down(monkeypatch, tmp_path):
    monkeypatch.setattr(retrieve, "load_vectors", lambda ch, *a, **k: fake_vectors(ch))
    st = tmp_path / "settings.json"
    st.write_text(json.dumps({"k": 6, "w_vec": 1.0}), encoding="utf-8")

    def down(texts):
        raise retrieve.VectorError("임베딩 서버 오류: 연결 거절")

    with pytest.raises(run_m5e.ServerDown, match="글자 검색으로 대신하지 않습니다"):
        run_m5e.make_retrieval(embed_fn=down, settings_path=st)
    ok = run_m5e.make_retrieval(embed_fn=fake_embed, settings_path=st)
    assert ok.retriever.mode == "hybrid" and ok.k == 6
    # 설정 파일이 없어도 시작하지 않는다
    with pytest.raises(FileNotFoundError):
        run_m5e.make_retrieval(embed_fn=fake_embed, settings_path=tmp_path / "none.json")


def test_precompute_failure_runs_nothing(tmp_path):
    class Boom(run_m5e.Retrieval):
        def for_question(self, qid, q):
            raise retrieve.VectorError("서버 꺼짐")

    chunks = retrieve.load_chunks()
    ret = Boom(retrieve.Retriever(chunks, mode="text"), {"k": 6, "w_vec": 1.0}, chunks=chunks)
    client = FakeClient()
    with pytest.raises(retrieve.VectorError):
        run_m5e.run_all(client, [r for r in run_m5e.load_order()][:2], tmp_path, ret)
    assert client.calls == [] and not list(tmp_path.iterdir())


# ───────────── 안전장치 ─────────────

def test_live_needs_flag_and_env(monkeypatch):
    monkeypatch.delenv(run_m5e.LIVE_ENV, raising=False)
    assert run_m5e.LIVE_ENV == "BIZQ37_ALLOW_LIVE"
    with pytest.raises(run_m5e.LiveNotAllowed):
        run_m5e.make_client(True, env={})
    with pytest.raises(run_m5e.LiveNotAllowed):
        run_m5e.make_client(True, env={"BIZQ36_ALLOW_LIVE": "1", "BIZQ35_ALLOW_LIVE": "1"})  # 앞 측정의 허용 변수로는 안 된다
    assert isinstance(run_m5e.make_client(False), FakeClient)
    with pytest.raises(run_m5e.LiveNotAllowed):  # 명령줄도 서버 확인보다 먼저 멈춘다
        run_m5e.main(["--live", "--pilot"])
    with pytest.raises(SystemExit):
        run_m5e.main(["--live", "--fake"])


def test_no_anthropic_key_file_is_read():
    src = "\n".join(p.read_text(encoding="utf-8") for p in (BIZQ / "relay5").glob("*.py"))
    assert "anthropic.local.env" not in src


# ───────────── 채점·고정 ─────────────

def test_collect_stops_without_a2(tmp_path):
    with pytest.raises(collect_m5e.NoA2, match="A2 결과 없음"):
        collect_m5e.collect(tmp_path / "e", tmp_path / "a2")
    assert collect_m5e.main(["--results", str(tmp_path / "e"), "--a2-results", str(tmp_path / "a2")]) == 1


def test_decide_thresholds():
    F = collect_m5e.Fraction
    assert collect_m5e.decide(F(1, 4), F(1, 100)) == "E가 낫다"
    assert collect_m5e.decide(F(-1, 4), F(1, 100)) == "A2가 낫다"
    assert collect_m5e.decide(F(1, 20), F(1, 2)) == "같다"
    assert collect_m5e.decide(F(3, 20), F(1, 2)) == "가를 수 없다"
    assert collect_m5e.decide(F(1, 4), F(1, 5)) == "가를 수 없다"


@needs_db
def test_collect_with_fake_runs(tmp_path):
    ret = text_retrieval()
    order = {"runs": [{"seq": i + 1, "run_id": f"{q}-E-{r}", "id": q, "cond": "E", "rep": r} for i, (q, r) in enumerate([("G01", 1), ("G01", 2), ("N11", 1)])]}
    op = tmp_path / "order.json"
    op.write_text(json.dumps(order), encoding="utf-8")
    run_m5e.run_all(FakeClient(), order["runs"], tmp_path / "e" / "runs", ret, log=lambda *_: None)
    a2_runs = [{**r, "cond": "A2", "run_id": r["run_id"].replace("-E-", "-A2-")} for r in order["runs"]]
    run_m4.run_all(FakeClient(), a2_runs, tmp_path / "a2" / "runs", client_kind="fake", log=lambda *_: None)
    rep = collect_m5e.collect(tmp_path / "e", tmp_path / "a2", op)
    assert rep["runs_collected"] == {"A2": 3, "E": 3} and rep["a2_complete"] is True and rep["clients"] == {"fake": 6}
    assert rep["part2_target16"]["verdict"] in ("E가 낫다", "A2가 낫다", "같다", "가를 수 없다")
    assert rep["by_cond"]["E"]["attached_section_est_tokens_mean"] > 0
    assert "attached" in rep["gold_attached"]["m4_target16"]
    assert "[주의]" in collect_m5e.summary(rep)


def test_freeze_lists_files_and_check_is_consistent():
    now = freeze_m5e.current()
    assert "docs/설계/50-AI/37-업무-질의-하이브리드-RAG.md" in now["files"]
    for f in ("relay5/run_m5e.py", "relay5/chunks.json", "relay5/rule_map.json", "relay5/order_m5e.json", "relay4/run_m4.py", "ontology/core.ttl",
              "render.py", "questions/m4/gold.json", "questions/m2/questions.toml"):
        assert "plant/tools/bizq/" + f in now["files"], f
    assert freeze_m5e.current() == now
