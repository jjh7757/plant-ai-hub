"""02-01 프로젝트 센터 (02 5.1절, 8.1·8.2절): 조회조건·건수 배지·열·정렬·보이는 범위·Jump·엑셀."""

from datetime import date

from sqlalchemy import select

from plant_common.codes import code, code_name

from pms.modules.pj import services as pj
from pms.modules.pj.models import PjType, WbTask

from .pjkit import patch
from .screenkit import join, mkproj, query, rows, url

P = "02-01"


def mine(rs, prefix):
    return [r for r in rs if r["pjt_no"].startswith(prefix)]


def test_menu_def_and_badge_codes_are_exposed(make_user, login_as):
    """# 02 8.1 `PRJ01`: `AUDIT`을 뺀 전부가 연다(좌측 메뉴 잎). 정의에 두 묶음 건수 배지와 코드로 풀린 조건이 있다. # 02 5.1 버튼: 프로젝트 등록은 1차에 숨김."""
    make_user("s1gen", ["GENERAL"])
    c = login_as("s1gen")
    d = c.get(url(P, "def")).json()
    assert d["def"]["name"] == "프로젝트 센터" and d["def"]["menu_cd"] == "PRJ01"
    assert [b["label"] for b in d["def"]["badges"]] == ["시작전", "진행중", "지연", "전체", "종료", "홀드"]
    assert d["def"]["badges"][0]["cond"]["status_cd"] == code("2001", "시작전")
    assert [f["name"] for f in d["def"]["cond"]] == ["biz_unit_seq", "resp_dept_seq", "include_sub", "pm_user_seq", "type_seq", "kind_cd",
                                                    "period_from", "period_to", "mine"]
    assert [f["label"] for f in d["def"]["cond"] if f["name"] != "include_sub"] == ["사업부", "수행부서", "PM", "프로젝트유형", "구분", "기간", "기간", "내 프로젝트만"]
    cols = [f["label"] for f in d["def"]["sheets"][0]["columns"] if not f.get("hidden")]
    assert cols == ["프로젝트", "프로젝트번호", "구분", "프로젝트유형", "부서", "PM", "현재 단계", "시작일", "종료일", "상태", "진척(계획) %", "진척(실적) %",
                    "호기", "납기일", "이슈", "산출물"]
    assert d["def"]["buttons"] == ["query"] and not any("등록" in b["label"] for b in d["def"]["actions"])
    menu = c.get("/api/v1/pms/sy/menu").json()

    def leaves(n):
        return [n] if "program_id" in n else [x for ch in n.get("children", []) for x in leaves(ch)]

    assert any(n.get("program_id") == P for m in menu["menu"] for n in leaves(m))
    make_user("s1aud", ["AUDIT"])
    assert login_as("s1aud").get(url(P, "def")).status_code == 403  # AUDIT은 메뉴가 없다


