"""개념 질의 번역기와 조건 C 도구 시험(설계 AI 34, 3.3절).

질문은 쓰지 않는다. 시험 재료는 온톨로지에 있는 것(업무 정의 20개, 조인 길, 같은 개체 길)과 코드 값뿐이다.
기댓값은 번역기를 거치지 않고 온톨로지의 길·조건을 그대로 이은 SQL(안쪽 조인)로 따로 구한다.
"""

from __future__ import annotations

import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "semantic"))

import build_ask_c  # noqa: E402
import compile as sc  # noqa: E402
from sqltool import SqlTool  # noqa: E402

HAS_DB = (HERE / "db" / "erp.db").is_file()
pytestmark = pytest.mark.skipif(not HAS_DB, reason="시드 DB가 없음(build_db.py)")


@pytest.fixture(scope="module")
def cat():
    return sc.load_catalog()


@pytest.fixture(scope="module")
def tool():
    t = SqlTool(max_rows=1_000_000, timeout_sec=30)
    yield t
    t.close()


def run(cat, tool, q, include_key=False):
    r = sc.compile_query(q, cat, include_key=include_key)
    assert r["ok"], (q, r)
    x = tool.run_sql(r["sql"])
    assert x["ok"], (q, r["sql"], x)
    return x


def rej(cat, q) -> str:
    r = sc.compile_query(q, cat)
    assert not r["ok"], (q, r)
    assert r["reason_code"] in sc.REASON_CODES and r["error"]
    return r["reason_code"]


def name_of(cat, prop: str, code: str) -> str:
    for m in cat.data[prop]["maps"]:
        if m.get("code"):
            for c, n in m["code"]["values"]:
                if c == code:
                    return n
    raise KeyError((prop, code))


def keys_of(src: dict, alias: str) -> str:
    return ", ".join(f"{alias}.{k}" for k in src["key"])


# ---------------------------------------------------------------- 자료
def test_catalog_is_current(cat):
    """catalog.json이 지금 온톨로지·DB에서 만든 것과 같다(온톨로지를 바꾸고 다시 만들지 않으면 실패)."""
    sys.path.insert(0, str(HERE / "semantic"))
    import build_catalog

    fresh = json.loads(json.dumps(build_catalog.build(), ensure_ascii=False))
    assert fresh == cat.raw
    assert len(cat.defs) == 20 and len(cat.classes) == 33
    assert sum(len(o["maps"]) for o in cat.objects.values()) == 146
    assert sum(1 for l in cat.links if l["kind"] == "identity") == 20


# ---------------------------------------------------------------- 업무 정의 20개
def _def_query(cat, d):
    src = next(s for s in cat.sources(d["class"]) if d["system"] == s["system"] and set(s["key"]) <= set(d["columns"]))
    prop = next(p for p, dd in cat.data.items() if any(m["class"] == d["class"] and m["source"] == src["id"] for m in dd["maps"]))
    return src, {"from": d["class"], "definitions": [d["id"]], "select": [prop]}


@pytest.mark.parametrize("did", [d["id"] for d in sc.load_catalog().raw["definitions"]])
def test_definition_rows_match(cat, tool, did):
    """정의를 개념 질의(definitions)로 낸 행이 정의 SQL을 직접 돌린 행과 같다(바탕 키로 견줌)."""
    d = cat.defs[did]
    src, q = _def_query(cat, d)
    got = run(cat, tool, q, include_key=True)
    n_key = len(src["key"])
    got_keys = Counter(tuple(r[:n_key]) for r in got["rows"])
    if d["table"] == src["table"]:
        exp = tool.run_sql(f"SELECT {', '.join('d.' + k for k in src['key'])} FROM ({d['sql']}) AS d")
    else:  # 정의의 테이블이 다른 출처 테이블(같은 키)이거나 대응 밖의 테이블: 바탕 출처에 있는 개체만, 개체마다 한 번
        w = f" AND ({sc._qualify(src['where'], 'b', cat.tables[src['table']]['columns'])})" if src["where"] else ""
        on = " AND ".join(f"b.{k} = d.{k}" for k in src["key"])
        exp = tool.run_sql(f"SELECT DISTINCT {keys_of(src, 'b')} FROM {src['table']} AS b JOIN ({d['sql']}) AS d ON {on} WHERE 1 = 1{w}")
    assert exp["ok"], exp
    assert got_keys == Counter(tuple(r) for r in exp["rows"]), did
    # 정의의 테이블이 바탕 출처 테이블이면 정의 SQL의 행 수와도 같다
    if d["table"] == src["table"]:
        assert got["row_count"] == tool.run_sql(f"SELECT COUNT(*) FROM ({d['sql']})")["rows"][0][0]


