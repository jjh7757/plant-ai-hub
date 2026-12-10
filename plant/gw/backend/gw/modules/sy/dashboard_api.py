"""01-03 대시보드 API (그룹웨어 01 5.3절, 7.8절, 9.5절 `GET /api/v1/gw/dashboard`, 백엔드-약속.md 5.3절).

| 주소 | 응답 |
|---|---|
| `GET /api/v1/gw/dashboard` | `{user, counts, widget, shortcuts, refresh_sec, links}` |

- `user` 사용자 카드: `{name, label("김도윤 대리"), initial("김" — 사진 자리), rank, duty, dept_name, emp_no}`.
- `counts` `{pending, progress}`: 결재대기·진행중 건수. **직접 세지 않고** 03의 `ap_counts(user_seq)`의 `pending`·`progress_submitted`를 그대로 쓴다(7.8절:
  결재함과 대시보드의 숫자가 어긋나지 않게). 대결로 내게 온 문서도 결재대기에 센다(03이 판정).
- `widget` 전자결재 위젯: `{rows, tabs: [{box, name, items}]}`. 탭 `결재할 문서`(`결재할문서`)·`진행`(`진행상신`, 내가 상신한 진행 문서), 각 최근 `db.widget_rows`(5)건.
  줄은 03 `ap_box_list`의 출력 중 여덟 칸 `doc_id`·`status_badge`·`title`·`form_name`·`drafter_label`·`dept_name`·`at`·`via_delegate`에
  문서 보기 주소 `url`을 더한 것이다. 제목은 03이 열람 판정을 거쳐 준 것이다(통제기술 자격이 없으면 `***`).
- `shortcuts` 바로가기 줄: 시스템 링크(모든 사원, 순서대로) + 그 사람이 붙인 선택 링크(붙인 순서). 줄 `{shortcut_seq, kind("시스템"|"선택"), label, url, new_tab,
  removable}`. 붙이고 떼는 주소는 `me/shortcuts`(01-06 [바로가기]와 같은 것, `me_api.py`).
- `refresh_sec` = `db.count_refresh_sec`(60): 창이 열려 있으면 이 초마다 다시 부른다. `links`는 누르면 가는 화면 경로다(결재대기 → `결재할 문서`, 진행중 → `진행 > 상신`,
  [더보기] → 03의 전자결재 첫 화면).
- 로그인한 재직 내부사원 모두가 부른다(01-03은 `all_staff`). 본인의 건수·목록만 보인다. 위젯 배치는 고정이고 권한그룹에 따라 달라지지 않는다(5.3절).
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Response

from plant_common.web import Principal, SessionAuth

from ..og.models import OgEmp
from .me_api import EmpScreenApi, me_emp, no_store, selected_links, system_links
from .services import code_name, env_int, user_dept

WIDGET_KEYS = ("doc_id", "status_badge", "title", "form_name", "drafter_label", "dept_name", "at", "via_delegate")  # 5.3절 규칙의 여덟 칸
TABS = [("결재할문서", "결재할 문서"), ("진행상신", "진행")]  # 7.8절: 03 3505의 함 코드, 탭 이름
LINKS = {"pending": "/approval/box/결재할문서", "progress": "/approval/box/진행상신", "more": "/approval"}


def build_dashboard(s, user: Principal) -> dict:
    # 03을 늦게 가져온다(순환 import를 피한다). 01은 03의 처리 결과를 그대로 보인다(9.6절).
    from ..ap.services import ap_box_list, ap_counts

    e: OgEmp = me_emp(s, user)
    dept, _bu = user_dept(s, e)
    grade = code_name(e.grade_cd, session=s)
    rows = env_int("db.widget_rows", 5, session=s)
    counts = ap_counts(user.user_seq, session=s)
    tabs = []
    for box, name in TABS:
        items = []
        for it in ap_box_list(user.user_seq, box, rows, session=s):
            d = {k: it.get(k) for k in WIDGET_KEYS}
            d["url"] = f"/approval/docs/{d['doc_id']}"
            items.append(d)
        tabs.append({"box": box, "name": name, "items": items})
    shortcuts = [{"shortcut_seq": r.shortcut_seq, "kind": "시스템", "label": r.label, "url": r.url, "new_tab": bool(r.new_tab_yn), "removable": False}
                 for r in system_links(s)]
    shortcuts += [{"shortcut_seq": r.shortcut_seq, "kind": "선택", "label": r.label, "url": r.url, "new_tab": bool(r.new_tab_yn), "removable": True}
                  for r in selected_links(s, user.user_seq)]
    return {
        "user": {"name": e.emp_name, "label": f"{e.emp_name} {grade}" if grade else e.emp_name, "initial": e.emp_name[:1], "rank": grade,
                 "duty": code_name(e.duty_cd, session=s), "dept_name": dept.dept_name if dept else None, "emp_no": e.emp_no},
        "counts": {"pending": counts["pending"], "progress": counts["progress_submitted"]},
        "widget": {"rows": rows, "tabs": tabs},
        "shortcuts": shortcuts,
        "refresh_sec": env_int("db.count_refresh_sec", 60, session=s),
        "links": LINKS,
    }


def build_dashboard_router(database, sa: SessionAuth) -> APIRouter:
    r = APIRouter(prefix="/api/v1/gw", tags=["dashboard"])
    user_dep = sa.dependency()
    api = EmpScreenApi(database)

    @r.get("/dashboard", summary="대시보드: 사용자 카드·결재 건수·전자결재 위젯·바로가기 (01-03)")
    def dashboard(response: Response, user: Principal = Depends(user_dep)):
        no_store(response)
        return api.run(user, "01-03", lambda s: build_dashboard(s, user), summary="대시보드")

    return r
