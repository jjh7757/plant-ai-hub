"""spec.py와 근거 찾기로 core.ttl·mapping.toml·codes.toml·definitions.toml을 쓴다(작성용, 저장소 밖)."""
from __future__ import annotations

import json
import re
import sqlite3
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from evidence import ROOT, E, doc_col, doc_head, find, model_col, model_head, seed_major, sha, lines_of  # noqa: E402
import spec  # noqa: E402

BQ = ROOT / "plant/tools/bizq"
OUT = BQ / "ontology"
SCHEMA = {}
for line in (BQ / "schema/schema.jsonl").read_text(encoding="utf-8").splitlines():
    r = json.loads(line)
    SCHEMA[f"{r['system']}.{r['table']}"] = r
DB = sqlite3.connect("file::memory:", uri=True)
for s in ("erp", "mes", "pms"):
    DB.execute(f"ATTACH DATABASE ? AS {s}", ((BQ / "db" / f"{s}.db").as_uri() + "?mode=ro",))

PROBLEMS: list[str] = []


def coltype(table: str, col: str) -> str:
    for c in SCHEMA[table]["columns"]:
        if c["name"] == col:
            return c["type"]
    PROBLEMS.append(f"컬럼 없음 {table}.{col}")
    return "?"


def xsd(t: str) -> str:
    t = t.upper()
    if t.startswith(("INTEGER", "SMALLINT", "BIGINT")):
        return "xsd:integer"
    if t.startswith("NUMERIC"):
        return "xsd:decimal"
    if t == "DATE":
        return "xsd:date"
    if t == "DATETIME":
        return "xsd:dateTime"
    if t == "BOOLEAN":
        return "xsd:boolean"
    return "xsd:string"


def col_ev(table: str, col: str) -> tuple[dict, str]:
    s, t = table.split(".")
    d = doc_col(s, t, col)
    if d:
        return d
    mm = model_col(s, t, col)
    if mm:
        return mm
    PROBLEMS.append(f"근거 없음 {table}.{col}")
    return {"source": "", "lines": "", "checked": ""}, ""


def table_ev(table: str) -> tuple[dict, str]:
    s, t = table.split(".")
    h = doc_head(s, t)
    if h:
        return h
    mh = model_head(s, t)
    if mh:
        return mh, ""
    PROBLEMS.append(f"테이블 근거 없음 {table}")
    return {"source": "", "lines": "", "checked": ""}, ""


def ev_of(x) -> dict:
    """(path, pattern[, span]) 또는 dict."""
    if isinstance(x, dict):
        return x
    path, pat, *rest = x
    return find(path, pat, span=rest[0] if rest else 1)


def auto_comment(line: str) -> str:
    """설계서 표 줄 `| 컬럼 | 형식 | 화면 항목명 | 설명 |`에서 화면 항목명과 설명. 모델 줄이면 # 뒤."""
    if line.startswith("|"):
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        name = cells[2] if len(cells) > 2 else ""
        desc = cells[3] if len(cells) > 3 else ""
        name = name.replace("**", "")
        out = []
        if name and name != "—":
            out.append(f"화면 항목명 '{name}'")
        if desc:
            out.append(desc)
        return ". ".join(out)
    if "#" in line:
        return line.split("#", 1)[1].strip()
    return ""