def _where_forms(cat):
    """정의를 definitions 없이 속성 조건만으로 쓴 꼴. 쓸 수 없는 정의는 None(까닭은 보고에)."""
    n = lambda p, c: name_of(cat, p, c)  # noqa: E731
    return {
        "CurrentProjectRev": {"from": "Project", "system": "erp", "select": ["ident"]},
        "ValidWeldJoint": {"from": "WeldJoint", "where": [{"path": "isVoid", "op": "=", "value": False}], "select": ["ident"]},
        "NotStartedWeldJoint": {"from": "WeldJoint", "where": [{"path": "jointStatus", "op": "=", "value": n("jointStatus", "4504001")},
                                                               {"path": "isVoid", "op": "=", "value": False}], "select": ["ident"]},
        "AwaitingInspectionWeldJoint": {"from": "WeldJoint", "where": [{"path": "jointStatus", "op": "=", "value": n("jointStatus", "4504004")},
                                                                       {"path": "isVoid", "op": "=", "value": False}], "select": ["ident"]},
        "PassedWeldJoint": {"from": "WeldJoint", "where": [{"path": "jointStatus", "op": "=", "value": n("jointStatus", "4504005")},
                                                           {"path": "isVoid", "op": "=", "value": False}], "select": ["ident"]},
        "FailedWeldJoint": {"from": "WeldJoint", "where": [{"path": "jointStatus", "op": "=", "value": n("jointStatus", "4504006")},
                                                           {"path": "isVoid", "op": "=", "value": False}], "select": ["ident"]},
        "OpenInspectionRequirement": None,  # 요구 차수 = 이음의 지금 차수: 두 경로 값끼리의 비교
        "JointWithOpenInspection": None,  # 같은 비교가 '있음' 조건 안에 있음
        "WeldDoneJointRev": None,  # '진행 중인 패스가 없음'(여럿 쪽에 대한 부정)
        "ConfirmedInspection": {"from": "Inspection", "system": "mes", "where": [{"path": "inspStatus", "op": "=", "value": n("inspStatus", "5509002")}], "select": ["ident"]},
        "OpenNcrMes": {"from": "NonConformance", "system": "mes", "where": [{"path": "ncrDetailStep", "op": "!=", "value": n("ncrDetailStep", "5515011")}], "select": ["ncrNo"]},
        "OpenNcrPms": None,  # is_gone(ERP에서 없어짐)에 대응한 속성이 없음
        "OpenRepair": {"from": "Repair", "where": [{"path": "repairStatus", "op": "in", "value": [n("repairStatus", c) for c in ("4510001", "4510002", "4510003")]}],
                       "select": ["repairStatus"]},
        "UsableIdTag": {"from": "IdTag", "where": [{"path": "tagStatus", "op": "=", "value": n("tagStatus", "3511002")},
                                                   {"path": "tagOfIssue.recvStatus", "op": "!=", "value": n("recvStatus", "3509004")}], "select": ["ident"]},
        "WoDispatchedPastDue": None,  # 예정 종료일 > 납기일: 두 속성 값끼리의 비교
        "LatePoLine": None,  # 미납수량 계산·마지막 납품일 하위 질의
        "DelayedTaskPms": {"from": "WbsTask", "system": "pms", "where": [{"path": "@pms#2.taskStatus", "op": "=", "value": n("taskStatus", "3010003")}], "select": ["ident"]},
        "SlowTaskPms": {"from": "WbsTask", "system": "pms", "where": [{"path": "@pms#2.taskWorkStatus", "op": "=", "value": n("taskWorkStatus", "3020003")}], "select": ["ident"]},
        "DelayedProjectPms": None,  # 판정 행(기준일별)이 온톨로지에 대응되어 있지 않음
        "AtRiskUnit": {"from": "Unit", "system": "pms", "where": [{"path": "dueJudge", "op": "in", "value": [n("dueJudge", "5008003"), n("dueJudge", "5008004")]}], "select": ["ident"]},
    }


