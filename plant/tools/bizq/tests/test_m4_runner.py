"""4차 측정 API 실행기·온톨로지 조회·검사기·채점기 시험(설계 AI 36, 8절 2단계). 가짜 클라이언트만 쓴다. 실제 API는 부르지 않는다."""

from __future__ import annotations

import json
import sys
from fractions import Fraction
from pathlib import Path

import pytest

BIZQ = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BIZQ))
sys.path.insert(0, str(BIZQ / "relay4"))
sys.path.insert(0, str(BIZQ / "relay3"))

import collect_m4  # noqa: E402
import onto  # noqa: E402
import onto_check  # noqa: E402
import run_m4  # noqa: E402
from run_m4 import FakeClient, _Obj  # noqa: E402

HAS_DB = (BIZQ / "db" / "erp.db").is_file()
needs_db = pytest.mark.skipif(not HAS_DB, reason="시드 DB가 없음(build_db.py)")

OK_SQL = "SELECT 1"
STATUS_SQL = "SELECT j.joint_no, j.status FROM mes.wd_joint j WHERE j.is_void = 0"


def use(i, name, inp):
    return _Obj(id=f"tu_{i}", type="tool_use", name=name, input=inp)


def resp(blocks, stop="tool_use", **usage):
    u = dict(input_tokens=100, output_tokens=50, cache_creation_input_tokens=0, cache_read_input_tokens=0)
    u.update(usage)
    return _Obj(content=blocks, stop_reason=stop, usage=_Obj(**u))


def text(t="답을 냈습니다"):
    return resp([_Obj(type="text", text=t)], stop="end_turn")


def go(client, tmp_path, qid="N11", cond="A2"):
    run = {"run_id": f"{qid}-{cond}-1", "id": qid, "cond": cond, "rep": 1}
    d = tmp_path / run["run_id"]
    return run_m4.run_one(client, run, "질문입니다", "시스템 글", d, client_kind="fake"), d


def review_users(client):
    """마지막 요청에 실린 메시지 가운데 검토 글을 가진 user 메시지 수."""
    n = 0
    for m in client.calls[-1]["messages"]:
        if m["role"] != "user":
            continue
        c = m["content"]
        if isinstance(c, str):
            n += run_m4.REVIEW_MSG in c
        else:
            n += any(isinstance(b, dict) and b.get("type") == "text" and run_m4.REVIEW_MSG in b["text"] for b in c)
    return n


# ───────────── 검토 단계 ─────────────

@needs_db
def test_review_after_end_turn(tmp_path):
    def script(n, kw):
        return [resp([use(0, "answer_sql", {"sql": OK_SQL})]), text(), text()][n]

    c = FakeClient(script)
    st, d = go(c, tmp_path)
    assert st["status"] == "end_turn" and st["requests"] == 3 and st["review_sent"] and st["answered"] and st["first_answered"]
    last = c.calls[2]["messages"][-1]
    assert last["role"] == "user" and last["content"] == run_m4.REVIEW_MSG  # A2는 검토 글만(온톨로지 검사 없음)
    assert (d / "answer_first.json").read_text(encoding="utf-8") == (d / "answer.json").read_text(encoding="utf-8")
    assert not (d / "onto_check.json").exists()
    assert review_users(c) == 1


@needs_db
def test_review_attached_to_tool_results_when_model_keeps_calling_tools(tmp_path):
    def script(n, kw):
        return [resp([use(0, "answer_sql", {"sql": "SELECT 1"})]),
                resp([use(1, "sql", {"sql": "SELECT 2"})]),
                resp([use(2, "answer_sql", {"sql": "SELECT 3"})]),
                text(), text()][n]

    c = FakeClient(script)
    st, d = go(c, tmp_path)
    # 두 번째 응답(도구 호출)의 결과 메시지에 도구 결과 뒤로 검토 글이 함께 실린다
    msg = c.calls[2]["messages"][4]
    assert msg["role"] == "user" and msg["content"][0]["type"] == "tool_result" and msg["content"][1]["type"] == "text"
    assert run_m4.REVIEW_MSG in msg["content"][1]["text"]
    assert review_users(c) == 1  # 검토는 한 번뿐이다(다시 낸 답 뒤 end_turn에서 또 보내지 않는다)
    assert st["status"] == "end_turn" and st["requests"] == 4
    first = json.loads((d / "answer_first.json").read_text(encoding="utf-8"))["final_sql"]
    final = json.loads((d / "answer.json").read_text(encoding="utf-8"))["final_sql"]
    assert first == "SELECT 1" and final == "SELECT 3"  # 첫 답과 최종 답을 따로 남긴다