# ---------------------------------------------------------------- 작은 TOML 쓰개
def tq(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    if isinstance(v, list):
        return "[" + ", ".join(tq(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{ " + ", ".join(f"{k} = {tq(x)}" for k, x in v.items()) + " }"
    s = str(v).replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
    return f'"{s}"'


def table_block(name: str, d: dict) -> str:
    lines = [f"[[{name}]]"]
    for k, v in d.items():
        if v is None or v == [] or v == "":
            continue
        lines.append(f"{k} = {tq(v)}")
    return "\n".join(lines)


def evfields(e: dict, also: list[dict] | None = None) -> dict:
    out = {"source": e["source"], "lines": e["lines"], "checked": e["checked"]}
    if also:
        out["also"] = [{"source": a["source"], "lines": a["lines"], "checked": a["checked"]} for a in also]
    return out


# ---------------------------------------------------------------- 클래스
cls_by_id = {c[0]: c for c in spec.CLASSES}
class_maps = []
class_ev = {}
for cid, label, group, comment, maps in spec.CLASSES:
    first = None
    for mp in maps:
        e, _ = table_ev(mp["table"])
        first = first or e
        if mp["table"] not in SCHEMA:
            PROBLEMS.append(f"테이블 없음 {mp['table']}")
        row = {"class": f"bq:{cid}", "table": mp["table"], "key": mp["key"], "ident": mp["ident"], "where": mp["where"]}
        if mp["header"]:
            ht, on = mp["header"]
            row["header"] = ht
            row["header_on"] = [f"{a} = {b}" for a, b in on]
        class_maps.append({**row, **evfields(e)})
    class_ev[cid] = first

# ---------------------------------------------------------------- 데이터 속성
data_maps = []
data_props = {}
code_cols = []  # (system, table, column, prop id)
for dd in spec.DATA:
    cid = dd["cls"]
    allowed = set()
    for mp in cls_by_id[cid][4]:
        allowed.add(mp["table"])
        if mp["header"]:
            allowed.add(mp["header"][0])
    first_ev, first_line, rng = None, "", None
    for table, col in dd["cols"]:
        if table not in allowed:
            PROBLEMS.append(f"데이터 속성 {dd['id']}: {table}은 {cid}의 대응 테이블이 아님")
        t = coltype(table, col)
        e, line = col_ev(table, col)
        first_ev = first_ev or e
        first_line = first_line or line
        rng = rng or xsd(t)
        is_code = t == "CHAR(7)"
        data_maps.append({"property": f"bq:{dd['id']}", "class": f"bq:{cid}", "table": table, "column": col, "type": t,
                          "code": is_code or None, **evfields(e)})
        if is_code:
            code_cols.append((table, col, dd["id"]))
    comment = dd["comment"] or auto_comment(first_line)
    data_props[dd["id"]] = dict(cls=cid, label=dd["label"], comment=comment, range=rng, ev=first_ev)

# ---------------------------------------------------------------- 객체 속성
fk_index = set()
for t, r in SCHEMA.items():
    sysn = t.split(".")[0]
    for fk in r["foreign_keys"]:
        fk_index.add((t, tuple(fk["columns"]), f"{sysn}.{fk['ref_table']}", tuple(fk["ref_columns"])))

object_maps = []
object_props = {}
for oo in spec.OBJECTS:
    first = None
    for pth in oo["paths"]:
        hops = pth["hops"]
        systems = {h[0].split(".")[0] for h in hops} | {h[2].split(".")[0] for h in hops}
        if not hops:
            kind = "같은 행"
            e = class_ev[oo["domain"]]
        elif len(systems) > 1:
            kind = "업무 번호로 잇는 길(시스템 사이)"
        elif all((h[0], tuple(h[1]), h[2], tuple(h[3])) in fk_index for h in hops):
            kind = "선언된 외래 키"
        else:
            kind = "외래 키 선언 없음(설계서·코드에서 찾은 길)"
        if hops:
            if pth["ev"]:
                e = ev_of(pth["ev"])
            else:
                h0 = hops[0]
                e, _ = col_ev(h0[0], h0[1][0])
                # 시스템 안의 길이고 첫 칸 근거가 대상 테이블을 말하지 않으면 모델 줄 주석을 본다
                s0, t0 = h0[0].split(".")
                mm = model_col(s0, t0, h0[1][0])
                if mm and h0[2].split(".")[1] in mm[1]:
                    e = mm[0]
            for h in hops:
                for c in h[1]:
                    coltype(h[0], c)
                for c in h[3]:
                    coltype(h[2], c)
        first = first or e
        object_maps.append({"property": f"bq:{oo['id']}", "domain": f"bq:{oo['domain']}", "range": f"bq:{oo['range']}", "kind": kind,
                            "path": [f"{h[0]}({', '.join(h[1])}) -> {h[2]}({', '.join(h[3])})" for h in hops],
                            "where": pth["where"], **evfields(e)})
    object_props[oo["id"]] = dict(label=oo["label"], domain=oo["domain"], range=oo["range"], comment=oo["comment"], ev=first)

identity_maps = []
for cid, hops, where, evx in spec.IDENTITY:
    e = ev_of(evx)
    identity_maps.append({"class": f"bq:{cid}", "path": [f"{h[0]}({', '.join(h[1])}) -> {h[2]}({', '.join(h[3])})" for h in hops],
                          "where": where, **evfields(e)})

# ---------------------------------------------------------------- core.ttl
def lit(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def ev_ttl(e: dict) -> str:
    return f'    bq:source {lit(e["source"])} ;\n    bq:lines {lit(e["lines"])} ;\n    bq:checked {lit(e["checked"])}'


ttl = ["""@prefix bq: <https://plant.example/bizq#> .
@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdf: <http://www.w3.org/1999/02/22-rdf-syntax-ns#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

# 업무 질의 온톨로지(설계 docs/설계/50-AI/33-업무-질의와-온톨로지.md 4절).
# 클래스와 속성의 뜻만 담습니다. 테이블·컬럼 대응은 mapping.toml, 코드 값은 codes.toml, 업무 정의는 definitions.toml에 있습니다.
# 모든 항목에 근거(bq:source 저장소 뿌리 기준 경로, bq:lines 줄, bq:checked 줄 끝을 \\n으로 맞춘 파일 SHA-256)를 답니다. check_ontology.py가 확인합니다.

<https://plant.example/bizq> a owl:Ontology ;
    rdfs:label "ERP·MES·PMS 업무 질의 온톨로지"@ko ;
    rdfs:comment "발전 설비 제작사의 ERP·MES·PMS 업무(생산, 용접·검사·부적합, 자재, 사업, 구매, 사람)의 핵심 개념과 관계를 정의합니다. 질문을 보기 전에 스키마·코드·설계서만 보고 썼습니다."@ko .

bq:source a owl:AnnotationProperty ; rdfs:label "근거 파일"@ko ; rdfs:comment "저장소 뿌리 기준 경로입니다."@ko .
bq:lines a owl:AnnotationProperty ; rdfs:label "근거 줄"@ko ; rdfs:comment "근거 파일의 줄 번호(시작-끝)입니다."@ko .
bq:checked a owl:AnnotationProperty ; rdfs:label "근거 확인 해시"@ko ; rdfs:comment "근거를 확인했을 때 파일의 SHA-256(줄 끝을 \\n으로 맞춘 값)입니다."@ko .
bq:group a owl:AnnotationProperty ; rdfs:label "업무 묶음"@ko .
"""]
for cid, label, group, comment, maps in spec.CLASSES:
    ttl.append(f"bq:{cid} a owl:Class ;\n    rdfs:label {lit(label)}@ko ;\n    rdfs:comment {lit(comment)}@ko ;\n    bq:group {lit(group)}@ko ;\n{ev_ttl(class_ev[cid])} .\n")
for pid, dp in data_props.items():
    c = f"    rdfs:comment {lit(dp['comment'])}@ko ;\n" if dp["comment"] else ""
    ttl.append(f"bq:{pid} a owl:DatatypeProperty ;\n    rdfs:label {lit(dp['label'])}@ko ;\n{c}    rdfs:domain bq:{dp['cls']} ;\n    rdfs:range {dp['range']} ;\n{ev_ttl(dp['ev'])} .\n")
for pid, op in object_props.items():
    c = f"    rdfs:comment {lit(op['comment'])}@ko ;\n" if op["comment"] else ""
    ttl.append(f"bq:{pid} a owl:ObjectProperty ;\n    rdfs:label {lit(op['label'])}@ko ;\n{c}    rdfs:domain bq:{op['domain']} ;\n    rdfs:range bq:{op['range']} ;\n{ev_ttl(op['ev'])} .\n")
(OUT / "core.ttl").write_text("\n".join(ttl), encoding="utf-8", newline="\n")

# ---------------------------------------------------------------- mapping.toml
mp_lines = ["""# 업무 질의 온톨로지의 테이블 대응(R2RML 꼴). core.ttl의 클래스·속성이 어느 시스템·테이블·컬럼에 있는지 적습니다.
#
# [[class_map]]   클래스 하나가 대응하는 테이블. key = 행을 가르는 컬럼, ident = 사람과 다른 시스템이 부르는 업무 번호,
#                 where = 이 클래스에 드는 행의 조건, header·header_on = 머리 테이블과 잇는 컬럼(명세 행이 개체일 때).
#                 한 클래스가 여러 시스템에 대응하면 여러 줄이고, 같은 개체는 [[identity]]의 길로 잇습니다.
# [[data_map]]    데이터 속성 하나가 대응하는 컬럼. code = true면 코드 컬럼이고 값은 codes.toml에 있습니다.
# [[object_map]]  객체 속성의 조인 길. path의 각 칸은 "시스템.테이블(컬럼) -> 시스템.테이블(컬럼)"이고 차례로 t0, t1, t2 … 별칭이 붙습니다.
#                 where는 그 별칭으로 쓴 조건입니다. kind는 길의 출처(선언된 외래 키 / 외래 키 선언 없음 / 시스템 사이 업무 번호)입니다.
#                 MES는 외래 키를 하나도 선언하지 않았고 ERP·PMS도 일부만 선언했습니다. 선언되지 않은 길은 설계서·모델 코드에서 찾아 적었습니다.
# [[identity]]    시스템이 다른 두 테이블의 같은 개체를 잇는 길(업무 번호).
# 모든 항목의 근거: source(저장소 뿌리 기준 경로), lines, checked(줄 끝을 \\n으로 맞춘 파일 SHA-256). also는 덧붙인 근거입니다.

[meta]
prefix = "https://plant.example/bizq#"
ontology = "plant/tools/bizq/ontology/core.ttl"
db_manifest = "plant/tools/bizq/MANIFEST.toml"
"""]
for r in class_maps:
    mp_lines.append(table_block("class_map", r))
for r in data_maps:
    mp_lines.append(table_block("data_map", r))
for r in object_maps:
    mp_lines.append(table_block("object_map", r))
for r in identity_maps:
    mp_lines.append(table_block("identity", r))
(OUT / "mapping.toml").write_text("\n\n".join(mp_lines) + "\n", encoding="utf-8", newline="\n")

# ---------------------------------------------------------------- codes.toml
CODE_TABLES = {
    "erp": ("sy_minor_code", "minor_cd", "major_cd", "minor_name", "sy_major_code", "major_name"),
    "mes": ("sy_code", "code_cd", "major_cd", "code_name", "sy_code_major", "major_name"),
    "pms": ("sy_code", "code_cd", "major_cd", "code_name", "sy_code_major", "major_name"),
}


def group_of(table: str, col: str) -> str | None:
    s, t = table.split(".")
    ct, kc, gc, nc, _, _ = CODE_TABLES[s]
    rows = DB.execute(f'SELECT DISTINCT c.{gc} FROM {s}."{t}" x JOIN {s}.{ct} c ON c.{kc} = x."{col}"').fetchall()
    if len(rows) == 1:
        return rows[0][0]
    if len(rows) > 1:
        PROBLEMS.append(f"코드 묶음이 여럿 {table}.{col}: {rows}")
        return rows[0][0]
    # 값이 없으면 모델·설계서 줄의 4자리 숫자
    for getter in (lambda: model_col(s, t, col), lambda: doc_col(s, t, col)):
        hit = getter()
        if hit:
            m = re.search(r"(?<!\d)(\d{4})(?!\d)", hit[1].split("|")[-2] if hit[1].startswith("|") else hit[1].split("#", 1)[-1])
            if m:
                return m.group(1)
    PROBLEMS.append(f"코드 묶음 모름 {table}.{col}")
    return None


# 업무에 중요한 값의 뜻: (시스템, 묶음) -> (근거, {이름: 뜻})
MEAN = {
    ("mes", "4504"): (("docs/설계/30-MES/04-용접관리.md", r"^\| 상태 \| 들어오는 계기 \| 처리 \| 근거 \|", 9), {
        "미착수": "이음 일람표에 저장했고 아직 취부하지 않았습니다.",
        "취부": "합격 취부 기록을 저장했습니다. 패스가 쌓여도 용접 완료 전까지 이 상태입니다.",
        "용접": "용접 완료(육안 자주검사 합격)를 저장했고 그 차수의 검사 요구가 없습니다.",
        "검사대기": "용접은 끝났고 그 차수의 검사 요구 중 `대기`·`보류`가 남았습니다.",
        "합격": "그 차수의 검사 요구가 모두 `합격`·`면제`입니다.",
        "불합격": "그 차수의 검사 요구 중 하나라도 `불합격`입니다. 보수 차수가 열려도 첫 보수 기록 전까지는 이 상태입니다.",
        "보수": "열린 보수 차수에서 결함 제거 확인이나 첫 보수 패스를 저장했습니다(보수 용접 중)."}),
    ("mes", "4509"): (("plant/mes/backend/mes/modules/wd/insp_services.py", r"def recalc_status", 9), {
        "대기": "아직 판정이 없습니다(검사 전).",
        "보류": "판정이 보류되었습니다. `대기`와 함께 아직 끝나지 않은 요구로 셉니다.",
        "합격": "검사 확정으로 합격이 반영되었습니다.",
        "불합격": "검사 확정으로 불합격이 반영되었습니다.",
        "면제": "검사를 면제했습니다. 합격과 같이 끝난 요구로 셉니다."}),
    ("mes", "5514"): (("plant/mes/backend/mes/modules/qi/seed/s700_base.py", r"\(\"5514\"", 1), {
        "미판독": "촬영했지만 아직 판독하지 않았습니다."}),
    ("mes", "5509"): (("plant/mes/backend/mes/modules/qi/insp_services.py", r"i.status = cd\(\"5509\", \"확정\", s\)", 1), {
        "작성": "검사 기록을 쓰는 중이고 아직 확정하지 않았습니다. 판정이 이음·ERP·PMS에 반영되지 않습니다.",
        "확정": "확정했습니다. 비파괴검사는 확정할 때 이음별 판정이 검사 요구에 반영됩니다.",
        "정정중": "확정한 기록을 고치는 중입니다.",
        "취소": "취소한 기록입니다."}),
    ("mes", "6036"): (("plant/mes/backend/mes/modules/nc/ncr_services.py", r"^## 상태 \(6036 상태 / 5515 세부 진행", 12), {
        "종결": "처리를 끝내 닫은 부적합입니다. 그 밖의 값은 아직 열린(미결) 부적합입니다."}),
    ("mes", "5515"): (("plant/mes/backend/mes/modules/nc/ncr_services.py", r"^## 상태 \(6036 상태 / 5515 세부 진행", 12), {
        "초안": "발행 전 초안입니다. 부적합번호와 상태(6036)가 아직 없습니다.",
        "종결": "닫힌 부적합입니다."}),
    ("mes", "2501"): (("docs/설계/30-MES/02-작업지시.md", r"^\| 접수 \| 받았고 아직 배분하지 않음", 6), {
        "접수": "받았고 아직 배분하지 않았습니다.",
        "배분": "워크센터·작업반·예정일이 정해졌습니다.",
        "진행": "첫 실적이 시작되었습니다.",
        "공정완료": "공정 완료 실적을 보냈고 ERP의 완료를 기다립니다.",
        "완료": "ERP가 완료로 바꿨습니다.",
        "취소": "ERP 작업지시취소를 받았습니다."}),
    ("mes", "3511"): (("plant/mes/backend/mes/modules/mt/tag_services.py", r"def tag_block_reason", 11), {
        "발행": "용해번호 대조 전이라 쓸 수 없습니다.",
        "대조완료": "용해번호 대조를 마쳐 자르거나 투입할 수 있습니다.",
        "불일치": "용해번호가 성적서와 달라 쓸 수 없습니다.",
        "사용완료": "남은 수량이 없습니다.",
        "무효": "무효 처리했습니다."}),
    ("pms", "3010"): (("plant/pms/backend/pms/modules/wk/judge.py", r"def leaf_state", 19), {
        "지연": "판정 기준일에 계획 시작일이 지났는데 실적 시작이 없거나(착수지연), 계획 종료일이 지났는데 완료되지 않았습니다(완료지연).",
        "완료": "진척률이 100%입니다."}),
    ("pms", "3020"): (("plant/pms/backend/pms/modules/wk/judge.py", r"def leaf_state", 19), {
        "지연진행": "시작한 작업의 진척률이 계획 진척률보다 낮거나 계획 종료일이 지났습니다."}),
    ("pms", "5008"): (("plant/pms/backend/pms/modules/mf/due.py", r"^지연 = 기준일 > 현재 납품예정일", 2), {
        "지연": "기준일이 현재 납품예정일을 지났고 아직 납품하지 않았습니다.",
        "위험": "출하 여유가 0보다 작습니다.",
        "주의": "출하 여유가 경고 기준보다 작고 납품예정일이 가깝습니다.",
        "예정": "그 밖의 미납품 호기입니다.",
        "준수": "납품일이 기준 납기 이내였습니다.",
        "지연납품": "기준 납기를 넘겨 납품했습니다."}),
    ("pms", "5004"): (("plant/pms/backend/pms/modules/mf/seed/s500_codes.py", r"_m\(\"5004\"", 1), {
        "종결": "닫힌 부적합입니다. 발행·처리중·재검사대기는 미결입니다."}),
    ("pms", "3120"): (("plant/pms/backend/pms/modules/wk/judge.py", r"judge = \"지연\" if gap >= threshold", 1), {
        "지연": "기준일의 계획 진척률과 실적 진척률의 차이가 기준 이상입니다.",
        "선행": "실적이 계획보다 기준 이상 앞섰습니다."}),
}

code_lines = ["""# 코드 컬럼과 코드 값(업무 질의 온톨로지). 판정·상태·구분 같은 값은 7자리 코드(대분류 4자리 + 순번 3자리)로 저장됩니다.
# 대분류 번호는 시스템마다 뜻이 다릅니다(예: ERP 2003 = 재직구분, PMS 2003 = 프로젝트 구분). 반드시 시스템과 함께 봅니다.
#
# [[code_table]]   시스템의 코드표. 코드값 컬럼, 묶음(대분류) 컬럼, 이름 컬럼.
# [[code_column]]  코드 컬럼 하나가 어느 묶음인지와 그 묶음의 값 전체(코드값 = 이름). meaning은 업무에 중요한 값의 뜻입니다.
#                  source는 그 컬럼이 이 묶음이라는 근거, also는 묶음을 정의한 seed와 뜻의 근거입니다.
"""]
for s, (ct, kc, gc, nc, mt, mn) in CODE_TABLES.items():
    e = model_head(s, ct)
    code_lines.append(table_block("code_table", {"system": s, "table": ct, "code_column": kc, "group_column": gc, "name_column": nc,
                                                 "group_table": mt, "group_name_column": mn, **evfields(e)}))
seen = set()
n_values = 0
n_meanings = 0
for table, col, pid in code_cols:
    if (table, col) in seen:
        continue
    seen.add((table, col))
    s, t = table.split(".")
    grp = group_of(table, col)
    if not grp:
        continue
    ct, kc, gc, nc, mt, mn = CODE_TABLES[s]
    gname = (DB.execute(f"SELECT {mn} FROM {s}.{mt} WHERE major_cd = ?", (grp,)).fetchone() or [None])[0]
    vals = DB.execute(f"SELECT {kc}, {nc} FROM {s}.{ct} WHERE {gc} = ? ORDER BY {kc}", (grp,)).fetchall()
    # 컬럼 근거: 묶음 번호를 말하는 설계서·모델 줄, 없으면 seed 줄
    cand = []
    dc = doc_col(s, t, col)
    if dc and grp in dc[1]:
        cand.append(dc[0])
    mc = model_col(s, t, col)
    if mc and grp in mc[1]:
        cand.append(mc[0])
    sm = seed_major(s, grp)
    also = []
    if sm:
        also.append(sm)
    prim = cand[0] if cand else (sm or (dc[0] if dc else None))
    if prim is None:
        PROBLEMS.append(f"코드 근거 없음 {table}.{col}")
        continue
    if prim in also:
        also.remove(prim)
    mean = MEAN.get((s, grp))
    mean_map = {}
    if mean:
        me = ev_of(mean[0])
        also.append(me)
        mean_map = mean[1]
    values = [f"{v} = {n}" for v, n in vals]
    n_values += len(values)
    meanings = [f"{n}: {mean_map[n]}" for _, n in vals if n in mean_map]
    n_meanings += len(meanings)
    missing = [k for k in mean_map if k not in {n for _, n in vals}]
    if missing:
        PROBLEMS.append(f"뜻을 적은 값이 코드표에 없음 {s} {grp}: {missing}")
    code_lines.append(table_block("code_column", {"system": s, "table": t, "column": col, "property": f"bq:{pid}", "group": grp, "group_name": gname,
                                                  "values": values, "meaning": meanings, **evfields(prim, also)}))
(OUT / "codes.toml").write_text("\n\n".join(code_lines) + "\n", encoding="utf-8", newline="\n")

print("classes", len(spec.CLASSES), "class_maps", len(class_maps), "data_props", len(data_props), "data_maps", len(data_maps),
      "object_props", len(object_props), "object_maps", len(object_maps), "identity", len(identity_maps), "code_columns", len(seen), "values", n_values, "meanings", n_meanings)
for x in PROBLEMS:
    print("PROBLEM", x)