def test_definitions_as_property_conditions(cat, tool):
    """정의를 속성 조건만으로 쓸 수 있는 것은 definitions로 낸 것과 행이 같다. 쓸 수 없는 것은 7개다."""
    forms = _where_forms(cat)
    assert set(forms) == set(cat.defs)
    for did, q in forms.items():
        if q is None:
            continue
        d = cat.defs[did]
        src, qd = _def_query(cat, d)
        a = run(cat, tool, q, include_key=True)
        qd = dict(qd, system=src["id"])
        b = run(cat, tool, qd, include_key=True)
        n_key = len(src["key"])
        assert Counter(tuple(r[:n_key]) for r in a["rows"]) == Counter(tuple(r[:n_key]) for r in b["rows"]), did
    assert sum(q is None for q in forms.values()) == 7


# ---------------------------------------------------------------- 조인 길 146개(앞으로·거꾸로)
def _oracle_keys(cat, tool, m, fs, ts, end: str) -> set:
    """온톨로지의 길을 그대로 안쪽 조인으로 이어 이어지는 출발(end='from') 또는 도착(end='to') 개체의 키."""
    hops = m["hops"]
    if m["same_row"]:
        w = [f"x.{ts['ident']} IS NOT NULL"] if ts.get("ident") else []
        for s in (fs, ts):
            if s["where"]:
                w.append("(" + sc._qualify(s["where"], "x", cat.tables[s["table"]]["columns"]) + ")")
        r = tool.run_sql(f"SELECT DISTINCT {keys_of(fs, 'x')} FROM {fs['table']} AS x" + (" WHERE " + " AND ".join(w) if w else ""))
        return {tuple(x) for x in r["rows"]}
    k = len(hops)
    frm = []
    if m.get("from_header"):
        frm.append(f"{fs['table']} AS b JOIN {hops[0]['from']} AS t0 ON " + " AND ".join(f"b.{l} = t0.{r}" for l, r in fs["header_on"]))
        base = "b"
    else:
        frm.append(f"{hops[0]['from']} AS t0")
        base = "t0"
    for i, h in enumerate(hops):
        frm.append(f"JOIN {h['to']} AS t{i + 1} ON " + " AND ".join(f"t{i}.{a} = t{i + 1}.{b}" for a, b in zip(h["fcols"], h["tcols"])))
    w = []
    if m.get("where"):
        w.append(f"({m['where']})")
    if fs["where"]:
        w.append("(" + sc._qualify(fs["where"], base, cat.tables[fs["table"]]["columns"]) + ")")
    if ts["where"]:
        w.append("(" + sc._qualify(ts["where"], f"t{k}", cat.tables[ts["table"]]["columns"]) + ")")
    sel = keys_of(fs, base) if end == "from" else keys_of(ts, f"t{k}")
    r = tool.run_sql(f"SELECT DISTINCT {sel} FROM {' '.join(frm)}" + (" WHERE " + " AND ".join(w) if w else ""))
    assert r["ok"], r
    return {tuple(x) for x in r["rows"]}


