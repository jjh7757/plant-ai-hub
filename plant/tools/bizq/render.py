"""조건 B가 받는 온톨로지 글(마크다운 한 덩어리)을 만든다(설계 AI 33, 1단계).

    uv run python render.py            # ontology/rendered.md 를 쓰고 글자 수를 알린다

core.ttl(뜻), mapping.toml(대응·조인 길), codes.toml(코드 값), definitions.toml(업무 정의)을 그대로 옮긴다.
근거(source·lines·checked)는 모델에게 쓸모가 없으므로 싣지 않는다. 내용을 줄이거나 고르지 않는다.
"""

from __future__ import annotations

import sys
import tomllib
from collections import OrderedDict
from pathlib import Path

HERE = Path(__file__).resolve().parent
ONT = HERE / "ontology"
BQ = "https://plant.example/bizq#"
GROUPS = ["사업", "사람", "구매", "자재", "생산", "용접·검사·부적합"]


def load_ttl():
    from rdflib import OWL, RDF, RDFS, Graph, Namespace

    ns = Namespace(BQ)
    g = Graph()
    g.parse(ONT / "core.ttl", format="turtle")

    def short(u) -> str:
        return str(u).replace(BQ, "")

    def txt(s, p) -> str:
        v = g.value(s, p)
        return str(v) if v is not None else ""

    classes = OrderedDict()
    for s in g.subjects(RDF.type, OWL.Class):
        classes[short(s)] = {"label": txt(s, RDFS.label), "comment": txt(s, RDFS.comment), "group": txt(s, ns.group)}
    data, obj = {}, {}
    for s in g.subjects(RDF.type, OWL.DatatypeProperty):
        data[short(s)] = {"label": txt(s, RDFS.label), "comment": txt(s, RDFS.comment), "domain": short(g.value(s, RDFS.domain)),
                          "range": str(g.value(s, RDFS.range)).split("#")[-1]}
    for s in g.subjects(RDF.type, OWL.ObjectProperty):
        obj[short(s)] = {"label": txt(s, RDFS.label), "comment": txt(s, RDFS.comment), "domain": short(g.value(s, RDFS.domain)),
                         "range": short(g.value(s, RDFS.range))}
    return classes, data, obj


def b(x: str) -> str:
    return x.split(":", 1)[1] if x.startswith("bq:") else x


