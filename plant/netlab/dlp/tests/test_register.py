from __future__ import annotations

import hashlib

import fixtures
import register
from conftest import DLP
from dlpgate.config import load_registry


def test_committed_registry_matches_demo_documents():
    """registry.toml 이 fixtures.py 의 데모 문서와 어긋나면(문서를 바꾸고 다시 등록하지 않으면) 여기서 걸린다."""
    reg = load_registry(DLP / "registry.toml")
    docs = fixtures.demo_documents()
    assert {d.id for d in reg.docs} == {d["id"] for d in docs}
    for d in docs:
        assert hashlib.sha256(d["data"]).hexdigest() in next(x for x in reg.docs if x.id == d["id"]).sha256, d["id"]


def test_registry_has_no_original_text():
    text = (DLP / "registry.toml").read_text(encoding="utf-8")
    assert "설계압력" not in text and "배관" not in text and "MPa" not in text


def test_add_check_list_remove(tmp_path):
    reg = tmp_path / "registry.toml"
    f = tmp_path / "a.docx"
    f.write_bytes(fixtures.make_docx(fixtures.drawing_lines("GP-TEST-0001", marker=False)))
    print(register.add(reg, DLP / "policy.toml", f, "GP-TEST-0001", "대외비", "시험 문서"))
    again = tmp_path / "b.docx"
    again.write_bytes(fixtures.make_docx(fixtures.drawing_lines("GP-TEST-0001", marker=False)[:30], header="다른 판본"))
    out = register.add(reg, DLP / "policy.toml", again, "GP-TEST-0001", "대외비")
    assert "해시 2개" in out
    assert "GP-TEST-0001" in register.check(reg, DLP / "policy.toml", again)[0]
    other = tmp_path / "c.txt"
    other.write_text("전혀 상관없는 글입니다. " * 50, encoding="utf-8")
    assert register.check(reg, DLP / "policy.toml", other) == ["일치하는 등록 문서 없음"]
    assert register.read_raw(reg)[0]["title"] == "시험 문서"
    assert load_registry(reg).docs[0].id == "GP-TEST-0001"