def _groups(cat):
    """(관계, 출발 출처, 도착 출처) -> 길들. 한 출처에서 같은 출처로 가는 길이 여럿이면(이음 모재 A·B) 하나로 묶인다."""
    out: dict[tuple, list] = {}
    for name, o in cat.objects.items():
        for m in o["maps"]:
            out.setdefault((name, m["from_source"], m["to_source"]), []).append(m)
    return out


def test_all_object_paths_translate_and_run(cat, tool):
    groups = _groups(cat)
    assert sum(len(v) for v in groups.values()) == 146
    zero = []
    for (name, f_sid, t_sid), maps in groups.items():
        o = cat.objects[name]
        fs, ts = cat.source(o["domain"], f_sid), cat.source(o["range"], t_sid)
        # 앞으로: 관계의 개체가 있는 출발 개체 수
        got = run(cat, tool, {"from": o["domain"], "system": f_sid, "where": [{"path": f"{name}@{t_sid}", "op": "is not null"}],
                              "measures": [{"fn": "count"}]})["rows"][0][0]
        exp = set().union(*(_oracle_keys(cat, tool, m, fs, ts, "from") for m in maps))
        assert got == len(exp), (name, f_sid, t_sid)
        # 거꾸로: 그 관계로 가리켜지는 도착 개체 수
        got_r = run(cat, tool, {"from": o["range"], "system": t_sid, "where": [{"path": f"^{name}@{f_sid}", "op": "is not null"}],
                                "measures": [{"fn": "count"}]})["rows"][0][0]
        exp_r = set().union(*(_oracle_keys(cat, tool, m, fs, ts, "to") for m in maps))
        assert got_r == len(exp_r), ("^" + name, f_sid, t_sid)
        # 도착 클래스에서 끝나는 경로는 업무 번호를 낸다(업무 번호가 있을 때)
        if ts.get("ident"):
            run(cat, tool, {"from": o["domain"], "system": f_sid, "select": [f"{name}@{t_sid}"], "limit": 3})
        if got == 0:
            zero.append(name)
    # 고정 DB에서 0행인 길(check_ontology.py 경고와 같음)은 0행이다
    assert sorted(zero) == sorted(["parentPiece", "resultDefectType", "resultDefectType", "repairWeld"])


# ---------------------------------------------------------------- 같은 개체 길(시스템 사이 업무 번호)
def test_identity_paths_cross_systems(cat, tool):
    n = 0
    for l in cat.links:
        a, b = cat.source(l["class"], l["a"]), cat.source(l["class"], l["b"])
        m = {"hops": l["hops"], "where": l["where"], "same_row": False}
        for fs, ts, end in ((a, b, "from"), (b, a, "to")):
            got = run(cat, tool, {"from": l["class"], "system": fs["id"], "where": [{"path": f"@{ts['id']}", "op": "is not null"}],
                                  "measures": [{"fn": "count"}]})["rows"][0][0]
            assert got == len(_oracle_keys(cat, tool, m, a, b, end)), (l["class"], fs["id"], ts["id"])
            assert got > 0, (l["class"], fs["id"], ts["id"])
        # 다른 시스템의 속성을 끌어와 묶기
        prop = next(p for p, d in cat.data.items() if any(mm["class"] == l["class"] and mm["source"] == b["id"] for mm in d["maps"]))
        run(cat, tool, {"from": l["class"], "system": a["id"], "group_by": [f"@{b['id']}.{prop}"], "measures": [{"fn": "count"}]})
        n += l["kind"] == "identity"
    assert n == 20


def test_property_found_through_other_source(cat, tool):
    """지금 출처에 없는 속성은 같은 개체 길로 다른 출처에서 가져온다(ERP 호기에서 PMS 납기 판정)."""
    a = run(cat, tool, {"from": "Unit", "system": "erp", "select": ["unitNo", "dueJudge"], "order_by": ["unitNo"]})
    b = run(cat, tool, {"from": "Unit", "system": "pms", "select": ["unitNo", "dueJudge"], "order_by": ["unitNo"]})
    assert a["rows"] == b["rows"] and a["row_count"] == 8
    r = sc.compile_query({"from": "WeldJoint", "select": ["jointUnit.dueJudge"]}, cat)
    assert r["ok"] and "pms.mf_unit" in r["sql"] and "erp.pj_unit" not in r["sql"]  # 바로 가는 길을 고름


