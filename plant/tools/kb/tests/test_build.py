import builtins
import hashlib
import io
import json
import pathlib

import pytest

from plantkb.build import BuildError, build_pack
from plantkb.filters import FIELD_RULE, leftover
from plantkb.paths import ROOT

from .conftest import CACHE


def cards_of(pack):
    return [json.loads(ln) for ln in (pack[0] / "cards.jsonl").read_text(encoding="utf-8").splitlines()]


def by_id(pack):
    return {c["id"]: c for c in cards_of(pack)}


def test_같은_원본이면_바이트까지_같다(tmp_path, sources, lock, pack):
    out2 = tmp_path / "pack2"
    m2 = build_pack(sources, CACHE, lock, out_dir=out2, log=lambda *_: None)
    assert m2["pack_hash"] == pack[1]["pack_hash"]
    for name in ("cards.jsonl", "redirects.json", "manifest.json", "NOTICE.md"):
        assert (out2 / name).read_bytes() == (pack[0] / name).read_bytes()
    want = hashlib.sha256(("cards:" + hashlib.sha256((pack[0] / "cards.jsonl").read_bytes()).hexdigest() + "\nredirects:"
                           + hashlib.sha256((pack[0] / "redirects.json").read_bytes()).hexdigest() + "\n").encode()).hexdigest()
    assert pack[1]["pack_hash"] == want


def test_잠금과_다른_원본은_거절한다(tmp_path, sources, lock):
    bad = {k: dict(v) for k, v in lock.items()}
    first = next(k for k in bad if k.endswith("mini.json"))
    bad[first]["sha256"] = "0" * 64
    with pytest.raises(BuildError):
        build_pack(sources, CACHE, bad, out_dir=tmp_path / "p", log=lambda *_: None)


def test_revoked는_redirects로_간다(pack):
    red = json.loads((pack[0] / "redirects.json").read_text(encoding="utf-8"))
    assert red["T1562.004"] == "T1686"
    assert red["T1900"] == "T1110"  # 두 단계를 따라간 끝
    assert red["T1901"] == "T1110"
    assert "T1800" not in red       # 폐기만 되고 넘어간 곳이 없음
    cs = by_id(pack)
    for old in ("T1562.004", "T1900", "T1901", "T1800"):
        assert old not in cs


def test_플랫폼_거르기(pack):
    cs = by_id(pack)
    assert "T1530" not in cs        # IaaS·SaaS 전용
    assert "T1110" in cs and "T1110.001" in cs  # Windows·Linux 또는 macOS가 있음
    assert "T1686" in cs            # Network Devices
    assert pack[1]["stats"]["stix"]["dropped_platform"] == 1
    assert pack[1]["stats"]["stix"]["dropped_revoked_or_deprecated"] == 4


def test_조직_악성코드_캠페인은_글에_없다(pack):
    for c in cards_of(pack):
        blob = " ".join([c["title"], c["text"], c["index_text"]])
        assert "ZEBRA" not in blob


def test_기법_카드의_내용(pack):
    cs = by_id(pack)
    t = cs["T1110"]
    assert t["title"] == "Brute Force" and t["area"] == "보안" and t["source"] == "stix"
    assert cs["T1110.001"]["title"] == "Brute Force: Password Guessing"
    assert "credential-access" in t["text"] and "Multi-factor Authentication" in t["text"]
    assert "Detect Repeated Authentication Failures" in t["text"]
    # 분석 설명과 완화책 이름은 색인 글에만 들어간다
    assert "4625" in t["index_text"] and "4625" not in t["text"]
    assert "Citation" not in t["text"] + t["index_text"]
    assert "<code>" not in t["text"] and "the guide" in t["text"]


def test_주소와_메일이_지워지고_남은_카드는_빠진다(pack):
    cs = by_id(pack)
    for c in cs.values():
        for k in ("title", "text", "index_text"):
            assert leftover(c[k]) == "", (c["id"], k)
    assert "T1110.001" in cs and "attacker" not in cs["T1110.001"]["text"]
    dropped = {d["id"]: d["reason"] for d in pack[1]["dropped"]}
    assert "T1700" in dropped and "ignore previous" in dropped["T1700"]
    assert "T1701" in dropped
    assert "T1700" not in cs and "T1701" not in cs
    assert any(i.startswith("doc/b:") for i in dropped)  # 문서 쪽 주입 문장도 빠짐


def test_id_규칙과_글자수_한도(pack):
    for c in cards_of(pack):
        for k in ("id", "source", "version"):
            assert FIELD_RULE.fullmatch(c[k]), c
        assert len(c["text"]) <= 1000
        assert set(c) == {"id", "area", "source", "version", "title", "text", "index_text", "url", "license"}
    t = by_id(pack)["T1702"]
    assert len(t["text"]) <= 1000 and len(t["index_text"]) > 2000


