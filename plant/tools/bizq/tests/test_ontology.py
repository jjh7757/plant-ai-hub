"""온톨로지 파일 시험: Turtle이 rdflib로 파싱되고, 시드 DB가 있으면 check_ontology가 오류 없이 끝나는지 본다."""

from __future__ import annotations

import sys
import tomllib
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
ONT = HERE / "ontology"


def test_turtle_parses():
    from rdflib import OWL, RDF, Graph

    g = Graph()
    g.parse(ONT / "core.ttl", format="turtle")
    assert len(set(g.subjects(RDF.type, OWL.Class))) >= 25
    assert set(g.subjects(RDF.type, OWL.ObjectProperty))
    assert set(g.subjects(RDF.type, OWL.DatatypeProperty))


def test_toml_files_load():
    for name in ("mapping.toml", "codes.toml", "definitions.toml"):
        doc = tomllib.loads((ONT / name).read_text(encoding="utf-8"))
        assert doc


@pytest.mark.skipif(not (HERE / "db" / "erp.db").is_file(), reason="시드 DB가 없음(build_db.py)")
def test_check_ontology_has_no_errors(capsys):
    import check_ontology

    assert check_ontology.main() == 0
