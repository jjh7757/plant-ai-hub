"""`live_steps.py --kb off|rag|graph`의 인자와 임시 hub.toml 고치기(AI 16 8.3절). `live_steps`는 불러오면 실습망 설정 파일을 읽어 그 파일이 없는 곳에서는
불러올 수 없으므로, 필요한 함수만 소스에서 꺼내 시험한다. 실측은 돌리지 않는다."""

import ast
import json
import re
from pathlib import Path

import pytest

SRC = (Path(__file__).resolve().parents[1] / "live_steps.py").read_text(encoding="utf-8")


def pick(*names):
    tree, ns = ast.parse(SRC), {"re": re, "Path": Path, "json": json}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and node.name in names:
            exec(compile(ast.Module([node], []), "live_steps", "exec"), ns)
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "KB_CONDS" for t in node.targets):
            exec(compile(ast.Module([node], []), "live_steps", "exec"), ns)
    return ns


HUB_TOML = "# hub\n[sg]\nenabled = false\nmodel_tools = true\n\n[kb]\nenabled = false\nmode = \"text\"\n\n[lg.investigate]\nenabled = false\nprogram_check = true\n"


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
    assert ns["KB_CONDS"] == ("off", "rag", "graph")
    assert 'f"_kb-{kb}"' in SRC and '"--kb" in argv' in SRC


def test_kb_graph면_구성_정보를_켜되_모델에는_sys를_숨기고_프로그램_대조는_끈다(tmp_path):
    ns = pick("with_kb", "with_sg")
    p = tmp_path / "hub.toml"
    p.write_text(HUB_TOML, encoding="utf-8")
    ns["with_kb"](p, "graph")
    want = (HUB_TOML.replace("[kb]\nenabled = false", "[kb]\nenabled = true").replace("[sg]\nenabled = false\nmodel_tools = true", "[sg]\nenabled = true\nmodel_tools = false")
            .replace("program_check = true", "program_check = false"))
    assert p.read_text(encoding="utf-8") == want


def test_kb_graph는_program_check_줄이_없으면_멈춘다(tmp_path):
    p = tmp_path / "hub.toml"
    p.write_text(HUB_TOML.replace("program_check = true\n", ""), encoding="utf-8")
    with pytest.raises(SystemExit):
        pick("with_kb", "with_sg")["with_kb"](p, "graph")


def test_kb_graph는_graph와_함께_줄_수_없고_관계_없는_자료는_거절하고_결과_줄에_관계_조회가_든다():
    assert 'kb == "graph" and cond is not None' in SRC
    assert '.get("graph")' in SRC and "kb_related_calls" in SRC and '"kb_related"' in SRC and '"model_tools"' in SRC
    assert "kb.related를 허용받음" in SRC


def test_related_of는_기록_종류별_상태와_도구를_꺼낸다():
    f = pick("related_of")["related_of"]
    view = json.dumps({"id": "T1078", "host": "app", "look_at": [{"record": "로그인", "tool": "rec_logins", "state": "수집", "needs": ["x"]},
                                                              {"record": "프로세스", "tool": "rec_processes", "state": "차단만"},
                                                              {"record": None, "state": "수집안함", "needs": ["y"]}]}, ensure_ascii=False)
    out = f([view, None, "깨진 글"])
    assert out[0]["id"] == "T1078" and out[0]["host"] == "app"
    assert out[0]["look_at"] == [{"record": "로그인", "tool": "rec_logins", "state": "수집"}, {"record": "프로세스", "tool": "rec_processes", "state": "차단만"},
                                 {"record": None, "state": "수집안함"}]
    assert out[1] == {"visible": False} and out[2] == {"visible": False}


def test_related_of는_구성_정보가_없을_때의_까닭을_싣는다():
    f = pick("related_of")["related_of"]
    out = f([json.dumps({"id": "T1", "host": "app", "state_reason": "구성 정보 없음", "look_at": [{"record": "로그", "tool": "rec_logs", "state": "모름"}]}, ensure_ascii=False)])
    assert out[0]["state_reason"] == "구성 정보 없음" and out[0]["look_at"][0]["state"] == "모름"