@needs_db
def test_review_only_once_even_if_model_ends_twice(tmp_path):
    def script(n, kw):
        return [resp([use(0, "answer_sql", {"sql": OK_SQL})]), text(), resp([use(1, "answer_sql", {"sql": "SELECT 2"})]), text()][n]

    c = FakeClient(script)
    st, d = go(c, tmp_path)
    assert st["requests"] == 4 and review_users(c) == 1
    assert json.loads((d / "answer_first.json").read_text(encoding="utf-8"))["final_sql"] == OK_SQL
    assert json.loads((d / "answer.json").read_text(encoding="utf-8"))["final_sql"] == "SELECT 2"


@needs_db
def test_no_review_without_successful_answer(tmp_path):
    # 오류 SQL은 답으로 기록되지 않으므로 검토하지 않는다
    c = FakeClient(lambda n, kw: [resp([use(0, "answer_sql", {"sql": "SELECT nope FROM nowhere"})]), text()][n])
    st, d = go(c, tmp_path)
    assert st["requests"] == 2 and not st["review_sent"] and not st["first_answered"] and not (d / "answer_first.json").exists()
    # 답 없음도 검토하지 않는다
    c = FakeClient(lambda n, kw: [resp([use(0, "no_answer", {"reason": "x"})]), text()][n])
    st, _ = go(c, tmp_path / "b")
    assert st["requests"] == 2 and not st["review_sent"]
    # 답을 낸 뒤 no_answer로 바꾸면 검토하지 않는다
    c = FakeClient(lambda n, kw: [resp([use(0, "answer_sql", {"sql": OK_SQL})]), resp([use(1, "no_answer", {"reason": "x"})]), text()][n])
    st, d = go(c, tmp_path / "c")
    assert not st["review_sent"] and (d / "answer_first.json").exists()


@needs_db
def test_d_review_carries_onto_check(tmp_path):
    def script(n, kw):
        return [resp([use(0, "answer_sql", {"sql": STATUS_SQL})]), text(), text()][n]

    c = FakeClient(script)
    st, d = go(c, tmp_path, cond="D")
    last = c.calls[2]["messages"][-1]["content"]
    assert last.startswith(run_m4.REVIEW_MSG) and "온톨로지 검사:" in last and "코드값" in last and "mes.sy_code" in last
    oc = json.loads((d / "onto_check.json").read_text(encoding="utf-8"))
    assert oc["sql"] == STATUS_SQL and [a["kind"] for a in oc["alerts"]] == ["code"] and st["alerts"] == 1
    # 걸린 것이 없으면 그렇게 적는다
    clean = "SELECT j.joint_no FROM mes.wd_joint j WHERE j.is_void = 0"
    c = FakeClient(lambda n, kw: [resp([use(0, "answer_sql", {"sql": clean})]), text(), text()][n])
    st, d = go(c, tmp_path / "b", cond="D")
    assert c.calls[2]["messages"][-1]["content"].endswith("온톨로지 검사: 걸린 것 없음") and st["alerts"] == 0