# ---------------------------------------------------------------- 부풀림
def test_fanout_rejected(cat, tool):
    assert rej(cat, {"from": "Project", "system": "erp", "where": [{"path": "^unitOfProject.unitName", "op": "is not null"}],
                     "measures": [{"fn": "sum", "path": "projectAmount"}]}) == "fanout"
    assert rej(cat, {"from": "Project", "system": "erp", "group_by": ["projectNo"],
                     "measures": [{"fn": "count_distinct", "path": "^unitOfProject"}, {"fn": "avg", "path": "^poProject.poAmount"}]}) == "fanout"
    assert rej(cat, {"from": "NonConformance", "system": "mes", "group_by": ["ncrTargetJoint"], "measures": [{"fn": "count", "path": "ncrNo"}]}) == "fanout"
    # 여럿 쪽 값의 합은 된다: 프로젝트별 발주 금액 = 발주 줄에서 프로젝트로 묶은 합
    a = run(cat, tool, {"from": "Project", "system": "erp", "group_by": ["projectNo"], "measures": [{"fn": "sum", "path": "^poProject.poAmount", "as": "amt"}],
                        "where": [{"path": "^poProject", "op": "is not null"}], "order_by": ["projectNo"]})
    b = run(cat, tool, {"from": "PurchaseOrderLine", "group_by": ["poProject"], "measures": [{"fn": "sum", "path": "poAmount", "as": "amt"}],
                        "where": [{"path": "poProject", "op": "is not null"}], "order_by": ["poProject"]})
    assert a["rows"] == b["rows"] and a["rows"]
    # 여럿 조인이 있어도 count(경로 없음)는 바탕 개체 수
    c = run(cat, tool, {"from": "Project", "system": "erp", "where": [{"path": "^unitOfProject", "op": "is not null"}], "measures": [{"fn": "count"}]})
    d = run(cat, tool, {"from": "Unit", "system": "erp", "measures": [{"fn": "count_distinct", "path": "unitOfProject"}]})
    assert c["rows"] == d["rows"]
    # measures 없는 select도 바탕 개체마다 한 행
    e = run(cat, tool, {"from": "Project", "system": "erp", "select": ["projectNo"], "where": [{"path": "^unitOfProject", "op": "is not null"}]})
    assert e["row_count"] == c["rows"][0][0]


def test_one_or_many(cat):
    o = cat.objects
    assert all(o["unitOfProject"]["maps"][0]["fwd_one"])  # 지금 차수 조건 아래 프로젝트는 하나
    assert not all(o["unitOfProject"]["maps"][0]["rev_one"])  # 프로젝트의 호기는 여럿
    assert not all(o["ndeJoint"]["maps"][0]["rev_one"])  # 이음의 판독 결과는 (시드에서 겹치지 않아도) 여럿
    assert all(o["taskState"]["maps"][0]["fwd_one"]) and all(o["taskState"]["maps"][0]["rev_one"])