def test_visible_projects_only_by_team_dept_scope_grade_and_partner(db, make_user, make_dept, login_as):
    """# 02 5.1 / 8.2 목록은 01 `visible_projects`로 거른다: 참여 프로젝트, 부서 범위, 전사 범위, 통제기술은 팀원만, 협력업체는 참여만.
    볼 수 없는 프로젝트는 목록에 나오지 않는다."""
    d1, d2 = make_dept("TS1D1", "시험1부"), make_dept("TS1D2", "시험2부")
    pm1, pm2 = make_user("s1pm1", ["PM"], dept_seq=d1), make_user("s1pm2", ["PM"], dept_seq=d2)
    exe = make_user("s1exe", ["EXEC"], dept_seq=d2)
    partner = make_user("s1par", ["PARTNER"], kind="협력업체")
    with db() as s:
        a = mkproj(s, "TS1-A", pm=pm1, resp_dept_seq=d1)
        mkproj(s, "TS1-B", pm=pm2, resp_dept_seq=d2)
        mkproj(s, "TS1-S", pm=pm2, resp_dept_seq=d2, grade="통제기술")
        mkproj(s, "TS1-C", pm=pm1, resp_dept_seq=d1, grade="대외비")
        join(s, a, partner, "협력업체")
    got = lambda who: sorted(r["pjt_no"] for r in mine(rows(query(login_as(who), P, {"active_only": False})), "TS1-"))  # noqa: E731
    assert got("s1pm1") == ["TS1-A", "TS1-C"]  # 참여 프로젝트
    assert got("s1pm2") == ["TS1-B", "TS1-S"]
    assert got("s1exe") == ["TS1-A", "TS1-B", "TS1-C"]  # 전사 범위: 통제기술은 팀원만이라 빠진다
    assert got("s1par") == ["TS1-A"]  # 협력업체는 참여한 프로젝트만
    # 부서 범위(직책이 부서장인 사람은 자기 부서 트리의 프로젝트도 본다): 조회범위가 `부서`인 그룹이 있으면 책임부서 트리
    with db() as s:
        assert {r["erp_pjt_no"] for r in pj.list_projects(s, user=pm1)} >= {"TS1-A", "TS1-C"}
        assert "TS1-B" not in {r["erp_pjt_no"] for r in pj.list_projects(s, user=pm1)}
        assert "TS1-S" not in {r["erp_pjt_no"] for r in pj.list_projects(s, user=exe)}
        assert {"TS1-A", "TS1-B"} <= {r["erp_pjt_no"] for r in pj.list_projects(s, user=exe)}
        assert len(pj.list_projects(s)) >= 4  # 조회자를 안 주면 거르지 않는다(06 일별 집계)


def test_row_values_columns_and_party(db, make_user, make_dept, login_as, monkeypatch):
    """# 02 5.1 열: 프로젝트명·번호, 구분(국내 수주는 매출처명, 해외 수주는 `해외 발주처`, 자체 투자는 `자체 투자`), 유형, 부서, PM, 현재 단계, 시작·종료일(PROJECT 행),
    상태, 진척(계획 = 03 기준선 계획 진척률, 실적 = PROJECT 행 완료율), 호기(출하/전체), 납기일(출하하지 않은 호기 중 가장 이른 날), 이슈(04 열린 이슈 수)."""
    d = make_dept("TS2D1", "시험 사업관리본부")
    pm = make_user("s2pm", ["PM"], name="김도윤", dept_seq=d)
    with db() as s:
        t = s.scalars(select(PjType).where(PjType.type_name == "HRSG 제작(납품기준)")).one()
        a = mkproj(s, "TS2-A", pm=pm, name="청솔복합 2단계 HRSG 제작", status="지연", type_seq=t.type_seq, cust="청솔에너지(주)", resp_dept_seq=d,
                   plan=(date(2026, 3, 2), date(2027, 9, 30)))
        a.current_stage_task_seq = None
        r0 = s.scalars(select(WbTask).where(WbTask.pjt_seq == a.pjt_seq, WbTask.parent_seq.is_(None))).one()
        r0.done_rate = 47.5
        mkproj(s, "TS2-B", pm=pm, kind="해외 수주", cust="무시되는 고객")
        mkproj(s, "TS2-C", pm=pm, kind="자체 투자", cust=None)
        pa = a.pjt_seq
    units = [{"unit_seq": 1, "pjt_seq": pa, "erp_unit_no": "U1", "due_date": date(2027, 3, 31), "shipped": True},
             {"unit_seq": 2, "pjt_seq": pa, "erp_unit_no": "U2", "due_date": date(2027, 5, 31), "shipped": False},
             {"unit_seq": 3, "pjt_seq": pa, "erp_unit_no": "U3", "due_date": date(2027, 4, 30), "shipped": False},
             {"unit_seq": 4, "pjt_seq": pa, "erp_unit_no": "U4", "due_date": None, "shipped": False}]
    patch(monkeypatch, "mf", list_units=lambda s, pjt_seq=None, pjt_seqs=None: [u for u in units if u["pjt_seq"] in (pjt_seqs or [pjt_seq])])
    patch(monkeypatch, "gr", issue_summary=lambda s, pjt_seq=None, **kw: {"open_count": 3 if pjt_seq == pa else 0})
    patch(monkeypatch, "wk", wk_project_delay_get=lambda s, pjt_seq, base_date=None: {"base_plan_rate": 58.0 if pjt_seq == pa else None})
    c = login_as("s2pm")
    rs = {r["pjt_no"]: r for r in mine(rows(query(c, P, {"active_only": False})), "TS2-")}
    a = rs["TS2-A"]
    assert (a["pjt_name"], a["party"], a["type_name"], a["resp_dept_name"], a["pm_name"], a["plan_from"], a["plan_to"]) == (
        "청솔복합 2단계 HRSG 제작", "청솔에너지(주)", "HRSG 제작(납품기준)", "시험 사업관리본부", "김도윤", "2026-03-02", "2027-09-30")
    assert (a["status_cd"], a["plan_rate"], a["act_rate"], a["unit_text"], a["due_date"], a["issue_cnt"], a["deliv_cnt"]) == (
        code("2001", "지연"), 58.0, 47.5, "1/4", "2027-04-30", 3, 0)
    assert (a["unit_done"], a["unit_total"], a["kind_cd"]) == (1, 4, code("2003", "국내 수주"))  # 카드·간트 보기용 숨은 열
    assert rs["TS2-B"]["party"] == "해외 발주처" and rs["TS2-C"]["party"] == "자체 투자"
    assert rs["TS2-B"]["unit_text"] == "" and rs["TS2-B"]["due_date"] is None and rs["TS2-B"]["plan_rate"] is None


