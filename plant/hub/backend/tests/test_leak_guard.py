"""누출 자동 검사(AI 12 2.5절): 모델에 보이는 지침·도구 설명·되묻기 문구에 사고의 답이 새지 않았는지와, 시험용 확정이 그대로인지 본다.

- 사고 고유 낱말: `plant/netlab/sysgraph-forbidden.txt`의 '사고 이름'·'사고 재현 도구에만 있는 값'·'계정 이름' 구획을 댄다.
  ('정답이 되는 낱말' 구획은 그래프에만 댄다. 도구 설명 `ops.history`에 정상이 이미 있다.)
- 실습망 고유 값: `lab.toml`의 서버 이름(낱말 단위), `10.90.` 주소, 흐름 ID(`F\\d\\d`), 여는 포트 번호(세 자리 이상)가 지침과 문구에 없어야 한다.
- 조사 도구 열셋은 레지스트리(`INVESTIGATE_TOOLS`)에서 읽는다(도구가 늘면 자동으로 따라간다).
- 규칙표(`playbooks.toml`)·보충 정의(`sysgraph.toml`)·기본 지침·확정 파일은 확정 때와 같아야 한다(`trial/holdout/freeze.py`).
- 검사 자체가 동작하는지: 일부러 사고 낱말을 넣으면 걸린다.
요금도 Docker도 필요 없다.
"""

from __future__ import annotations

import importlib.util
import json
import re
import tomllib
from pathlib import Path

import pytest

from hub.modules.lg import guidance, investigate
from hub.modules.sg import tools as sgtools
from hub.modules.tl.registry import INVESTIGATE_TOOLS, TOOLS

REPO = Path(__file__).resolve().parents[4]
NETLAB = REPO / "plant" / "netlab"
FREEZE = REPO / "plant" / "agents" / "incident" / "trial" / "holdout" / "freeze.py"
INCIDENT_SECTIONS = ("사고 이름", "사고 재현 도구에만 있는 값", "계정 이름")


# ---------------------------------------------------------------- 금지 낱말과 실습망 값

def forbidden_sections() -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {}
    cur = None
    for line in (NETLAB / "sysgraph-forbidden.txt").read_text(encoding="utf-8").splitlines():
        if line.startswith("## 구획:"):
            cur = line.removeprefix("## 구획:").strip()
            sections[cur] = []
        elif line.strip() and not line.startswith("#"):
            assert cur is not None, "구획 앞에 낱말이 있다"
            sections[cur].append(line.strip())
    return sections


def incident_words() -> list[str]:
    secs = forbidden_sections()
    return [w for name in INCIDENT_SECTIONS for w in next(v for k, v in secs.items() if k.startswith(name))]


def lab() -> dict:
    return tomllib.loads((NETLAB / "lab.toml").read_text(encoding="utf-8"))


def lab_ports() -> set[str]:
    cfg = lab()
    found = {str(p) for h in cfg["host"] for p in h.get("ports", []) if p >= 100}
    for f in cfg["flow"]:
        for t in f["to"]:
            found |= set(re.findall(r"(?<![\d.])\d{3,5}(?![\d.])", t.partition(":")[2]))
    return found


def leaks(text: str) -> list[str]:
    """사고 고유 낱말(대소문자 무시, 부분 문자열)."""
    low = text.lower()
    return [w for w in incident_words() if w.lower() in low]


def lab_leaks(text: str) -> list[str]:
    """실습망 고유 값: 서버 이름(낱말 단위), 10.90. 주소, 흐름 ID, 여는 포트 번호."""
    out = [h["name"] for h in lab()["host"] if re.search(rf"(?<![A-Za-z0-9_]){re.escape(h['name'])}(?![A-Za-z0-9_])", text, re.I)]
    if "10.90." in text:
        out.append("10.90.")
    out += re.findall(r"(?<![A-Za-z0-9])F\d\d(?![A-Za-z0-9])", text)
    out += [p for p in sorted(lab_ports()) if re.search(rf"(?<!\d){p}(?!\d)", text)]
    return out


# ---------------------------------------------------------------- 모델에 보이는 글 모으기


def _dump(v: object) -> str:
    return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)