@needs_db
def test_onto_check_failure_does_not_stop_run(tmp_path, monkeypatch):
    def boom(sql, columns=None):
        raise RuntimeError("검사기 고장")

    monkeypatch.setattr(run_m4.onto_check, "check", boom)
    c = FakeClient(lambda n, kw: [resp([use(0, "answer_sql", {"sql": OK_SQL})]), text(), text()][n])
    st, d = go(c, tmp_path, cond="D")
    assert st["review_sent"] and "검사기 고장" in json.loads((d / "onto_check.json").read_text(encoding="utf-8"))["error"]


# ───────────── D 도구 ─────────────

def test_d_concept_tools_and_limit(tmp_path):
    big = [use(i, "concept_search", {"text": "용접부"}) for i in range(41)]

    def script(n, kw):
        return [resp([use(100, "concept_get", {"id": "bq:WeldJoint"}), use(101, "concept_get", {"id": "없는id"}),
                      use(102, "concept_search", {"text": ""}), use(103, "concept_get", {"id": "WeldJoint", "x": 1})]),
                resp(big), text()][n]

    c = FakeClient(script)
    st, d = go(c, tmp_path, cond="D")
    res = c.calls[1]["messages"][2]["content"]
    assert "용접부(이음)" in res[0]["content"] and not res[0].get("is_error")
    assert res[1].get("is_error") and "맞는 개념이 없습니다" in res[1]["content"]
    assert not res[2].get("is_error")  # 빈 낱말은 오류가 아니라 '없음'
    assert res[3].get("is_error") and "도구 입력이 맞지 않습니다" in res[3]["content"]
    res2 = c.calls[2]["messages"][4]["content"]
    # 앞서 부른 조회(성공 3번) + 이번 37번까지 40번, 그 뒤는 거절
    assert [r.get("is_error") for r in res2].count(True) == 4 and "합쳐 40번까지" in res2[-1]["content"]
    log = [json.loads(x) for x in (d / "log.jsonl").read_text(encoding="utf-8").splitlines()]
    assert sum(1 for q in log if q["cmd"] == "concept_search" and not q["refused"]) + sum(1 for q in log if q["cmd"] == "concept_get" and not q["refused"]) == 40
    assert log[0]["cmd"] == "concept_get" and log[0]["args"] == ["bq:WeldJoint"] and set(log[0]) == {"time", "cmd", "args", "ok", "error", "rows", "refused"}
    assert sum(1 for q in log if q["refused"]) == 4 and st["tool_calls"] == 40


@needs_db
def test_look_limit_counts_concept_and_ask_tools_together(tmp_path):
    def script(n, kw):
        if n == 0:
            return resp([use(i, "concept_search", {"text": "용접"}) for i in range(20)])
        if n == 1:
            return resp([use(100 + i, "tables", {"system": "erp"}) for i in range(21)])
        return text()

    c = FakeClient(script)
    st, d = go(c, tmp_path, cond="D")
    res = c.calls[2]["messages"][4]["content"]
    assert [r.get("is_error") for r in res].count(True) == 1 and "합쳐 40번까지" in res[-1]["content"]
    assert [x for x in (d / "log.jsonl").read_text(encoding="utf-8").splitlines() if '"refused": true' in x]


def test_a2_has_no_concept_tools(tmp_path):
    c = FakeClient(lambda n, kw: [resp([use(0, "concept_get", {"id": "WeldJoint"})]), text()][n])
    go(c, tmp_path)
    assert [t["name"] for t in c.calls[0]["tools"]] == ["tables", "describe", "sample", "sql", "answer_sql", "no_answer"]
    assert "도구 입력이 맞지 않습니다" in c.calls[1]["messages"][2]["content"][0]["content"]
    c = FakeClient(lambda n, kw: text())
    go(c, tmp_path / "d", cond="D")
    assert [t["name"] for t in c.calls[0]["tools"]][-2:] == ["concept_search", "concept_get"]
    for t in c.calls[0]["tools"]:
        s = t["input_schema"]
        assert s["type"] == "object" and s["additionalProperties"] is False and set(s["required"]) <= set(s["properties"])


# ───────────── 온톨로지 조각·코드 이름 ─────────────

