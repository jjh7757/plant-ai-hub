"""프로젝트 기본정보 화면 9개(S01·S02·S03·S08·S10~S14)가 모두 등록돼 메뉴에서 "준비 중"이 아닌지, 프로젝트마감이 두 메뉴에 걸리는지 본다."""

from plant_common.screen import REGISTRY

IDS = ["FrmWPJType", "FrmWPJTypeList", "FrmWPJItemDefault", "FrmWPJReportPeriod", "FrmWPJBudgetAcct", "FrmWPJBudgetStruct",
       "FrmWPJAuth", "FrmWPJSuperAuth", "FrmWPJClose"]


def _walk(n, path=()):
    yield n, path
    for c in n.get("children", []):
        yield from _walk(c, path + (n["name"],))


def test_registered_with_definition(admin):
    for pid in IDS:
        assert pid in REGISTRY and REGISTRY[pid].url_module == "pj"
        r = admin.get(f"/api/v1/pj/{pid}/def")
        assert r.status_code == 200, (pid, r.text)
        assert r.json()["auth"]["can_rw"]


def test_menu_implemented(admin):
    menu = admin.get("/api/v1/sy/menu").json()["menu"]
    nodes = {}
    for top in menu:
        for n, path in _walk(top):
            if n.get("program_id") in IDS:
                nodes.setdefault(n["program_id"], []).append((n, path))
    assert set(nodes) == set(IDS)
    for pid, found in nodes.items():
        assert all(n.get("implemented", True) for n, _ in found), pid
    # 프로젝트마감은 [PJT] 기본정보와 [PJT] 프로젝트마감 두 곳에 걸린 화면 하나다
    where = sorted(path[-1] for _, path in nodes["FrmWPJClose"])
    assert where == ["[PJT] 기본정보", "[PJT] 프로젝트마감"]
    assert all(path[-1] == "[PJT] 기본정보" for pid in IDS if pid != "FrmWPJClose" for _, path in nodes[pid])
