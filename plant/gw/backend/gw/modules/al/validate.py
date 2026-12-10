"""결재선 검증 `line_validate` (그룹웨어 02 7.8절 1~16번, 7.3절).

`items[{level 막음·경고·안내, code, message, target}]`의 code는 7.8절 표의 code 칸 글자 그대로다. 같은 번호의 검사가 여러 건이면 건마다 한 줄.
`mode='관리자변경'`이면 8번 `고정 칸`과 9번 `수정 범위`를 막음 대신 안내로 돌려준다(나머지는 그대로 막는다).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from sqlalchemy.orm import Session

from plant_common.errors import Invalid

from ..og.services import dept_get, emp_can_join_line, emp_label
from ..sy.services import env_int, grade_level
from .absence import delegate_of
from .regs import duty_ranks, emp_rank, pick_row, reg_for
from .suggest import line_suggest
from .util import N, S, day_of, form_of, kind_name


def _lcs(a: list, b: list) -> set:
    """a·b의 최장 공통 부분 수열에 든 원소(순서 diff에서 "제자리"인 사람)."""
    n, m = len(a), len(b)
    t = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            t[i][j] = t[i + 1][j + 1] + 1 if a[i] == b[j] else max(t[i + 1][j], t[i][j + 1])
    i = j = 0
    keep = set()
    while i < n and j < m:
        if a[i] == b[j]:
            keep.add(a[i])
            i, j = i + 1, j + 1
        elif t[i + 1][j] >= t[i][j + 1]:
            i += 1
        else:
            j += 1
    return keep


def line_validate(form_seq: int | str, drafter_emp_no: str, draft_dept_cd: str | None, amount: Any, sec_grade: Any,
                  pjt_no: str | None, ctx: dict | None, lines: dict, suggested: dict | None = None,
                  on_date: date | datetime | None = None, mode: str = "작성", *, session: Session | None = None) -> dict:
    """결재선 검증. 출력 `{ok, reg_rev, reg_row_no, rule_seq, final_auth_order, items, diff, normalized}`(7.8절).

    `lines = {approvals: [{order, line_kind, emp_no}], receivers: [{kind, emp_no | dept_cd}], viewers: [{emp_no}]}`.
    `approvals`는 결재·협조 칸만(기안 칸은 03이 넣는다). 금액 양식인데 `amount`가 없으면 `Invalid`(03의 잘못, 7.5절)."""
    s = S(session)
    d = day_of(on_date)
    admin_mode = mode == "관리자변경"
    ctx = dict(ctx or {})
    ctx["sec_grade"] = sec_grade
    form = form_of(s, form_seq)
    reg = reg_for(d, session=s)
    row = pick_row(s, reg["reg_seq"], form, amount) if reg else None
    ranks = duty_ranks(s, reg["reg_seq"]) if reg else {}
    sug = suggested if suggested is not None else line_suggest(form.form_seq, drafter_emp_no, draft_dept_cd, amount, pjt_no, ctx, d,
                                                               session=s)
    scope = N(form.edit_scope, s)
    items: list[dict] = []

    def add(level: str, code: str, message: str, **target: Any) -> None:
        items.append({"level": level, "code": code, "message": message, "target": target or None})

    def lab(emp: str | None) -> str:
        return emp_label(emp, "short", session=s) if emp else "(빈 칸)"

    # ---- 입력 정리
    apps: list[dict] = []
    for i, a in enumerate(lines.get("approvals") or []):
        kn = kind_name(a.get("line_kind"), s)
        if kn == "기안":
            continue
        if kn not in ("결재", "협조"):
            raise Invalid(f"결재·협조 칸의 구분이 아닙니다: {kn}")
        apps.append({"order": a.get("order") or i + 1, "line_kind": kn, "emp_no": a.get("emp_no") or None})
    apps.sort(key=lambda a: a["order"])
    for i, a in enumerate(apps, start=1):
        a["order"] = i
    recv = [{"kind": kind_name(r.get("kind"), s) or ("부서" if r.get("dept_cd") and not r.get("emp_no") else "사원"),
             "emp_no": r.get("emp_no") or None, "dept_cd": r.get("dept_cd") or None} for r in (lines.get("receivers") or [])]
    view = [{"emp_no": v.get("emp_no") or None, "dept_cd": v.get("dept_cd") or None} for v in (lines.get("viewers") or [])]
    approvers = [a for a in apps if a["line_kind"] == "결재"]
    cur = [(a["emp_no"], a["line_kind"]) for a in apps if a["emp_no"]]
    cur_emps = [e for e, _ in cur]

    # 1. 칸 수
    if not approvers:
        add("막음", "결재 칸 없음", "결재 칸이 하나도 없습니다.")
    mx_a, mx_l = env_int("al.max_approval_steps", 8, session=s), env_int("al.max_line_steps", 12, session=s)
    if len(approvers) > mx_a:
        add("막음", "칸 수 넘음", f"결재 칸은 최대 {mx_a}칸입니다.")
    if len(apps) > mx_l:
        add("막음", "칸 수 넘음", f"결재·협조 칸은 합쳐 최대 {mx_l}칸입니다.")
    if len(recv) > env_int("al.max_receivers", 50, session=s):
        add("막음", "칸 수 넘음", "수신은 최대 인원(부서는 하나로 셈)을 넘었습니다.")
    if len(view) > env_int("al.max_viewers", 50, session=s):
        add("막음", "칸 수 넘음", "열람은 최대 인원을 넘었습니다.")
    # 2. 마지막이 협조
    if apps and apps[-1]["line_kind"] == "협조":
        add("막음", "마지막이 협조", "마지막 칸은 결재여야 합니다(협조는 문서를 끝내지 못합니다).", order=apps[-1]["order"])
    # 3. 기안자 본인
    for a in apps:
        if a["emp_no"] == drafter_emp_no:
            add("막음", "기안자 본인", f"{lab(a['emp_no'])}은(는) 기안자입니다. 자기 문서를 결재할 수 없습니다.", order=a["order"], emp_no=a["emp_no"])
    # 4. 중복
    seen: set[str] = set()
    for a in apps:
        if a["emp_no"] and a["emp_no"] in seen:
            add("막음", "중복", f"{lab(a['emp_no'])}이(가) 결재·협조에 두 번 들어 있습니다.", order=a["order"], emp_no=a["emp_no"])
        if a["emp_no"]:
            seen.add(a["emp_no"])
    # 5. 사람의 자격, 통제기술, 부서 수신, 열람에 부서, 종료 부서
    def qualify(emp: str, **target: Any) -> None:
        r = emp_can_join_line(emp, d, sec_grade, session=s)
        if not r["ok"]:
            add("막음", r["reason"], f"{lab(emp)}: {r['reason']}", emp_no=emp, **target)

    for a in apps:
        if a["emp_no"]:
            qualify(a["emp_no"], order=a["order"])
    ctrl = False
    try:
        ctrl = grade_level(sec_grade, session=s) >= 4
    except Exception:
        ctrl = False
    for x in recv:
        if x["kind"] == "부서":
            if ctrl:
                add("막음", "통제기술 문서의 부서 수신", "통제기술 문서에는 부서 수신을 둘 수 없습니다.", dept_cd=x["dept_cd"])
            dd = dept_get(x["dept_cd"], session=s) if x["dept_cd"] else None
            if dd is None or not dd["active"]:
                add("막음", "종료 부서", f"종료된 부서는 수신에 넣을 수 없습니다({x['dept_cd']}).", dept_cd=x["dept_cd"])
        elif x["emp_no"]:
            qualify(x["emp_no"])
    for v in view:
        if v["dept_cd"] and not v["emp_no"]:
            add("막음", "열람에 부서", "열람에는 부서를 넣을 수 없습니다(사람만).", dept_cd=v["dept_cd"])
        elif v["emp_no"]:
            qualify(v["emp_no"])
    # 6. 비어 있는 칸
    for a in apps:
        if not a["emp_no"]:
            add("막음", "결재자 고르기", f"{a['order']}번째 칸의 결재자를 고르십시오.", order=a["order"])
    # 7. 끝낼 수 있는 사람
    min_rank = ranks.get(row.min_duty_cd) if row is not None else None
    no_final = row is not None and N(row.min_duty_cd, s) == "대표"
    final_order = None
    if min_rank is not None:
        for a in approvers:
            if a["emp_no"] and (emp_rank(s, a["emp_no"], ranks) or -1) >= min_rank:
                final_order = a["order"]
                break
    if final_order is None:
        why = "전결 규정에 이 양식(금액)의 행이 없어 끝낼 수 있는 사람을 정할 수 없습니다." if min_rank is None else \
            "이 금액 구간을 끝낼 수 있는 결재자(전결 최소 직책 이상)가 결재 칸에 없습니다."
        add("막음", "전결권자 없음", why)
    # 8. 고정 칸
    s_pairs = [(x["emp_no"], x["line_kind"]) for x in sug["steps"] if x["emp_no"]]
    s_emps = [e for e, _ in s_pairs]
    fixed = [(x["emp_no"], x["line_kind"]) for x in sug["steps"] if x["emp_no"] and x["fixed_yn"]]
    lvl = "안내" if admin_mode else "막음"
    cur_kind = dict(cur)
    for e, k in fixed:
        if e not in cur_kind:
            add(lvl, "고정 칸", f"고정 칸 {lab(e)}이(가) 빠졌습니다.", emp_no=e)
        elif cur_kind[e] != k:
            add(lvl, "고정 칸", f"고정 칸 {lab(e)}의 구분을 바꿀 수 없습니다.", emp_no=e)
    fixed_emps = [e for e, _ in fixed]
    if [e for e in cur_emps if e in fixed_emps] != [e for e in fixed_emps if e in cur_kind]:
        add(lvl, "고정 칸", "고정 칸의 순서를 바꿀 수 없습니다.")
    # 9. 수정 범위
    if scope == "고정" and cur != s_pairs:
        add(lvl, "수정 범위", "이 양식은 결재선을 고칠 수 없습니다(수정 범위: 고정).")
    elif scope == "더하기만" and cur[:len(s_pairs)] != s_pairs:
        missing = [e for e in s_emps if e not in cur_kind]
        kind_changed = [e for e, k in s_pairs if e in cur_kind and cur_kind[e] != k]
        if missing:
            add(lvl, "수정 범위", "추천 칸이 빠졌습니다: " + ", ".join(lab(e) for e in missing))
        if kind_changed:
            add(lvl, "수정 범위", "추천 칸의 구분을 바꿀 수 없습니다: " + ", ".join(lab(e) for e in kind_changed))
        if not missing and not kind_changed:
            if [e for e in cur_emps if e in s_emps] != s_emps:
                add(lvl, "수정 범위", "추천 칸의 순서를 바꿀 수 없습니다.")
            else:
                add(lvl, "수정 범위", "추천의 마지막 칸 앞에는 칸을 더할 수 없습니다(더하기만).")
    # 10. 추천에 있던 결재 칸 뺌(자유 양식)
    if scope == "자유":
        for x in sug["steps"]:
            if x["emp_no"] and x["line_kind"] == "결재" and x["emp_no"] not in cur_kind:
                add("경고", "추천 칸 뺌", f"추천에 있던 결재 칸 {lab(x['emp_no'])}을(를) 뺐습니다.", emp_no=x["emp_no"])
    # 11. 전결 단계 뒤에 결재 칸을 더함
    for x in sug["steps"]:
        if x["final_auth_yn"] and x["emp_no"] in cur_kind:
            pos = next(a["order"] for a in apps if a["emp_no"] == x["emp_no"])
            if any(a["line_kind"] == "결재" and a["order"] > pos for a in apps):
                add("안내", "전결 단계 뒤에 더함", "전결 단계 뒤에 결재 칸을 더했습니다. 전결 단계의 사람이 전결하면 뒤 칸은 생략됩니다.", emp_no=x["emp_no"])
    # 12. 직책 서열이 뒤로 갈수록 낮아짐
    ranked = [(a["order"], emp_rank(s, a["emp_no"], ranks)) for a in approvers if a["emp_no"]]
    ranked = [(o, r) for o, r in ranked if r is not None]
    for (o1, r1), (o2, r2) in zip(ranked, ranked[1:]):
        if r2 < r1:
            add("경고", "직책 순서", "결재 칸의 직책 서열이 뒤로 갈수록 낮아집니다.", order=o2)
    # 13. 프로젝트 PM 단계를 건너뜀
    if pjt_no and any(k.get("who_kind") == "프로젝트PM" and k.get("reason") == "찾지 못함" for k in sug["skipped"]):
        add("경고", "프로젝트 PM 없음", "프로젝트 문서인데 프로젝트 PM 단계를 건너뛰었습니다(PM 없음).")
    # 14·15. 부재와 대결
    dels: dict[int, str | None] = {}
    for a in apps:
        if not a["emp_no"]:
            continue
        r = delegate_of(a["emp_no"], d, sec_grade, drafter_emp_no, session=s)
        if not r["none"]:
            dels[a["order"]] = r["delegate_emp_no"]
            add("안내", "대결 예고", f"부재 {r['from_date'].isoformat()} ~ {r['to_date'].isoformat()} → {lab(r['delegate_emp_no'])}",
                order=a["order"], emp_no=a["emp_no"])
        elif r["why"] != "부재 아님":
            add("경고", "대결자 없음", f"{lab(a['emp_no'])}은(는) 부재 중이지만 대결자를 쓸 수 없습니다({r['why']}).",
                order=a["order"], emp_no=a["emp_no"])
    for o, dg in dels.items():
        if any(a["order"] > o and a["emp_no"] == dg for a in apps):
            add("경고", "대결자 중복", f"{lab(dg)}이(가) 대결자이면서 뒤 칸에도 있어 두 칸을 차례로 처리하게 됩니다.", order=o, emp_no=dg)
    # 16. 수신·열람 정리
    line_set = set(cur_emps) | {drafter_emp_no}
    n_recv, n_view = [], []
    seen_r: set = set()
    for x in recv:
        if x["kind"] != "부서" and x["emp_no"] in line_set:
            add("안내", "수신·열람에서 뺌", f"{lab(x['emp_no'])}은(는) 이미 결재선에 있어 문서를 볼 수 있습니다(수신에서 뺌).", emp_no=x["emp_no"])
            continue
        key = x["emp_no"] or ("D", x["dept_cd"])
        if key in seen_r:
            continue
        seen_r.add(key)
        n_recv.append({"kind": x["kind"], "emp_no": x["emp_no"], "dept_cd": x["dept_cd"]})
    seen_v: set = set()
    for v in view:
        if v["emp_no"] and v["emp_no"] in line_set:
            add("안내", "수신·열람에서 뺌", f"{lab(v['emp_no'])}은(는) 이미 결재선에 있어 문서를 볼 수 있습니다(열람에서 뺌).", emp_no=v["emp_no"])
            continue
        key = v["emp_no"] or ("D", v["dept_cd"])
        if key in seen_v:
            continue
        seen_v.add(key)
        n_view.append(v)

    # ---- 차이(diff): 추천의 결재·협조와 지금 결재선을 사람·구분·순서로
    diff: list[dict] = []
    s_order = {x["emp_no"]: x["order"] for x in sug["steps"] if x["emp_no"]}
    c_order = {a["emp_no"]: a["order"] for a in apps if a["emp_no"]}
    for e in s_emps:
        if e not in c_order:
            diff.append({"change": "뺌", "order": s_order[e], "emp_no": e, "label": lab(e)})
    for e in cur_emps:
        if e not in s_order:
            diff.append({"change": "더함", "order": c_order[e], "emp_no": e, "label": lab(e)})
    s_kind = dict(s_pairs)
    for e in cur_emps:
        if e in s_kind and s_kind[e] != cur_kind[e]:
            diff.append({"change": "구분", "order": c_order[e], "emp_no": e, "label": lab(e)})
    common_s = [e for e in s_emps if e in c_order]
    common_c = [e for e in cur_emps if e in s_order]
    keep = _lcs(common_s, common_c)
    for e in common_c:
        if e not in keep:
            diff.append({"change": "순서", "order": c_order[e], "emp_no": e, "label": lab(e)})

    return {"ok": not any(i["level"] == "막음" for i in items), "reg_rev": reg["reg_rev"] if reg else None,
            "reg_row_no": row.row_no if row else None, "rule_seq": sug.get("rule_seq"),
            "final_auth_order": None if no_final else final_order, "items": items, "diff": diff,
            "normalized": {"approvals": apps, "receivers": n_recv, "viewers": n_view}}