def test_badges_two_groups_and_active_only_all(db, make_user, login_as):
    """# 02 5.1 건수 배지 두 묶음 `시작전·진행중·지연·전체` / `종료·홀드`. 앞 묶음의 전체는 종료·홀드를 뺀 수다. 배지를 누르면 그 조건으로 다시 조회된다."""
    pm = make_user("s3pm", ["PM"])
    with db() as s:
        for i, st in enumerate(["시작전", "시작전", "진행중", "지연", "지연", "지연", "종료", "홀드", "홀드"]):
            mkproj(s, f"TS3-{i}", pm=pm, status=st, mgmt="종료" if st == "종료" else ("홀드" if st == "홀드" else "진행"))
    c = login_as("s3pm")
    j = query(c, P, {"active_only": True}).json()
    assert j["badges"] == {"ready": 2, "doing": 1, "late": 3, "all": 6, "done": 1, "hold": 2}  # 전체 6 = 종료·홀드 뺀 수
    assert len(mine(rows(query(c, P, {"active_only": True})), "TS3-")) == 6  # 기본(종료·홀드 제외)
    assert len(mine(rows(query(c, P, {})), "TS3-")) == 9  # active_only를 안 보내면 거르지 않는다
    for bid, status, n in (("ready", "시작전", 2), ("late", "지연", 3), ("done", "종료", 1), ("hold", "홀드", 2)):
        cond = next(b["cond"] for b in c.get(url(P, "def")).json()["def"]["badges"] if b["id"] == bid)
        got = mine(rows(query(c, P, cond)), "TS3-")
        assert len(got) == n and {code_name(r["status_cd"]) for r in got} == {status}
    cond_all = next(b["cond"] for b in c.get(url(P, "def")).json()["def"]["badges"] if b["id"] == "all")
    assert len(mine(rows(query(c, P, cond_all)), "TS3-")) == 6
    # 배지 건수는 상태 조건과 상관없이 다른 조건에 맞는 프로젝트를 센다
    assert query(c, P, {"status_cd": code("2001", "종료"), "active_only": False}).json()["badges"]["late"] == 3