# ---------------------------------------------------------------- 거절
def test_unknown_names_rejected(cat):
    assert rej(cat, {"from": "Nothing", "select": ["ident"]}) == "unknown_class"
    assert rej(cat, {"from": "Welder", "select": ["stamp_no"]}) == "unknown_property"  # 컬럼 이름은 속성이 아님
    assert rej(cat, {"from": "Welder", "select": ["welderPerson.worker_name"]}) == "unknown_property"
    assert rej(cat, {"from": "WeldJoint", "select": ["projectName"]}) == "not_on_class"
    assert rej(cat, {"from": "WeldJoint", "select": ["unitOfProject"]}) == "not_on_class"
    assert rej(cat, {"from": "Employee", "select": ["empNo"]}) == "system_required"
    assert rej(cat, {"from": "Employee", "system": "xyz", "select": ["empNo"]}) == "unknown_source"
    assert rej(cat, {"from": "WeldJoint", "definitions": ["NoSuchDef"], "select": ["ident"]}) == "unknown_definition"
    assert rej(cat, {"from": "WeldJoint", "definitions": ["OpenRepair"], "select": ["ident"]}) == "definition_mismatch"
    assert rej(cat, {"from": "NonConformance", "system": "erp", "definitions": ["OpenNcrMes"], "select": ["ncrNo"]}) == "definition_mismatch"
    assert rej(cat, {"from": "WeldJoint", "where": [{"path": "jointStatus", "op": "=", "value": "없는상태"}], "select": ["ident"]}) == "unknown_value"
    assert rej(cat, {"from": "WeldRecord", "select": ["ident"]}) == "no_ident"
    assert rej(cat, {"from": "WeldJoint", "select": ["ident"], "filters": []}) == "bad_shape"
    assert rej(cat, {"from": "WeldJoint", "where": [{"path": "jointNo", "op": "regexp", "value": "x"}], "select": ["ident"]}) == "bad_op"
    assert rej(cat, {"from": "WeldJoint"}) == "bad_shape"
    assert rej(cat, {"from": "WeldJoint", "group_by": ["jointStatus"], "select": ["jointNo"], "measures": [{"fn": "count"}]}) == "bad_shape"
    assert rej(cat, {"from": "WeldJoint", "measures": [{"fn": "median", "path": "thicknessMm"}]}) == "bad_shape"
    assert rej(cat, {"from": "WeldJoint", "select": ["jointNo.code"]}) == "bad_shape"
    assert rej(cat, {"from": "WeldJoint", "select": ["jointNo; DROP TABLE x"]}) == "bad_shape"
    assert sc.compile_query("{not json", cat)["reason_code"] == "bad_json"


def test_no_writes(cat, tool):
    """번역 결과는 언제나 SELECT 한 문장이고, 값은 글자로 묶여 SQL로 새지 않는다."""
    evil = "x'; DELETE FROM mes.wd_joint; --"
    r = sc.compile_query({"from": "WeldJoint", "where": [{"path": "jointNo", "op": "=", "value": evil}], "select": ["jointNo"]}, cat)
    assert r["ok"] and r["sql"].startswith("SELECT ") and "'x''; DELETE" in r["sql"]
    x = tool.run_sql(r["sql"])
    assert x["ok"] and x["row_count"] == 0
    r = sc.compile_query({"from": "WeldJoint", "measures": [{"fn": "count", "as": 'n"; DROP TABLE t; --'}]}, cat)
    assert r["ok"] and tool.run_sql(r["sql"])["ok"]
    assert tool.run_sql("SELECT COUNT(*) FROM mes.wd_joint")["rows"][0][0] == 170
    assert rej(cat, {"from": "WeldJoint", "select": ["jointNo"], "limit": "1; DROP"}) == "bad_shape"
    # 읽기 전용 도구의 방어는 그대로(번역기를 거치지 않은 쓰기도 막힘)
    assert not tool.run_sql("DELETE FROM mes.wd_joint")["ok"]


# ---------------------------------------------------------------- 코드·업무 번호
def test_code_names_in_and_out(cat, tool):
    passed = name_of(cat, "jointStatus", "4504005")
    a = run(cat, tool, {"from": "WeldJoint", "where": [{"path": "jointStatus", "op": "=", "value": passed}], "measures": [{"fn": "count"}]})
    b = run(cat, tool, {"from": "WeldJoint", "where": [{"path": "jointStatus.code", "op": "=", "value": "4504005"}], "measures": [{"fn": "count"}]})
    assert a["rows"] == b["rows"] and a["rows"][0][0] > 0
    g = run(cat, tool, {"from": "WeldJoint", "group_by": ["jointStatus", "jointStatus.code"], "measures": [{"fn": "count"}]})
    names = {n for _c, n in next(m for m in cat.data["jointStatus"]["maps"] if m.get("code"))["code"]["values"]}
    for name, code, _n in g["rows"]:
        assert name in names and name_of(cat, "jointStatus", code) == name
    # in·not in도 이름으로
    c = run(cat, tool, {"from": "WeldJoint", "where": [{"path": "jointStatus", "op": "not in", "value": [passed]}], "measures": [{"fn": "count"}]})
    t = run(cat, tool, {"from": "WeldJoint", "measures": [{"fn": "count"}]})
    assert a["rows"][0][0] + c["rows"][0][0] == t["rows"][0][0]