def test_concept_fragment_and_code_names():
    frag = onto.get("WeldJoint")
    assert frag.startswith("### 용접부(이음) (`WeldJoint`)") and "`mes.wd_joint` 키 joint_seq, 업무 번호 `joint_no`" in frag
    assert onto.get("bq:weldjoint") == frag  # 접두·대소문자 무시
    assert "이 클래스에 걸린 업무 정의" in frag and "(`ValidWeldJoint`" in frag
    # SQL 문장은 그대로 두고 바로 아래에 코드 이름을 덧붙인다
    failed = onto.get("FailedWeldJoint")
    assert "j.status = '4504006' AND j.is_void = 0\n```\n코드: j.status 4504006 = 불합격" in failed
    # 글 안의 값 옆에는 이름을 붙인다
    assert any("'3515001'(=피스)" in onto.get(c) for c in onto.class_ids())
    assert onto.get("없음") is None


def test_code_name_depends_on_system():
    assert onto.code_name("status_cd", "7003001", "erp") == "작성"
    assert onto.code_name("status_cd", "2001001", "pms") == "시작전"
    assert onto.code_name("status_cd", "7003001", "pms") is None  # 같은 묶음 번호도 시스템이 다르면 뜻이 다르다
    assert onto.code_name("status", "9999999", "mes") is None
    # 못 찾으면 그대로 둔다
    sql_block = "```sql\nSELECT * FROM mes.wd_joint j WHERE j.status = '9999999'\n```"
    assert onto.annotate(sql_block) == sql_block


def test_index_and_search_deterministic():
    idx = onto.build_index()
    assert len(onto.class_ids()) == 33 and len(onto.def_ids()) == 20
    for x in onto.class_ids() + onto.def_ids():
        assert f"- {x}: " in idx
    assert onto.search("wd_joint")[0]["id"] == "WeldJoint" or onto.search("wd_joint")[0]["kind"] == "정의"
    assert len(onto.search("용접")) == 5 and onto.search("용접") == onto.search("용접")
    assert [e["id"] for e in onto.search("ValidWeldJoint")][0] == "ValidWeldJoint"
    assert onto.search("zzzz없는낱말") == []


# ───────────── 프롬프트·요청 인자 ─────────────

@needs_db
def test_system_prompts():
    a, d = run_m4.build_system("A2"), run_m4.build_system("D")
    pa, pd = (run_m4.PROMPTS[c].read_text(encoding="utf-8").rstrip("\n") for c in ("A2", "D"))
    ctx = run_m4.run_m3.build_context_api("A")  # 35번 A와 같은 함수·같은 글
    assert a == pa + "\n\n" + ctx and d.startswith(pd + "\n\n" + ctx) and d.endswith(onto.build_index())
    assert "# 온톨로지 목차" in d and "# 온톨로지 목차" not in a and "# 참고 자료" not in d
    base = run_m4.run_m3.PROMPT.read_text(encoding="utf-8").rstrip("\n")
    assert pa.startswith(base) and "코드로 저장된 값은 코드표의 이름으로 냅니다" in pa and "내부 일련번호 대신 그 번호로 냅니다" in pa
    assert pd.startswith(pa) and "concept_get" in pd.replace(pa, "")
    assert run_m4.build_system("D") == d  # 같은 조건은 글자까지 같다(캐시)


@needs_db
def test_request_params(tmp_path):
    c = FakeClient(lambda n, kw: [resp([use(0, "answer_sql", {"sql": OK_SQL})]), text(), text()][n])
    go(c, tmp_path)
    assert len(c.calls) == 3
    for kw in c.calls:
        assert "temperature" not in kw and "top_p" not in kw and "top_k" not in kw and "tool_choice" not in kw
        assert kw["model"] == "claude-haiku-5-5" and kw["max_tokens"] == 16000
        assert kw["thinking"] == {"type": "adaptive"} and kw["output_config"] == {"effort": "medium"}
        assert kw["cache_control"] == {"type": "ephemeral"} and kw["system"] == "시스템 글"
        assert kw["messages"][0] == {"role": "user", "content": "질문입니다"}


