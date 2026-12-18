import json

import pytest

from plantkb.evalrun import EvalError, run_eval
from plantkb.hybrid import EXACT_BONUS, Retriever
from plantkb.search import Index
from plantkb.vector import VectorError, VectorIndex, check_url, embed_texts

CARDS = [
    {"id": "A", "title": "alpha", "area": "보안", "index_text": "alpha alpha common"},
    {"id": "B", "title": "bee", "area": "보안", "index_text": "alpha common words"},
    {"id": "C", "title": "see", "area": "운영", "index_text": "zzz other"},
    {"id": "T1110", "title": "Brute", "area": "보안", "index_text": "T1110 brute"},
]
VECS = {"A": [1.0, 0.0], "B": [0.0, 1.0], "C": [0.6, 0.8], "T1110": [0.0, -1.0]}
# 질문 → 벡터(가짜 임베딩)
QV = {"q": [0.0, 1.0], "far": [-1.0, 0.0], "alpha": [1.0, 0.0]}


def vec_index():
    return VectorIndex(CARDS, [VECS[c["id"]] for c in CARDS], lambda q: QV.get(q, [-1.0, 0.0]))


def ids(r):
    return [x["id"] for x in r]


def test_주소_규칙():
    for ok in ("http://127.0.0.1:8620/v1", "http://10.1.2.3:8620/v1", "http://192.168.0.5/v1", "http://[::1]:8620/v1"):
        assert check_url(ok)
    for bad in ("http://localhost:8620/v1", "http://example.com/v1", "http://8.8.8.8/v1", "ftp://127.0.0.1/v1", "127.0.0.1"):
        with pytest.raises(VectorError):
            check_url(bad)
    with pytest.raises(VectorError):
        embed_texts("http://example.com/v1", ["x"])  # 네트워크에 나가기 전에 거절


def test_뜻_검색_코사인과_문턱():
    v = vec_index()
    assert ids(v.search("q", top_k=3)) == ["B", "C", "A"]
    assert ids(v.search("q", min_sim=0.9)) == ["B"]
    assert ids(v.search("q", area="운영")) == ["C"]
    assert v.search("far", min_sim=0.5) == []


def test_rrf를_손계산과_맞춘다():
    # 글자 검색 "alpha": A가 1위, B가 2위(둘만 걸림). 뜻 검색 "q": B 1위, C 2위, A 3위, T1110 4위.
    q = QV["q"]
    got = {x["id"]: x["score"] for x in Retriever(Index(CARDS), VectorIndex(CARDS, [VECS[c["id"]] for c in CARDS], lambda _q: q),
                                                  "hybrid", w_vec=2.0, min_sim=0.0).search("alpha", top_k=4)}
    assert got["A"] == pytest.approx(1 / 61 + 2 / 63, abs=1e-5)
    assert got["B"] == pytest.approx(1 / 62 + 2 / 61, abs=1e-5)
    assert got["C"] == pytest.approx(2 / 62, abs=1e-5)
    assert max(got, key=got.get) == "B"


def test_답_없음과_번호_일치():
    t = Index(CARDS)
    r = Retriever(t, vec_index(), "hybrid", w_vec=1.0, min_sim=0.9, text_floor=100.0)
    assert r.search("far") == []                      # 글자도 뜻도 문턱 미만
    assert ids(r.search("q"))[:1] == ["B"]            # 뜻 쪽이 문턱을 넘으면 낸다
    ex = r.search("T1110")                            # 번호가 맞으면 문턱과 상관없이 맨 앞
    assert ex[0]["id"] == "T1110" and ex[0]["score"] > EXACT_BONUS - 1


def test_서버가_없으면_분명한_오류():
    with pytest.raises(VectorError):
        embed_texts("http://127.0.0.1:9/v1", ["x"], timeout=2)


def _split(tmp_path, name, extra=""):
    (tmp_path / f"questions-{name}.toml").write_text(
        '[[q]]\nid="Q1"\nbucket="보안"\nko="알파"\nen="alpha"\nwant=""\n\n[[q]]\nid="Q2"\nbucket="보안"\nko="x"\nen="zzzz"\nwant=""\n', encoding="utf-8")
    (tmp_path / f"gold-{name}.toml").write_text('[[g]]\nid="Q1"\ncards=["A"]\n\n[[g]]\nid="Q2"\ncards=["C"]\n' + extra, encoding="utf-8")


@pytest.fixture
def pack_dir(tmp_path):
    d = tmp_path / "pack"
    d.mkdir()
    (d / "cards.jsonl").write_text("".join(json.dumps(c) + "\n" for c in CARDS), encoding="utf-8")
    return d


def test_test_이름은_final이_있어야(tmp_path, pack_dir):
    for name in ("test", "test2"):
        _split(tmp_path, name)
        with pytest.raises(EvalError):
            run_eval(split=name, pack_dir=pack_dir, eval_dir=tmp_path, out=lambda *_: None)
        assert not (tmp_path / "results").exists()
    _split(tmp_path, "dev2")
    run_eval(split="dev2", lang="en", pack_dir=pack_dir, eval_dir=tmp_path, out=lambda *_: None)  # dev류는 그냥 돈다
    run_eval(split="test2", final=True, lang="en", pack_dir=pack_dir, eval_dir=tmp_path, out=lambda *_: None,
             settings={"mode": "hybrid", "w_vec": 0.5})
    f = next((tmp_path / "results").glob("test2-*.json"))
    assert json.loads(f.read_text(encoding="utf-8"))["settings"]["mode"] == "hybrid"


def test_skip_항목은_세지_않는다(tmp_path, pack_dir):
    _split(tmp_path, "dev3", 'skip=true\n')  # 마지막 [[g]] (Q2)에 skip
    lines = []
    run_eval(split="dev3", lang="en", pack_dir=pack_dir, eval_dir=tmp_path, out=lines.append)
    assert any("정답 있는 질문 1개" in x for x in lines)