def test_business_number_output(cat, tool):
    a = run(cat, tool, {"from": "Unit", "system": "erp", "select": ["unitOfProject"], "order_by": ["unitOfProject"]})
    b = run(cat, tool, {"from": "Unit", "system": "erp", "select": ["unitOfProject.projectNo"], "order_by": ["unitOfProject.projectNo"]})
    assert a["rows"] == b["rows"] and a["rows"][0][0]
    # 품목의 업무 번호는 품번(내부 일련번호가 아님)
    c = run(cat, tool, {"from": "WeldJoint", "select": ["jointItem"], "limit": 5})
    d = run(cat, tool, {"from": "WeldJoint", "select": ["jointItem.itemNo"], "limit": 5})
    assert c["rows"] == d["rows"] and all(isinstance(r[0], str) for r in c["rows"])
    r = sc.compile_query({"from": "WeldJoint", "select": ["jointItem"]}, cat)
    assert "item_no" in r["sql"] and "AS \"jointItem\"" in r["sql"]


def test_query_shape_features(cat, tool):
    x = run(cat, tool, {"from": "WeldJoint", "definitions": ["ValidWeldJoint"], "group_by": ["jointWorkOrder"],
                        "measures": [{"fn": "count", "as": "n"}, {"fn": "max", "path": "thicknessMm"}, {"fn": "min", "path": "weldedAt"}],
                        "order_by": [{"path": "n", "dir": "desc"}], "limit": 3})
    assert x["columns"] == ["jointWorkOrder", "n", "max(thicknessMm)", "min(weldedAt)"] and x["row_count"] == 3
    assert x["rows"][0][1] >= x["rows"][1][1] >= x["rows"][2][1]
    y = run(cat, tool, {"from": "WeldJoint", "where": [{"path": "thicknessMm", "op": "between", "value": [0, 1000]},
                                                       {"path": "jointLocation", "op": "like", "value": "%"},
                                                       {"path": "pwhtDoneAt", "op": "is null"}], "measures": [{"fn": "count"}]})
    assert y["rows"][0][0] > 0
    z = run(cat, tool, {"from": "Employee", "system": "erp", "group_by": ["empDept.deptName"], "measures": [{"fn": "count"}]})
    assert sum(r[1] for r in z["rows"]) == run(cat, tool, {"from": "Employee", "system": "erp", "measures": [{"fn": "count"}]})["rows"][0][0]


# ---------------------------------------------------------------- 묶은 ask.py
def ask(d: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(d / "ask.py"), *args], cwd=d, capture_output=True, text=True,
                          encoding="utf-8", env={"PYTHONIOENCODING": "utf-8", "SYSTEMROOT": "C:/Windows"})


@pytest.fixture()
def cdir(tmp_path):
    d = tmp_path / "01-T1-C"
    d.mkdir()
    (d / "ask.py").write_text(build_ask_c.build_ask_c_py(HERE / "db", "T1"), encoding="utf-8", newline="\n")
    return d


def _log(d: Path) -> list[dict]:
    return [json.loads(x) for x in (d / "log.jsonl").read_text(encoding="utf-8").splitlines() if x.strip()]