def test_default_sort_status_then_due_date(db, make_user, login_as, monkeypatch):
    """# 02 5.1 기본 정렬: 상태(지연 → 진행중 → 시작전 → 홀드 → 종료), 그 안에서 납기일."""
    pm = make_user("s4pm", ["PM"])
    with db() as s:
        spec = [("TS4-1", "종료", "2027-01-01"), ("TS4-2", "시작전", "2027-06-01"), ("TS4-3", "지연", "2027-09-01"), ("TS4-4", "지연", "2027-02-01"),
                ("TS4-5", "홀드", "2027-01-01"), ("TS4-6", "진행중", None), ("TS4-7", "진행중", "2027-03-01")]
        ids = {}
        for no, st, due in spec:
            p = mkproj(s, no, pm=pm, status=st, mgmt="종료" if st == "종료" else ("홀드" if st == "홀드" else "진행"))
            ids[p.pjt_seq] = due
    patch(monkeypatch, "mf", list_units=lambda s, pjt_seq=None, pjt_seqs=None: [
        {"unit_seq": i, "pjt_seq": pid, "erp_unit_no": "U", "due_date": date.fromisoformat(d), "shipped": False}
        for i, (pid, d) in enumerate(ids.items(), 1) if d and pid in (pjt_seqs or [pjt_seq])])
    rs = mine(rows(query(login_as("s4pm"), P, {"active_only": False})), "TS4-")
    assert [r["pjt_no"] for r in rs] == ["TS4-4", "TS4-3", "TS4-7", "TS4-6", "TS4-2", "TS4-5", "TS4-1"]


def test_conditions_dept_pm_type_kind_period_mine_bizunit(db, make_user, make_dept, login_as):
    """# 02 5.1 조회조건: 사업부, 수행부서(하위 포함), PM, 프로젝트유형, 구분, 기간(계획기간이 겹치는 프로젝트), 내 프로젝트만."""
    top, sub = make_dept("TS5T", "시험 상위부서"), make_dept("TS5S", "시험 하위부서")
    from pms.modules.sy.models import SyDept

    with db() as s:
        s.get(SyDept, sub).up_dept_seq = top
    exe = make_user("s5exe", ["EXEC"])
    pm_a, pm_b = make_user("s5pma", ["PM"]), make_user("s5pmb", ["PM"])
    with db() as s:
        t1 = PjType(type_name="시험유형1", is_auto_created=False, use_yn=True)
        t2 = PjType(type_name="시험유형2", is_auto_created=False, use_yn=True)
        s.add_all([t1, t2])
        s.flush()
        mkproj(s, "TS5-1", pm=pm_a, resp_dept_seq=top, type_seq=t1.type_seq, plan=(date(2027, 1, 1), date(2027, 3, 31)))
        mkproj(s, "TS5-2", pm=pm_b, resp_dept_seq=sub, type_seq=t2.type_seq, kind="해외 수주", plan=(date(2027, 4, 1), date(2027, 6, 30)))
        mkproj(s, "TS5-3", pm=pm_b, resp_dept_seq=None, type_seq=t2.type_seq, plan=(date(2028, 1, 1), date(2028, 12, 31)))
        from pms.modules.pj.models import PjProject

        for no in ("TS5-1", "TS5-2"):
            s.scalars(select(PjProject).where(PjProject.erp_pjt_no == no)).one().biz_unit_cd = "TS5BU"
        join(s, s.scalars(select(PjProject).where(PjProject.erp_pjt_no == "TS5-3")).one(), exe, "조회")
        from pms.modules.sy.models import SyBizUnit

        s.add(SyBizUnit(biz_unit_cd="TS5BU", biz_unit_name="시험사업부", use_yn=True, sort_no=99))
        s.flush()
        bu_seq = s.scalars(select(SyBizUnit.biz_unit_seq).where(SyBizUnit.biz_unit_cd == "TS5BU")).one()
        t1s, t2s = t1.type_seq, t2.type_seq
    c = login_as("s5exe")
    got = lambda cond: sorted(r["pjt_no"] for r in mine(rows(query(c, P, {"active_only": False, **cond})), "TS5-"))  # noqa: E731
    assert got({}) == ["TS5-1", "TS5-2", "TS5-3"]
    assert got({"resp_dept_seq": top, "include_sub": True}) == ["TS5-1", "TS5-2"]  # 하위 부서 포함
    assert got({"resp_dept_seq": top, "include_sub": False}) == ["TS5-1"]
    assert got({"pm_user_seq": pm_b}) == ["TS5-2", "TS5-3"]
    assert got({"type_seq": t1s}) == ["TS5-1"] and got({"type_seq": t2s}) == ["TS5-2", "TS5-3"]
    assert got({"kind_cd": code("2003", "해외 수주")}) == ["TS5-2"]
    assert got({"period_from": "2027-03-15", "period_to": "2027-04-15"}) == ["TS5-1", "TS5-2"]  # 겹침
    assert got({"period_from": "2027-07-01"}) == ["TS5-3"] and got({"period_to": "2026-12-31"}) == []
    assert got({"mine": True}) == ["TS5-3"]  # 내가 팀원인 프로젝트
    assert got({"biz_unit_seq": bu_seq}) == ["TS5-1", "TS5-2"]