def guidance_texts() -> dict[str, str]:
    """지침과 되묻기 문구(실습망 값까지 검사하는 대상)."""
    own = {k: _dump(v) for k, v in vars(guidance).items() if k.isupper()}
    return {"SYSTEM_BASE": investigate.SYSTEM_BASE, "SYS_RULES": investigate.SYS_RULES, "SYSTEM_TAIL": investigate.SYSTEM_TAIL,
            "build_system": investigate.build_system(8, 30, False, sys_rules=True), "build_system(마지막)": investigate.build_system(1, 0, True), **own}


def tool_texts() -> dict[str, str]:
    """조사 도구 열셋(레지스트리에서 읽는다)의 설명과 인자 설명. 모델에 보이는 모양 그대로다."""
    out = {}
    for cd in INVESTIGATE_TOOLS:
        spec = investigate.tool_spec(cd)
        out[spec.name] = spec.description + "\n" + json.dumps(spec.parameters, ensure_ascii=False)
    out["conclude"] = investigate.CONCLUDE_SPEC.description + "\n" + json.dumps(investigate.CONCLUDE_SPEC.parameters, ensure_ascii=False)
    out["그래프 결과 머리줄"] = sgtools.HEADER_FIXED + "\n" + sgtools.PENDING_NOTE
    return out


# ---------------------------------------------------------------- 사고 고유 낱말

def test_금지_낱말_파일은_구획으로_나뉘어_있다():
    secs = forbidden_sections()
    assert {name for name in INCIDENT_SECTIONS if any(k.startswith(name) for k in secs)} == set(INCIDENT_SECTIONS)
    assert any(k.startswith("정답이 되는 낱말") for k in secs)
    # 시험용 사고의 이름과 고유 값이 등록돼 있다(2.5절 마지막 줄)
    words = set(incident_words())
    assert {"hold-wide-approval", "hold-policy-typo", "hold-two-stage", "hold-bystander-change", "daeyang-eng", "quick-transfer", "outside-check", "jung.hw",
            "planted", "trap-fw", "dlp-stolen", "backup-nightly"} <= words


def test_도구_열셋은_레지스트리에서_읽고_모두_모델에_보인다():
    assert len(INVESTIGATE_TOOLS) >= 14 and all(t in TOOLS for t in INVESTIGATE_TOOLS)
    assert {"rec.changes", "rec.transfers", "sys.where"} <= set(INVESTIGATE_TOOLS)
    assert len(tool_texts()) == len(INVESTIGATE_TOOLS) + 2


@pytest.mark.parametrize("where,text", [*guidance_texts().items(), *tool_texts().items()])
def test_지침과_도구_설명에_사고_낱말이_없다(where, text):
    assert leaks(text) == [], where


@pytest.mark.parametrize("where,text", list(guidance_texts().items()))
def test_지침과_되묻기_문구에_실습망_값이_없다(where, text):
    assert lab_leaks(text) == [], where


def test_사고_낱말을_넣으면_걸린다():
    base = investigate.SYSTEM_BASE
    for word in ("hold-wide-approval", "hold-two-stage", "daeyang-eng", "jung.hw", "kworker", "EX-2026-031", "trap-fw", "dlp-stolen"):
        assert leaks(base + word), word  # 접두 낱말(EX-2026-)이 걸려도 걸린 것이다
    assert leaks(base) == []
    assert "match_ratio = 3" in leaks(guidance.EXTRA_RULES + " 정책 match_ratio = 3 으로")
    # 도구 설명·되묻기 문구에도 같은 검사가 걸린다
    assert leaks(tool_texts()["rec_changes"] + " (hold-policy-typo)") == ["hold-policy-typo"]
    assert leaks(guidance.REASK_TAIL + " quick-transfer") == ["quick-transfer"]


def test_실습망_값을_넣으면_걸린다():
    base = guidance.EXTRA_RULES
    names = [h["name"] for h in lab()["host"]]
    assert {"remote", "desktop", "backupsrv", "attacker", "pc"} <= set(names)
    for n in ("remote", "desktop", "backupsrv", "attacker", "pc"):
        assert n in lab_leaks(base + f" {n}에서"), n
    assert lab_leaks(base) == []
    assert "10.90." in lab_leaks(base + " 10.90.40.11")
    assert "F07" in lab_leaks(base + " 흐름 F07")
    assert {"443", "1433"} <= set(lab_leaks(base + " 포트 443 과 1433"))
    # 낱말 단위다: 다른 낱말에 든 것은 걸리지 않는다
    assert lab_leaks("rec_changes appendix pcre") == [] and "app" not in lab_leaks("application")


