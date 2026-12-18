import json

import pytest

from plantkb.evalrun import EvalError, compute_metrics, is_hit, run_eval
from plantkb.search import Index

CARDS = [
    {"id": "A", "title": "alpha", "area": "보안", "index_text": "alpha uniqueone"},
    {"id": "B", "title": "bee", "area": "보안", "index_text": "beta beta beta"},
    {"id": "C", "title": "see", "area": "운영", "index_text": "beta delta delta delta delta delta delta"},
    {"id": "T1110", "title": "Brute", "area": "보안", "index_text": "T1110 brute"},
    {"id": "T1110.001", "title": "Brute sub", "area": "보안", "index_text": "T1110.001 spraying"},
]
QS = [
    {"id": "S01", "bucket": "보안", "en": "alpha", "ko": "알파"},
    {"id": "S02", "bucket": "보안", "en": "beta", "ko": "베타"},
    {"id": "S03", "bucket": "보안", "en": "gamma", "ko": "감마"},
    {"id": "O01", "bucket": "운영", "en": "spraying", "ko": "분무"},
    {"id": "N01", "bucket": "없음", "en": "zzzz", "ko": "없다"},
    {"id": "N02", "bucket": "없음", "en": "alpha", "ko": "없다"},
]
GOLD = {"S01": {"cards": ["A"]}, "S02": {"cards": ["C"]}, "S03": {"cards": ["A"]},
        "O01": {"cards": ["T1110"], "children": True}, "N01": {"cards": []}, "N02": {"cards": []}}


def test_정답_판정():
    assert is_hit("T1110.001", {"cards": ["T1110"], "children": True})
    assert not is_hit("T1110.001", {"cards": ["T1110"]})
    assert not is_hit("T11100", {"cards": ["T1110"], "children": True})


def test_손계산과_맞다():
    m = compute_metrics(Index(CARDS), QS, GOLD, "en", k=5)
    a = m["all"]
    # 정답 있는 질문 4개: S01 순위1, S02 순위2(B가 먼저), S03 못 찾음, O01 순위1(자식 정답) → hit 3/4, hit@1 2/4, MRR (1+.5+0+1)/4
    assert a["answerable"] == 4
    assert a["hit@5"] == pytest.approx(0.75)
    assert a["hit@1"] == pytest.approx(0.5)
    assert a["mrr"] == pytest.approx(0.625)
    assert (a["none_total"], a["none_answered"]) == (2, 1)
    assert [x["id"] for x in m["misses"]] == ["S03"]
    assert m["buckets"]["보안"]["hit@5"] == pytest.approx(2 / 3)
    assert m["buckets"]["운영"]["hit@1"] == pytest.approx(1.0)


def test_문턱과_영역힌트():
    i = Index(CARDS)
    m = compute_metrics(i, QS, GOLD, "en", k=5, min_score=100.0)
    assert m["all"]["hit@5"] == 0 and m["all"]["none_answered"] == 0
    m2 = compute_metrics(i, QS, GOLD, "en", k=5, area_hint=True)
    assert m2["all"]["hit@5"] == pytest.approx(0.25)  # S01만 남는다: S02는 C(운영)가, O01은 T1110(보안)이 영역 밖이라 빠진다


def _write_split(tmp_path, split):
    (tmp_path).mkdir(exist_ok=True)
    qt = "".join(f'[[q]]\nid="{q["id"]}"\nbucket="{q["bucket"]}"\nko="{q["ko"]}"\nen="{q["en"]}"\nwant="메모"\n\n' for q in QS)
    gt = "".join(f'[[g]]\nid="{k}"\ncards={json.dumps(v["cards"])}\nchildren={"true" if v.get("children") else "false"}\n\n' for k, v in GOLD.items())
    (tmp_path / f"questions-{split}.toml").write_text(qt, encoding="utf-8")
    (tmp_path / f"gold-{split}.toml").write_text(gt, encoding="utf-8")


@pytest.fixture
def pack_dir(tmp_path):
    d = tmp_path / "pack"
    d.mkdir()
    (d / "cards.jsonl").write_text("".join(json.dumps(c, ensure_ascii=False) + "\n" for c in CARDS), encoding="utf-8")
    (d / "redirects.json").write_text("{}", encoding="utf-8")
    return d


def test_test_분할은_final_없이_거절(tmp_path, pack_dir):
    ev = tmp_path / "eval"
    _write_split(ev, "test")
    with pytest.raises(EvalError):
        run_eval(split="test", pack_dir=pack_dir, eval_dir=ev, out=lambda *_: None)
    assert not (ev / "results").exists()


def test_final이면_돌리고_결과파일을_남긴다(tmp_path, pack_dir):
    ev = tmp_path / "eval"
    _write_split(ev, "test")
    lines = []
    run_eval(split="test", final=True, lang="en", pack_dir=pack_dir, eval_dir=ev, out=lines.append)
    files = list((ev / "results").glob("test-*.json"))
    assert len(files) == 1
    saved = json.loads(files[0].read_text(encoding="utf-8"))
    assert saved["results"][0]["all"]["hit@5"] == pytest.approx(0.75) and "time" in saved


def test_dev는_결과파일을_남기지_않고_sweep이_돈다(tmp_path, pack_dir):
    ev = tmp_path / "eval"
    _write_split(ev, "dev")
    lines = []
    run_eval(split="dev", lang="en", pack_dir=pack_dir, eval_dir=ev, out=lines.append)
    assert not (ev / "results").exists()
    sw = []
    run_eval(split="dev", lang="en", sweep=True, pack_dir=pack_dir, eval_dir=ev, out=sw.append)
    assert any("min_score" in x for x in sw) and len(sw) >= 3