def test_abort_after_40_requests(tmp_path):
    c = FakeClient(lambda n, kw: resp([use(n, "concept_search", {"text": "a"})]))
    st, d = go(c, tmp_path, cond="D")
    assert st["status"] == "중단" and st["requests"] == 40 and len(c.calls) == 40 and run_m4.is_done(d)


@pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
def test_refusal_and_max_tokens_recorded(tmp_path, stop):
    c = FakeClient(lambda n, kw: resp([_Obj(type="text", text="...")], stop=stop))
    st, d = go(c, tmp_path)
    assert st["status"] == stop and st["requests"] == 1 and not st["answered"] and not st["review_sent"]


def test_api_exception_leaves_run_unfinished(tmp_path):
    def script(n, kw):
        raise RuntimeError("가짜 장애")

    with pytest.raises(RuntimeError):
        go(FakeClient(script), tmp_path)
    d = tmp_path / "N11-A2-1"
    assert not run_m4.is_done(d) and "가짜 장애" in (d / "api.jsonl").read_text(encoding="utf-8")


# ───────────── 안전장치 ─────────────

def test_live_client_needs_flag_and_env(monkeypatch):
    assert isinstance(run_m4.make_client(False), FakeClient)  # 기본은 가짜
    with pytest.raises(run_m4.LiveNotAllowed):
        run_m4.make_client(True, env={})
    with pytest.raises(run_m4.LiveNotAllowed):
        run_m4.make_client(True, env={run_m4.LIVE_ENV: "0"})
    with pytest.raises(run_m4.LiveNotAllowed):
        run_m4.make_client(True, env={"BIZQ35_ALLOW_LIVE": "1"})  # 35번 환경 변수로는 열리지 않는다
    assert run_m4.LIVE_ENV == "BIZQ36_ALLOW_LIVE"
    monkeypatch.delenv(run_m4.LIVE_ENV, raising=False)
    with pytest.raises(SystemExit):
        run_m4.main(["--live", "--only", "N14-A2-1"])
    with pytest.raises(SystemExit):
        run_m4.main(["--fake", "--live"])


# ───────────── 순서·비용·옵션 ─────────────

def test_order_not_created_and_make_order_waits_for_m4(tmp_path, capsys):
    assert not run_m4.ORDER.exists() or run_m4.Q_M4.is_file()  # m4 질문 없이 순서 파일을 미리 만들지 않는다
    if not run_m4.Q_M4.is_file():
        assert run_m4.main(["--make-order", "--order", str(tmp_path / "o.json")]) == 1
        assert not (tmp_path / "o.json").exists()
    o = run_m4.make_order(parts=(1, 3))
    assert o["seed"] == 2026122136 and len(o["runs"]) == (24 + 44) * 2 * 5
    assert run_m4.make_order(parts=(1, 3)) == o  # 씨앗이 같으면 같은 순서
    for qid in {r["id"] for r in o["runs"]}:
        for c in ("A2", "D"):
            assert sorted(r["rep"] for r in o["runs"] if r["id"] == qid and r["cond"] == c) == [1, 2, 3, 4, 5]


def test_pilot_and_dev_runs_kept_apart():
    assert [r["run_id"] for r in run_m4.pilot_runs()] == ["N11-A2-1", "N11-D-1"]
    dev = run_m4.dev_runs()
    assert len(dev) == 48 and {r["id"] for r in dev} == set(run_m4.part_ids()[1]) and all(r["rep"] == 1 for r in dev)
    assert "N11" in run_m4.load_all_questions()


def test_cost_same_as_35():
    u = dict(input_tokens=50_000, output_tokens=10_000, cache_creation_input_tokens=20_000, cache_read_input_tokens=20_000)
    assert run_m4.cost_usd(u) == pytest.approx((50_000 * 0.10 + 10_000 * 0.50 + 20_000 * 0.125 + 20_000 * 0.01) / 1e6)


