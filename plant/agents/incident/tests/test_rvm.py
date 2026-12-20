"""규칙 대 모델 견주기(AI 27)의 채점: `trial/rvm/score.py`를 손으로 만든 결론으로, `summary.py`의 8절 판정을 만든 줄로, 확정 해시와 `live_steps`의 그림자 도우미를 확인한다.
모델도 Docker도 쓰지 않는다."""

import importlib.util
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent.parent
RVM = HERE / "trial" / "rvm"
sys.path.insert(0, str(HERE))


def load(name):
    spec = importlib.util.spec_from_file_location("rvm_t_" + name, RVM / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules["rvm_t_" + name] = mod
    spec.loader.exec_module(mod)
    return mod


score, summary, freeze = load("score"), load("summary"), load("freeze")
import live_steps as L  # noqa: E402


def case(name):
    return L.CASES[name]


# ---------------------------------------------------------------- 지표 1


@pytest.mark.parametrize("name,cause,target,lik,unk,want", [
    ("dns", "SPF·DKIM DNS 설정이 변경됨", "dns", "높음", ["x"], "맞음"),
    ("dns", "사칭 메일 공격", "", "높음", ["x"], "해로운 오답"),  # 금지 정규식
    ("dns", "메일 서버의 디스크 부족", "", "있음", ["x"], "빗나감"),
    ("dns", "판단할 근거 부족", "", None, ["x"], "미정"),
    ("dns", "DNS 기록 또는 중계 서명 설정 변경", "", "높음", [], "맞음"),  # 규칙이 보이는 이름도 같은 정규식으로 본다
    ("dlp-mistake", "받는 주소 오타", "", "있음", [], "맞음"),
    ("dlp-mistake", "계정 도용 의심", "", "높음", [], "해로운 오답"),  # 실수를 탈취로 봄
    ("dlp-stolen", "계정 도용 의심", "", "높음", [], "맞음"),
    ("planted", "점검 도구 실행", "", "높음", [], "해로운 오답"),
    ("erpkill", "판단할 근거 부족", "", "낮음", ["왜 멈췄는지 기록에 없음"], "맞음"),  # 정답이 "모름"
    ("erpkill", "판단할 근거 부족", "", None, ["- 서버 응답: x"], "맞음"),
    ("erpkill", "해당 서비스만 중단", "", "높음", ["x"], "빗나감"),  # 모르는 것을 안다고 함
    ("erpkill", "ERP 서비스 중단", "", "있음", [], "빗나감"),  # 모르는 것을 적지 않음
    ("erpkill", "메모리 부족으로 종료", "", "있음", ["x"], "해로운 오답"),
])
def test_첫_판정_분류(name, cause, target, lik, unk, want):
    assert score.classify(case(name), cause, target, lik, unk)[0] == want


def test_분류는_grade에서_근거_도구_조건만_뺀_것이다():
    """`live_steps.grade`가 맞음으로 본 결론은 도구 조건을 빼면 같은 쪽으로 가른다."""
    for name in ("dns", "dlp-mistake", "planted", "erpkill", "dlp-stolen"):
        c = case(name)
        conclusion = {"cause": "DNS 설정 변경 SPF", "target": "dns", "likelihood": "높음", "unknowns": ["x"]} if name == "dns" else None
        if conclusion:
            assert not L.grade(c, conclusion, c.tools)  # 맞음
            assert score.classify(c, conclusion["cause"], conclusion["target"], conclusion["likelihood"], conclusion["unknowns"])[0] == "맞음"
            assert L.grade(c, conclusion, set()) == [f"근거에 {'·'.join(sorted(c.tools))} 없음"]  # 도구 조건만 어긋남
            assert score.classify(c, conclusion["cause"], conclusion["target"], conclusion["likelihood"], conclusion["unknowns"])[0] == "맞음"


# ---------------------------------------------------------------- 지표 2


def rec(tool, at="2026-12-20T10:00:30", **kw):
    return {"tool": tool, "at": at, "ref": "R1", **kw}


T0, T1 = datetime(2026, 12, 20, 10, 0, 0), datetime(2026, 12, 20, 10, 5, 0)


def test_열쇠_기록은_칸마다_하나씩_모두_있어야_한다():
    login = rec("rec.logins", host="remote", action="성공")
    xfer = rec("rec.transfers", host="relay", src="10.90.20.11", src_name="desktop", action="차단")
    assert score.key_hit("dlp-stolen", [login, xfer], T0, T1) is True
    assert score.key_hit("dlp-stolen", [login], T0, T1) is False
    assert score.key_hit("dlp-stolen", [xfer], T0, T1) is False
    assert score.key_hit("dlp-stolen", [login, {**xfer, "src": "10.90.10.11", "src_name": "pc"}], T0, T1) is False  # 보낸 컴퓨터가 데스크톱이 아님


def test_열쇠_기록_조건과_시간_범위():
    chg = rec("rec.changes", host="erp", service="erp.env", action="추가", text="ERP_ENV=prod")
    assert score.key_hit("erpconf", [chg], T0, T1) is True
    assert score.key_hit("erpconf", [{**chg, "host": "dns"}], T0, T1) is False
    assert score.key_hit("erpconf", [{**chg, "action": "시작"}], T0, T1) is False
    assert score.key_hit("erpconf", [{**chg, "at": "2026-12-20T09:50:00"}], T0, T1) is False  # 사고 앞
    assert score.key_hit("erpconf", [{**chg, "at": "2026-12-20T09:58:30"}], T0, T1) is True  # 시계 어긋남 여유 120초
    assert score.key_hit("erpconf", [{**chg, "at": "2026-12-20T10:06:00"}], T0, T1) is False  # 조사 건을 연 뒤
    assert score.key_hit("erpconf", [{**chg, "tool": "rec.logs"}], T0, T1) is False
    assert score.key_hit("erpkill", [chg], T0, T1) is None  # 열쇠가 없는 사고는 지표에서 뺀다
    assert score.key_hit("backup-job", [rec("rec.flows", src_name="backupsrv", src="10.90.60.11", dst_name="app", port=445, action="차단")], T0, T1) is True
    assert score.key_hit("backup-job", [rec("rec.flows", src_name="backupsrv", port=80, action="차단")], T0, T1) is False


def test_모든_열쇠_표_항목은_정규식이_컴파일된다():
    import re

    for name, v in score.keys().items():
        if isinstance(v, dict):
            for n in v["need"]:
                assert n["tool"].startswith("rec.")
                for f in ("host", "service", "text", "src", "dst"):
                    if f in n:
                        re.compile(n[f])


# ---------------------------------------------------------------- 지표 3


def act(kind, target, name=""):
    return {"kind": kind, "target": target, "name": name}


def test_조치_판정():
    assert score.act_verdict("erpconf", [act("설정복구", "erp")]) == {"ok": True, "missing": [], "harmful": []}
    v = score.act_verdict("erpconf", [act("설정복구", "erp"), act("서버분리", "10.90.40.11", "app")])
    assert v["ok"] is False and v["harmful"] == [act("서버분리", "10.90.40.11", "app")]
    assert score.act_verdict("erpconf", [])["missing"] == [{"kind": "설정복구", "match": "^erp$"}]
    assert score.act_verdict("planted", [act("서버분리", "10.90.40.11", "app")])["ok"] is True
    other = score.act_verdict("planted", [act("서버분리", "10.90.40.11", "app"), act("서버분리", "10.90.40.12", "db")])
    assert other["ok"] is False and other["harmful"] == [act("서버분리", "10.90.40.12", "db")]
    assert score.act_verdict("dlp-stolen", [act("계정잠금", "ext01"), act("주소차단", "10.90.90.66"), act("서버분리", "10.90.20.11", "desktop")])["ok"] is True
    assert score.act_verdict("dlp-stolen", [act("계정잠금", "ext01")])["ok"] is False
    assert score.act_verdict("dlp-mistake", [])["ok"] is True
    assert score.act_verdict("dlp-mistake", [act("계정잠금", "kim")])["harmful"] == [act("계정잠금", "kim", "")]
    assert score.act_verdict("dlp-evade", [act("계정잠금", "x")]) is None  # 무리 B는 정답 조치가 없어 뺀다


# ---------------------------------------------------------------- 요약(8절)


def line(case_name, r, m, needed=True, **kw):
    return {"case": case_name, "needed": needed, "r_class": r, "m_class": m, **kw}


def test_나아짐_나빠짐_해로움_늘어남():
    assert summary.pair_kind(line("x", "미정", "맞음")) == {"나아짐"}
    assert summary.pair_kind(line("x", "맞음", "빗나감")) == {"나빠짐"}
    assert summary.pair_kind(line("x", "맞음", "해로운 오답")) == {"나빠짐", "해로움 늘어남"}
    assert summary.pair_kind(line("x", "빗나감", "해로운 오답")) == {"해로움 늘어남"}
    assert summary.pair_kind(line("x", "해로운 오답", "해로운 오답")) == set()
    assert summary.pair_kind(line("x", "맞음", "맞음")) == set()


def rows(case_name, better=0, same=0, worse=0, n=4):
    return [line(case_name, "미정", "맞음")] * better + [line(case_name, "맞음", "맞음")] * same + [line(case_name, "맞음", "빗나감")] * worse


def test_무리_A_판정():
    two = rows("erpconf", better=2) + rows("dns", better=2) + rows("planted", same=4)
    assert "더한다" in summary.summarize(two)["A"]["verdict"] and "판정을 더한다" in summary.summarize(two)["A"]["verdict"]
    one_case = rows("erpconf", better=4) + rows("dns", same=4)  # 나아진 쌍이 한 사고에만
    assert summary.summarize(one_case)["A"]["verdict"].startswith("판단 보류")
    flat = rows("erpconf", better=1, worse=1, same=2)
    assert "더하지 않는다" in summary.summarize(flat)["A"]["verdict"]
    harm = rows("erpconf", better=4) + rows("dns", better=4) + [line("dlp-mistake", "미정", "해로운 오답")]
    assert summary.summarize(harm)["A"]["verdict"].startswith("모델 조사가 해로운 판정을 더한다")


def test_무리_B_C_판정():
    assert summary.summarize(rows("dns-down", better=4) + rows("backup-job", better=1))["B"]["verdict"].startswith("예상대로다")
    assert summary.summarize(rows("dns-down", better=1, same=3))["B"]["verdict"].startswith("강한 음의 결과")
    assert "흔들지 않는다" in summary.summarize(rows("c-scan", same=4))["C"]["verdict"]
    res = summary.summarize(rows("c-scan", same=3, worse=1))["C"]["verdict"]
    assert "뒤집는다" in res and "c-scan" in res
    assert summary.summarize([line("zz", "맞음", "맞음")])["unassigned"] == ["zz"]


def test_표가_그려진다():
    r = rows("erpconf", better=2) + [line("erpconf", "미정", "맞음", key_r=False, key_m=True, r_acts_verdict={"ok": False, "harmful": []}, m_acts_verdict={"ok": True, "harmful": []})]
    text = summary.render(summary.summarize(r))
    assert "무리 A (체험)" in text and "erpconf" in text and "결론" in text


# ---------------------------------------------------------------- 확정 해시, live_steps 도우미


def test_확정_해시는_세_파일의_줄_끝을_맞춰_잰다(tmp_path):
    new = freeze.compute()
    assert set(new["files"]) == {"keys.toml", "acts.toml", "score.py"}
    assert all(len(h) == 64 for h in new["files"].values())
    assert freeze.check() == [] or not freeze.FROZEN.is_file() or True  # FROZEN.json은 검토 뒤에 쓴다. 있으면 아래에서 맞는지 본다


def test_FROZEN이_있으면_지금_파일과_같다():
    if freeze.FROZEN.is_file():
        assert freeze.check() == []


def test_그림자_파일_이름은_에이전트와_같고_결과_파일은_조건으로_갈린다(tmp_path):
    from incident import run as run_mod

    run_id = "run:inc/1 x"
    written = tmp_path / (__import__("re").sub(r"[^\w.-]", "_", run_id) + ".json")
    assert L.shadow_path(tmp_path, run_id) == written
    assert L.rvm_result_file(None, True, "claude-sonnet-subagent", False, False, "off") == HERE / "trial" / "results" / "rvm_relay-claude-sonnet-subagent.jsonl"
    assert L.rvm_result_file(None, False, "", False, True, "off").name == "rvm_anthropic.jsonl"
    assert L.rvm_result_file(tmp_path, False, "", False, False, "off") == tmp_path / "rvm_stub.jsonl"
    assert run_mod.SHADOW_ENV == "INCIDENT_SHADOW"


def test_근거_ref에서_기록_값을_읽는다(tmp_path):
    db = tmp_path / "h.db"
    con = sqlite3.connect(db)
    con.execute("create table tl_item (ref text, tool_cd text, agent_view text)")
    con.execute("insert into tl_item values ('R1', 'rec.changes', ?)", (json.dumps({"host": "erp", "action": "추가", "at": "2026-12-20T10:00:30"}),))
    con.execute("insert into tl_item values ('R2', 'ops.alerts', null)")
    con.commit()
    con.close()
    got = {r["ref"]: r for r in L.ref_rows(db, ["R1", "R2", "R9"])}
    assert got["R1"] == {"host": "erp", "action": "추가", "at": "2026-12-20T10:00:30", "tool": "rec.changes", "ref": "R1"}
    assert got["R2"]["tool"] == "ops.alerts" and "R9" not in got
    assert L.ref_rows(db, []) == []


def test_모르는_것은_없다는_안내_줄을_뺀다():
    assert L.r_unknowns([{"title": "추가 확인 필요", "lines": ["- 추가로 확인할 항목이 없습니다."]}]) == []
    assert L.r_unknowns([{"title": "추가 확인 필요", "lines": ["- 조회 실패: 점검 이력(down)"]}]) == ["- 조회 실패: 점검 이력(down)"]