def test_도구_설명_인자_설명의_숫자_한도는_포트로_오인하지_않는다():
    ports = lab_ports()
    assert {"443", "1433", "8500"} <= ports
    assert not ports & {"100", "200", "1500", "300", "500"}  # 지침의 글자 수 한도(100자, 200자…)와 겹치지 않는다


# ---------------------------------------------------------------- 그래프의 예시와 기운 낱말(4단계에서 고친다)

@pytest.mark.xfail(strict=True, reason="sys.where 의 topic 설명에 예시 '예 승인'이 남아 있다. 반출 승인 쪽으로 기운다. 4단계(D7)에서 뺀다(AI 12 12절 5번)")
def test_sys_where_예시에_승인이_없다():
    desc = TOOLS["sys.where"].schema["properties"]["topic"]["description"]
    assert guidance.WHERE_TOPIC_DESC_OLD == desc  # 지금 설명이 확정 문구의 '고치기 전'과 같다
    assert desc == guidance.WHERE_TOPIC_DESC_NEW


def test_도구_설명의_고치기_전_문구가_확정_문구와_맞는다():
    """4단계가 바꿀 곳이 실제로 있다(문구가 어긋나면 반영할 때 알아챈다)."""
    assert guidance.WHERE_TOPIC_DESC_OLD in TOOLS["sys.where"].schema["properties"]["topic"]["description"]
    assert guidance.RULE5_OLD_TAIL in investigate.SYSTEM_BASE
    assert guidance.CAUSE_DESC_OLD == investigate.CONCLUDE_SPEC.parameters["properties"]["cause"]["description"]
    assert "10분에 한 번" not in TOOLS["rec.processes"].description  # D7이 더할 문장은 아직 없다
    assert guidance.EXTRA_RULES not in investigate.SYSTEM_BASE + investigate.SYS_RULES  # 아직 어디에서도 쓰지 않는다


def test_확정_문구는_어디에서도_쓰이지_않는다():
    """1단계의 조건: 상수를 더했지만 기존 동작·응답은 바이트까지 그대로다. 스위치를 구현하는 5단계에서 이 시험을 "스위치가 꺼지면 쓰이지 않는다"로 바꾼다."""
    src = Path(investigate.__file__).parent
    for py in src.glob("*.py"):
        if py.name == "guidance.py":
            continue
        assert "guidance" not in py.read_text(encoding="utf-8"), py.name


# ---------------------------------------------------------------- 확정이 그대로인가

def freeze():
    spec = importlib.util.spec_from_file_location("holdout_freeze", FREEZE)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_시험용_확정이_그대로다():
    """cases.toml·rubric.toml·judge_prompt.txt·guidance.py·규칙표·보충 정의(checked 줄 제외)·기본 지침이 확정 때와 같다. 다르면 강등이다(2.3절)."""
    assert freeze().check() == []


def test_확정_해시_검사가_동작한다(tmp_path, monkeypatch):
    mod = freeze()
    fake = tmp_path / "FROZEN.json"
    data = json.loads(mod.FROZEN.read_text(encoding="utf-8"))
    data["files"]["plant/agents/incident/trial/holdout/rubric.toml"] = "0" * 64
    data["context"]["playbooks_sha256"] = "1" * 64
    data["constants"]["EXTRA_RULES"] = "2" * 64
    fake.write_text(json.dumps(data), encoding="utf-8")
    monkeypatch.setattr(mod, "FROZEN", fake)
    assert mod.check() == ["files.plant/agents/incident/trial/holdout/rubric.toml", "constants.EXTRA_RULES", "context.playbooks_sha256"]


def test_보충_정의는_checked_줄만_달라도_된다():
    mod = freeze()
    text = (REPO / "plant/netlab/sysgraph.toml").read_text(encoding="utf-8")
    other = re.sub(r'(?m)^(\s*checked\s*=\s*)"[0-9a-f]{64}"', r'\1"' + "f" * 64 + '"', text)
    assert other != text
    import hashlib
    norm = lambda t: hashlib.sha256("\n".join(x for x in t.replace("\r\n", "\n").split("\n") if not mod.CHECKED.match(x)).encode("utf-8")).hexdigest()  # noqa: E731
    assert norm(other) == norm(text) == mod.sha_sysgraph_toml("plant/netlab/sysgraph.toml")
    assert norm(text + "x = 1\n") != norm(text)


def test_금지_낱말_등록이_확정과_같다():
    mod = freeze()
    words = set(incident_words())
    assert set(mod.REGISTERED_WORDS) <= words
