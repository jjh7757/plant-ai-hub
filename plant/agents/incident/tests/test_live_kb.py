"""`live_steps.py --kb off|rag`의 인자와 임시 hub.toml 고치기(AI 16 8.3절). `live_steps`는 불러오면 실습망 설정 파일을 읽어 그 파일이 없는 곳에서는
불러올 수 없으므로, 필요한 함수만 소스에서 꺼내 시험한다. 실측은 돌리지 않는다."""

import ast
import re
from pathlib import Path

import pytest

SRC = (Path(__file__).resolve().parents[1] / "live_steps.py").read_text(encoding="utf-8")


def pick(*names):
    tree, ns = ast.parse(SRC), {"re": re, "Path": Path}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            exec(compile(ast.Module([node], []), "live_steps", "exec"), ns)
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "KB_CONDS" for t in node.targets):
            exec(compile(ast.Module([node], []), "live_steps", "exec"), ns)
    return ns


HUB_TOML = "[sg]\nenabled = false\n\n[kb]\nenabled = false\nmode = \"text\"\n\n[lg.investigate]\nenabled = false\n"


def test_kb_rag면_kb만_켜고_off면_그대로_둔다(tmp_path):
    f = pick("with_kb")["with_kb"]
    p = tmp_path / "hub.toml"
    p.write_text(HUB_TOML, encoding="utf-8")
    f(p, "off")
    assert p.read_text(encoding="utf-8") == HUB_TOML
    f(p, "rag")
    assert p.read_text(encoding="utf-8") == HUB_TOML.replace("[kb]\nenabled = false", "[kb]\nenabled = true")


def test_kb_줄이_없으면_멈춘다(tmp_path):
    p = tmp_path / "hub.toml"
    p.write_text("[sg]\nenabled = false\n", encoding="utf-8")
    with pytest.raises(SystemExit):
        pick("with_kb")["with_kb"](p, "rag")


def test_kb_조건은_둘이고_결과_파일에_조건이_붙는다():
    ns = pick("with_kb")
    assert ns["KB_CONDS"] == ("off", "rag")
    assert 'f"_kb-{kb}"' in SRC and '"--kb" in argv' in SRC