def test_jump_opens_summary_with_project_cond(db, make_user, login_as):
    """# 02 5.1 행을 누르면 그 프로젝트의 요약정보(02-03)로 간다. Jump 응답은 조회 화면이라 `{program_id, cond: {pjt_seq}}`."""
    pm = make_user("s6pm", ["PM"])
    with db() as s:
        p = mkproj(s, "TS6-1", pm=pm).pjt_seq
    c = login_as("s6pm")
    d = c.get(url(P, "def")).json()["def"]
    assert d["jumps"] == [{"id": "open_summary", "label": "요약정보", "target": "02-03", "from": "sheet1"}, {"id": "open_wbs", "label": "작업", "target": "02-06", "from": "sheet1"}] and d["sheets"][0]["dblclick_jump"] == "open_summary"
    r = c.post(url(P, "jump/open_summary"), json={"rows": [{"pjt_seq": p}]})
    assert r.status_code == 200 and r.json() == {"program_id": "02-03", "cond": {"pjt_seq": p}}
    assert c.post(url(P, "jump/open_summary"), json={"rows": []}).status_code == 422


def test_excel_uses_the_visible_rows_and_01_download_check(db, make_user, login_as):
    """# 02 5.1 엑셀 다운로드는 01 `check_excel_download`를 거친다. 사내 이하 프로젝트는 그대로, 대외비가 섞이면 사유가 필요하다(409 `reason_required`)."""
    pm = make_user("s7pm", ["PM"])
    with db() as s:
        mkproj(s, "TS7-1", pm=pm, name="사내 프로젝트")
    c = login_as("s7pm")
    r = c.get(url(P, "excel"), params={"active_only": "false"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/vnd.openxmlformats")
    from io import BytesIO

    from openpyxl import load_workbook

    ws = load_workbook(BytesIO(r.content)).worksheets[0]
    flat = [str(c_.value) for row in ws.iter_rows() for c_ in row if c_.value is not None]
    assert "사내 프로젝트" in flat and "TS7-1" in flat
    with db() as s:
        mkproj(s, "TS7-2", pm=pm, name="대외비 프로젝트", grade="대외비")
    r = c.get(url(P, "excel"), params={"active_only": "false"})
    assert r.status_code in (409, 403), r.text  # 대외비는 사유 또는 권한이 필요하다(01 7.4절)
    if r.status_code == 409:
        assert r.json()["code"] == "reason_required"