def test_bundled_tool_commands(cdir):
    src = (cdir / "ask.py").read_text(encoding="utf-8")
    assert "wd_joint" not in src and "pj_project" not in src  # 대응은 압축해 품어서 글로 보이지 않는다
    assert "import rdflib" not in src and "tomllib" not in src
    r = ask(cdir, "classes")
    assert r.returncode == 0 and '"WeldJoint"' in r.stdout
    r = ask(cdir, "describe-class", "WeldJoint")
    assert r.returncode == 0, r.stderr
    out = json.loads(r.stdout)
    assert out["class"] == "WeldJoint" and out["properties"] and out["relations"] and out["definitions"]
    for col in ("joint_seq", "wd_joint", "is_void", "status"):  # 컬럼·테이블 이름 칸은 없다
        assert f'"{col}"' not in r.stdout
    r = ask(cdir, "sample", "WeldJoint", "3")
    assert r.returncode == 0 and json.loads(r.stdout)["samples"][0]["row_count"] == 3 and "SELECT" not in r.stdout
    r = ask(cdir, "sample", "Employee", "2", "pms")
    assert r.returncode == 0 and len(json.loads(r.stdout)["samples"]) == 1
    q = json.dumps({"from": "WeldJoint", "definitions": ["PassedWeldJoint"], "measures": [{"fn": "count"}]}, ensure_ascii=False)
    r = ask(cdir, "query", q)
    out = json.loads(r.stdout)
    assert r.returncode == 0 and out["rows"] == [[77]] and out["sql"].startswith("SELECT")
    r = ask(cdir, "query", '{"from": "WeldJoint", "select": ["nope"]}')
    assert r.returncode == 1 and json.loads(r.stdout)["reason_code"] == "unknown_property"
    r = ask(cdir, "answer-query", q)
    assert r.returncode == 0 and "SELECT" in r.stdout
    ans = json.loads((cdir / "answer.json").read_text(encoding="utf-8"))
    assert set(ans) == {"id", "final_sql"} and ans["id"] == "T1" and ans["final_sql"] == out["sql"]
    r = ask(cdir, "answer-query", '{"from": "Nope"}')  # 거절된 답은 앞의 답을 지우지 않는다
    assert r.returncode == 1 and json.loads((cdir / "answer.json").read_text(encoding="utf-8")) == ans
    r = ask(cdir, "sql", "SELECT 1")  # SQL 명령은 없다
    assert r.returncode == 2
    r = ask(cdir, "no-answer", "자료 없음")
    assert json.loads((cdir / "answer.json").read_text(encoding="utf-8")) == {"id": "T1", "no_answer": True, "reason": "자료 없음"}
    log = _log(cdir)
    assert [x["cmd"] for x in log] == ["classes", "describe-class", "sample", "sample", "query", "query", "answer-query", "answer-query", "no-answer"]
    assert log[4]["sql"] == out["sql"] and log[5]["reason_code"] == "unknown_property" and log[7]["reason_code"] == "unknown_class"
    assert all(set(x) >= {"time", "cmd", "args", "ok", "error", "rows", "refused"} for x in log)


def test_bundled_tool_limits(cdir):
    q = '{"from": "Welder", "measures": [{"fn": "count"}]}'
    for _ in range(15):
        assert ask(cdir, "query", q).returncode == 0
    r = ask(cdir, "query", q)
    assert r.returncode == 1 and "15번" in r.stdout
    assert ask(cdir, "answer-query", q).returncode == 0  # answer-query는 A·B의 answer-sql처럼 세지 않는다
    with (cdir / "log.jsonl").open("a", encoding="utf-8") as f:
        for _ in range(40):
            f.write(json.dumps({"cmd": "describe-class", "args": ["Welder"], "ok": True, "refused": False}) + "\n")
    r = ask(cdir, "classes")
    assert r.returncode == 1 and "40번" in r.stdout
    log = _log(cdir)
    assert log[15]["refused"] and log[-1]["refused"]
    assert sum(1 for x in log if x["cmd"] == "query" and not x["refused"]) == 15