def render(drop_data_comments: bool = False, values_only_with_meaning: bool = False, primary_system_only: bool = False) -> str:
    classes, data, obj = load_ttl()
    mp = tomllib.loads((ONT / "mapping.toml").read_text(encoding="utf-8"))
    codes = tomllib.loads((ONT / "codes.toml").read_text(encoding="utf-8"))
    defs = tomllib.loads((ONT / "definitions.toml").read_text(encoding="utf-8"))
    code_of = {(c["system"] + "." + c["table"], c["column"]): c for c in codes.get("code_column", [])}

    # 원래 순서(spec 순서)를 지키려고 mapping의 class_map 순서를 쓴다
    order = []
    for c in mp["class_map"]:
        k = b(c["class"])
        if k not in order:
            order.append(k)

    out = []
    out.append("# ERP·MES·PMS 업무 온톨로지\n")
    out.append("발전 설비 제작사의 ERP·MES·PMS 업무 개념(클래스), 개념이 들어 있는 테이블·컬럼, 개념 사이의 조인 길, 코드 값의 뜻, 업무 정의입니다.\n")
    out.append("읽는 법\n")
    out.append("- 테이블은 `시스템.테이블`(예: `mes.wd_joint`)로 적습니다. 질의 도구에서도 같은 이름을 씁니다.")
    out.append("- 한 개념이 여러 시스템에 있으면 대응을 모두 적고, 같은 개체는 '같은 개체' 줄의 업무 번호로 잇습니다. `*_seq`는 시스템마다 다른 번호이므로 시스템을 넘을 때는 업무 번호를 씁니다.")
    out.append("- 관계의 길은 `A(칸) → B(칸)`이고 여러 칸이면 차례로 t0, t1, t2 … 별칭이 붙습니다. 조건은 그 별칭으로 적었습니다. MES는 외래 키를 선언하지 않았고 ERP·PMS도 일부만 선언해서, 선언되지 않은 길은 설계서와 코드에서 찾아 적었습니다.")
    out.append("- `[코드 NNNN]`이 붙은 컬럼은 7자리 코드(대분류 4자리 + 순번 3자리)이고 값의 이름과 뜻은 '코드' 절에 있습니다. 대분류 번호는 시스템마다 뜻이 다릅니다.")
    out.append("- 업무 정의(예: 불합격 용접부, 미결 부적합)는 마지막 절에 있습니다. 화면·서비스가 판정하는 방법을 그대로 옮긴 것입니다.\n")

    for grp in GROUPS:
        out.append(f"## {grp}\n")
        for cid in order:
            c = classes[cid]
            if c["group"] != grp:
                continue
            out.append(f"### {c['label']} (`{cid}`)\n")
            out.append(c["comment"] + "\n")
            maps = [m for m in mp["class_map"] if b(m["class"]) == cid]
            parts = []
            for m in maps:
                s = f"`{m['table']}` 키 {', '.join(m['key'])}"
                if m.get("ident"):
                    s += f", 업무 번호 `{m['ident']}`"
                if m.get("header"):
                    s += f", 머리 `{m['header']}`({'; '.join(m['header_on'])})"
                if m.get("where"):
                    s += f", 조건 `{m['where']}`"
                parts.append(s)
            out.append("- 대응: " + " / ".join(parts))
            for idn in mp.get("identity", []):
                if b(idn["class"]) == cid:
                    w = f", 조건 `{idn['where']}`" if idn.get("where") else ""
                    out.append(f"- 같은 개체: {' → '.join(idn['path'])}{w}")
            props = [p for p, v in data.items() if v["domain"] == cid]
            if props:
                out.append("- 속성:")
                dm = mp["data_map"]
                for pid in sorted(props, key=lambda x: [i for i, d in enumerate(dm) if b(d["property"]) == x][0]):
                    v = data[pid]
                    cols = []
                    for d in dm:
                        if b(d["property"]) != pid:
                            continue
                        if primary_system_only and cols:
                            break
                        cc = code_of.get((d["table"], d["column"]))
                        tag = f" [코드 {cc['group']}]" if cc else ""
                        cols.append(f"`{d['table']}.{d['column']}`{tag}")
                    note = f" — {v['comment']}" if v["comment"] and not drop_data_comments else ""
                    out.append(f"  - {v['label']} (`{pid}`, {v['range']}): {', '.join(cols)}{note}")
            rels = [p for p, v in obj.items() if v["domain"] == cid]
            if rels:
                out.append("- 관계:")
                om = mp["object_map"]
                for pid in sorted(rels, key=lambda x: [i for i, d in enumerate(om) if b(d["property"]) == x][0]):
                    v = obj[pid]
                    paths = []
                    for d in om:
                        if b(d["property"]) != pid:
                            continue
                        pth = " → ".join(d.get("path", [])) or "같은 행"
                        w = f" (조건 `{d['where']}`)" if d.get("where") else ""
                        paths.append(f"{pth}{w}")
                    note = f" — {v['comment']}" if v["comment"] else ""
                    rng = classes[v["range"]]["label"]
                    out.append(f"  - {v['label']} (`{pid}`) → {rng}: {' / '.join(paths)}{note}")
            out.append("")

    # 코드
    out.append("## 코드\n")
    out.append("코드표: " + "; ".join(f"{t['system']} `{t['system']}.{t['table']}`(코드 `{t['code_column']}`, 대분류 `{t['group_column']}`, 이름 `{t['name_column']}`)"
                                     for t in codes.get("code_table", [])) + "\n")
    groups: OrderedDict = OrderedDict()
    for c in codes.get("code_column", []):
        key = (c["system"], c["group"])
        g = groups.setdefault(key, {"name": c.get("group_name"), "values": c.get("values", []), "meaning": c.get("meaning", []), "cols": []})
        g["cols"].append(f"`{c['system']}.{c['table']}.{c['column']}`")
    for (s, grp), g in groups.items():
        vals = ", ".join(v.replace(" = ", " ") for v in g["values"])
        if values_only_with_meaning and not g["meaning"]:
            vals = "(코드표에서 읽음)"
        out.append(f"- {s} {grp} {g['name']} — 컬럼 {', '.join(g['cols'])}. 값: {vals}")
        for mtxt in g["meaning"]:
            out.append(f"  - {mtxt}")
    out.append("")

    # 정의
    out.append("## 업무 정의\n")
    for d in defs.get("definition", []):
        cl = classes[b(d["class"])]["label"]
        par = " `:today`는 오늘(기준일)입니다." if "today" in d.get("params", []) else ""
        out.append(f"### {d['label']} (`{b(d['id'])}`, {cl})\n")
        out.append(d["meaning"] + par + "\n")
        out.append("```sql\n" + d["sql"] + "\n```\n")
    return "\n".join(out)


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    text = render()
    path = ONT / "rendered.md"
    path.write_text(text, encoding="utf-8", newline="\n")
    sections = {}
    cur = "머리"
    for line in text.splitlines():
        if line.startswith("## "):
            cur = line[3:].strip()
        sections[cur] = sections.get(cur, 0) + len(line) + 1
    print(f"썼음: {path}")
    print(f"전체 글자 수: {len(text)}")
    for k, v in sections.items():
        print(f"  {k}: {v}")
    if len(text) > LIMIT:
        # 줄이지는 않고, 줄이는 방법마다 몇 자가 되는지만 알린다
        print(f"{LIMIT}자를 넘습니다. 줄이는 방법별 글자 수(적용하지 않음):")
        for name, kw in (("데이터 속성 설명 빼기", {"drop_data_comments": True}),
                         ("뜻을 적지 않은 코드 묶음의 값 목록 빼기", {"values_only_with_meaning": True}),
                         ("데이터 속성의 대응을 첫 시스템 하나만", {"primary_system_only": True}),
                         ("위 셋 모두", {"drop_data_comments": True, "values_only_with_meaning": True, "primary_system_only": True})):
            print(f"  {name}: {len(render(**kw))}")
    return 0


LIMIT = 40_000


if __name__ == "__main__":
    raise SystemExit(main())