def test_마크다운_정리(pack):
    cs = by_id(pack)
    blob = "\n".join(c["text"] for c in cs.values() if c["source"] == "doc")
    for gone in ("INCLUDE", "hidden comment", "moniker", "media/x.png", "title:", "ms.date", "example.com", "~/relational", "(my-anchor)="):
        assert gone not in blob, gone
    assert "the transaction log guide" in blob              # 링크는 글자만
    assert "SELECT log_reuse_wait_desc" in blob              # 코드 블록 유지
    assert "|Event ID|9002|" in blob                         # 표 유지
    assert "# not a heading inside code" in blob             # 코드 안의 #은 소제목이 아니다
    titles = {c["title"] for c in cs.values() if c["source"] == "doc"}
    assert "Fixture Transaction Log" in titles               # 머리글 카드
    assert "Fixture Transaction Log — Details" in titles
    assert "Fixture Transaction Log — Long Section" in titles
    assert "Fixture Transaction Log — Tiny" not in titles    # 80자 미만
    assert "Setext Title — Setext Section" in titles         # setext 소제목
    assert pack[1]["stats"]["doc"]["skipped_short"] >= 1


def test_긴_소제목은_문단에서_나눈다(pack):
    longs = [c for c in cards_of(pack) if c["title"].endswith("— Long Section")]
    assert len(longs) >= 2
    for c in longs:
        assert len(c["text"]) <= 1000 and c["index_text"] == c["text"]
        assert not c["text"].startswith("Paragraph 1 ") or c["id"].endswith(":" + longs[0]["id"].rsplit(":", 1)[1])
    assert [c["id"] for c in longs] == sorted(c["id"] for c in longs)
    assert all(c["id"].startswith("doc/a:") for c in longs)


def test_url과_이용조건(pack):
    cs = by_id(pack)
    assert cs["T1110"]["url"] == "https://site.test/stix/T1110/"
    assert cs["T1110.001"]["url"] == "https://site.test/stix/T1110/001/"
    d = next(c for c in cs.values() if c["id"].startswith("doc/a:"))
    assert d["url"] == "https://site.test/doc/a" and d["license"] == "테스트 이용 조건"
    notice = (pack[0] / "NOTICE.md").read_text(encoding="utf-8")
    assert "테스트 표시 문구" in notice and "Fixture license: use freely." in notice and "https://x.test/stix/LICENSE" in notice


def test_manifest(pack):
    m = pack[1]
    assert m["cards"]["total"] == len(cards_of(pack))
    assert m["cards"]["by_source"]["stix"] + m["cards"]["by_source"]["doc"] == m["cards"]["total"]
    assert m["cards"]["by_area"]["보안"] == m["cards"]["by_source"]["stix"]
    assert m["sources"][0]["files"][0]["sha256"] and m["pack_hash"]
    assert "time" not in json.dumps(m)  # 시각을 넣지 않는다


FORBIDDEN = ("attack.py", "live_steps.py", "live_check.py", "playbooks.toml", "approvals.toml", ".secrets")


def test_읽는_파일은_kb_폴더_안뿐이다(tmp_path, sources, lock, monkeypatch):
    opened = []
    real_open, real_io_open, real_path_open = builtins.open, io.open, pathlib.Path.open

    def rec(target, mode="r"):
        if isinstance(target, (str, bytes, pathlib.PurePath)) and (not isinstance(mode, str) or "w" not in mode):
            opened.append(pathlib.Path(str(target)).resolve())

    def w_open(f, mode="r", *a, **k):
        rec(f, mode)
        return real_open(f, mode, *a, **k)

    def w_io_open(f, mode="r", *a, **k):
        rec(f, mode)
        return real_io_open(f, mode, *a, **k)

    def w_path_open(self, mode="r", *a, **k):
        rec(self, mode)
        return real_path_open(self, mode, *a, **k)

    monkeypatch.setattr(builtins, "open", w_open)
    monkeypatch.setattr(io, "open", w_io_open)
    monkeypatch.setattr(pathlib.Path, "open", w_path_open)
    build_pack(sources, CACHE, lock, out_dir=tmp_path / "p", log=lambda *_: None)
    monkeypatch.undo()
    assert opened
    root = ROOT.resolve()
    for p in opened:
        assert root in p.parents, f"kb 폴더 밖을 열었다: {p}"
        assert not any(w in p.name for w in FORBIDDEN), f"금지 파일을 열었다: {p}"