# ───────────── 온톨로지 검사기 ─────────────

def kinds(sql, columns=None):
    return [a["kind"] for a in onto_check.check(sql, columns)]


def test_check_code():
    assert kinds("SELECT j.joint_no, j.status FROM mes.wd_joint j WHERE j.is_void = 0") == ["code"]
    # 코드표를 이으면 알리지 않는다
    assert kinds("SELECT j.joint_no, c.code_name FROM mes.wd_joint j JOIN mes.sy_code c ON c.code_cd = j.status WHERE j.is_void = 0") == []
    # 코드로 거르기만 하고 출력하지 않으면 알리지 않는다
    assert "code" not in kinds("SELECT j.joint_no FROM mes.wd_joint j WHERE j.status = '4504006' AND j.is_void = 0")
    # 다른 시스템의 코드표는 소용없다
    assert "code" in kinds("SELECT j.status FROM mes.wd_joint j JOIN pms.sy_code c ON c.code_cd = j.status WHERE j.is_void = 0")


def test_check_seq():
    a = onto_check.check("SELECT w.wo_seq FROM mes.wo_workorder w")
    assert [x["kind"] for x in a] == ["seq"] and "erp_wo_no" in a[0]["text"]
    assert kinds("SELECT w.wo_seq, w.erp_wo_no FROM mes.wo_workorder w") == []  # 업무 번호도 함께 내면 알리지 않는다
    assert kinds("SELECT COUNT(w.wo_seq) FROM mes.wo_workorder w") == []  # 함수로 감싼 것은 보지 않는다
    assert kinds("SELECT unit_order FROM pms.mf_unit") == ["seq"]
    assert kinds("SELECT p.pjt_name FROM erp.pj_project p WHERE p.is_current = 1") == []


def test_check_def_alert_wording_and_scope():
    a = onto_check.check("SELECT COUNT(*) FROM mes.wd_joint j")
    assert [x["kind"] for x in a] == ["def"] and a[0]["text"].startswith("이런 정의가 있다: 유효 용접부") and "j.is_void = 0" in a[0]["text"]
    assert kinds("SELECT COUNT(*) FROM mes.wd_joint j WHERE j.is_void = 0") == []
    assert kinds("SELECT COUNT(*) FROM mes.wd_joint WHERE is_void=0") == []  # 별칭 유무와 공백은 상관없다
    assert kinds("SELECT COUNT(*) FROM mes.wo_workorder") == []  # 정의가 걸리지 않은 테이블
    for x in onto_check.check("SELECT j.joint_no FROM mes.wd_joint j WHERE j.status = '4504006'"):
        assert not any(w in x["text"] for w in ("하십시오", "넣으십시오", "하세요"))  # 명령조 금지


def test_check_join_and_robustness():
    a = onto_check.check("SELECT 1 FROM erp.da_cust c JOIN mes.md_workcenter w ON w.os_cust_seq = c.cust_seq")
    assert [x["kind"] for x in a] == ["join"]
    assert "join" not in kinds("SELECT 1 FROM erp.da_cust c JOIN erp.pj_project p ON p.cust_seq = c.cust_seq")  # 같은 시스템
    assert "join" not in kinds("SELECT 1 FROM erp.da_cust c JOIN mes.md_workcenter w ON w.os_cust_no = c.cust_no")
    for bad in ("", "SELEC nonsense (", "UPDATE x SET a=1", "SELECT * FROM (SELECT 1) t", "SELECT * FROM mes.nope_table"):
        assert isinstance(onto_check.check(bad), list)  # 풀지 못하면 알리지 않고 죽지도 않는다
    assert onto_check.format_alerts([]) == "온톨로지 검사: 걸린 것 없음"


# ───────────── 채점·판정 ─────────────

def test_decide_thresholds():
    D = collect_m4.decide
    assert D(Fraction(1, 5), Fraction(1, 100)) == "D가 낫다"
    assert D(Fraction(1, 5), Fraction(1, 20)) == "가를 수 없다"
    assert D(Fraction(-1, 5), Fraction(1, 100)) == "A2가 낫다"
    assert D(Fraction(-1, 5), Fraction(1, 5)) == "가를 수 없다"
    assert D(Fraction(9, 100), Fraction(1, 2)) == "같다" and D(Fraction(-9, 100), Fraction(1, 2)) == "같다"
    assert D(Fraction(1, 10), Fraction(1, 2)) == "가를 수 없다" and D(None, None) == "가를 수 없다"


def test_classify_wrong_branches():
    gold = {"columns": ["n", "s"], "rows": [["A", "합격"]]}
    naive = {"ok": True, "truncated": False, "columns": ["n", "s"], "rows": [["B", "합격"]]}
    C = collect_m4.classify_wrong
    assert C(gold, {"columns": ["n", "s"], "rows": [["B", "합격"]]}, naive) == "naive와 같음"
    assert C(gold, {"columns": ["n", "s"], "rows": [["A", "4504005"]]}, naive) == "코드값 미해석"
    assert C({"columns": ["n"], "rows": [["A"]]}, {"columns": ["n", "k"], "rows": [["A", 1], ["B", 0]]}, None) == "0·빈 행을 더함"
    assert C(gold, {"columns": ["n", "s"], "rows": [["C", "합격"]]}, naive) == "그 밖"
    assert C(gold, {"columns": ["n", "s"], "rows": [["B", "합격"]]}, None) == "그 밖"  # m2에는 naive가 없다


@needs_db
def test_collect_on_fake_runs(tmp_path):
    order = run_m4.make_order(parts=(1, 3))
    (tmp_path / "order.json").write_text(json.dumps(order, ensure_ascii=False), encoding="utf-8")
    runs = order["runs"][:40]
    run_m4.run_all(run_m4.FakeClient4(), runs, tmp_path / "runs", log=lambda *_: None)
    rep = collect_m4.collect(tmp_path, order_path=tmp_path / "order.json")
    assert rep["runs_collected"] == 40 and rep["clients"] == {"fake": 40} and rep["runs_expected"] == (24 + 44) * 10
    assert set(rep["by_cond"]) == {"A2", "D"} and rep["by_cond"]["A2"]["runs"] + rep["by_cond"]["D"]["runs"] == 40
    for k in ("part2_target16", "part2_trap8", "part3_all44", "part3_inside13", "part3_outside31", "part1_dev24"):
        assert k in rep
    assert rep["part2_target16"]["used"] == 0 and rep["part2_target16"]["verdict"] == "가를 수 없다"  # m4가 없으면 비어 있다
    for c in ("A2", "D"):
        assert set(rep["by_cond"][c]["review"]) == {"reviewed_runs", "맞음→틀림", "틀림→맞음", "그대로"}
        assert set(rep["by_cond"][c]["wrong_branches"]) == set(collect_m4.BRANCHES)
    assert rep["by_cond"]["D"]["per_run"]["concept"] > 0 and rep["by_cond"]["A2"]["per_run"]["concept"] == 0
    assert "[주의]" in collect_m4.summary(rep)
    # 이어 돌리기: 끝난 실행은 건너뛴다. status.json이 없는 흔적은 비우고 다시 한다
    assert run_m4.run_all(run_m4.FakeClient4(), runs, tmp_path / "runs", log=lambda *_: None) == []
    d = tmp_path / "runs" / runs[0]["run_id"]
    (d / "status.json").unlink()
    again = run_m4.run_all(run_m4.FakeClient4(), runs, tmp_path / "runs", log=lambda *_: None)
    assert [s["run_id"] for s in again] == [runs[0]["run_id"]]


def test_in_scope_list_is_the_13():
    assert collect_m4.IN_SCOPE == "N01 N09 N14 N16 N18 N20 N23 N24 N28 N34 N35 N39 N40".split()
