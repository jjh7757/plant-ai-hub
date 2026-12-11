"""시연 조직·사용자 (PMS 01 3.4절): ERP 시연 seed가 IF-PMS-01로 넘어온 모습.

ERP가 보내는 본문(`{kind: "full", biz_units[], depts[], emps[]}`, 행 모양은 `erp.modules.hr.org_sync`)을 이 파일이 직접 만들어
`apply_org_sync`에 넣는다(메일은 보내지 않는다). 사업단위 4개, 부서 21개, 사원 20명 + 외부직원 3명이다.

**동기화 기준 시각은 고정된 옛 시각이다(`BASE_CHANGED_AT`).** 행의 `changed_at`이 reset한 시각이면 PMS를 ERP보다 늦게 reset했을 때 ERP의 실제 조직
동기화(그 `changed_at`이 ERP를 reset한 시각)가 "옛 값"으로 버려진다. 고정된 옛 시각이면 ERP가 보낸 것이 언제나 새 값이라 반영된다.
외부직원 중 구태오(`X260001`, 한결비파괴검사(주))와 정민규(`X260012`, 다온비파괴검사(주))는 ERP가 실제로 보낸 본문(`demo_fixture/erp_outbox.json`의
IF-PMS-01 두 건)의 행을 그대로 쓴다. 두 사람의 값(이메일·소속업체)과 `changed_at`(2026-03-30·2026-12-24)이 ERP 것이라야 ERP의 실제 수신이 값을 바꾸지 않는다.

- 3.4절 표의 11명(정민아·김도윤·한지우·이하늘·오세훈·박서준·최유진·정민규·윤가영·서동민·강태호)은 사번·이름·부서·직책·고용형태가 표 그대로다.
  ERP 시연 seed에 같은 사번이 있으면 그 값(직급·이메일)을 따랐다. ERP 시연에만 있는 사람 8명과 외부직원 송지호(`X250031`)도 같이 넘어온다.
  표의 정민규(`X260012`, 소속외근로자, 다온비파괴검사(주))와 ERP 시연에만 있는 외부직원 구태오(`X260001`)는 ERP가 실제로 보낸 행(직급·직책 없음)이다.
- 권한그룹: 기본 그룹(`GENERAL` 또는 `PARTNER`)은 동기화가 `auto_yn` 1로 넣고, 표의 나머지 배정(PMO·PM·AUDIT·SYSADMIN·EXEC)은 `auto_yn` 0으로 넣는다.
- 시연 사용자는 모두 같은 비밀번호(`DEMO_PASSWORD`, 비밀번호유형 `정상`)다. **개발용 시연 계정이다**(운영에서는 쓰지 않는다).
  `SYSADMIN`·`PARTNER`는 2단계 인증 대상이라 인증번호가 `data/mail.log`에 남는다.
- "P1 역할" 열(팀 구성)은 02의 일이라 넣지 않는다.
"""

from __future__ import annotations

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.security import hash_password

from ..models import SyRoleGroup, SyRoleGroupMember, SyUser
from ..org_sync import apply_org_sync
from ..services import audit

ORDER = 800

DEMO_PASSWORD = "Demo#pass2027"  # 시연 사용자 전원의 비밀번호(개발용)
BASE_CHANGED_AT = "2026-03-01T00:00:00"  # seed 행의 `changed_at`: reset 시각이 아니라 고정된 옛 시각(위 설명). 시연의 첫 사건(2026-03-02)보다 앞선다

# ERP 시연 seed(`hr/seed/s300_org.py`)와 같다: (사업단위코드, 이름)
BIZ_UNITS = [("P1", "본사·1공장"), ("P2", "2공장"), ("P3", "3공장"), ("S1", "서울사무소")]
# (부서코드, 부서명, 상위부서코드, 사업단위코드)
DEPTS = [
    ("D100", "경영지원본부", None, "P1"), ("D110", "인사팀", "D100", "P1"), ("D120", "재무팀", "D100", "P1"),
    ("D130", "정보보안팀", "D100", "P1"), ("D200", "영업본부", None, "S1"), ("D210", "국내영업팀", "D200", "S1"),
    ("D220", "해외영업팀", "D200", "S1"), ("D300", "사업관리본부", None, "P1"), ("D310", "PM팀", "D300", "P1"),
    ("D400", "설계본부", None, "P1"), ("D410", "기계설계팀", "D400", "P1"), ("D420", "전기설계팀", "D400", "P1"),
    ("D500", "구매팀", None, "P1"), ("D600", "생산본부", None, "P1"), ("D610", "생산관리팀", "D600", "P1"),
    ("D620", "제관팀", "D600", "P1"), ("D630", "용접팀", "D600", "P1"), ("D640", "조립팀", "D600", "P1"),
    ("D700", "품질보증팀", None, "P1"), ("D710", "검사팀", "D700", "P1"), ("D720", "NDE팀", "D700", "P1"),
]
# ERP 소분류 코드는 ERP 시연 seed의 대분류 순서대로 `대분류 + 3자리`다(2004 직급, 2005 직책, 2003 재직구분, 2002 고용형태)
GRADES = ["사원", "주임", "대리", "과장", "차장", "부장", "이사", "상무", "전무", "대표이사"]
DUTIES = ["팀원", "파트장", "팀장", "공장장", "본부장", "대표"]
EMPLOY = {"정규직": "2002001", "기간제": "2002002", "소속외근로자": "2002003"}
STATUS = {"재직": "2003001", "휴직": "2003002", "퇴직": "2003003"}

# (사번, 이름, 부서코드, 직급, 직책, 이메일 머리) — ERP 시연 사원 20명. 3.4절 표의 사번은 ★
PEOPLE = [
    ("150012", "김도윤", "D310", "대리", "팀원", "doyun.kim"),      # ★
    ("080003", "정민아", "D310", "부장", "팀장", "mina.jung"),      # ★
    ("160021", "한지우", "D410", "과장", "팀원", "jiwoo.han"),      # ★
    ("200031", "이하늘", "D500", "사원", "팀원", "haneul.lee"),     # ★
    ("170031", "오세훈", "D610", "과장", "팀원", "sehun.oh"),       # ★
    ("190027", "박서준", "D630", "사원", "팀원", "seojun.park"),    # ★
    ("210044", "최유진", "D720", "주임", "팀원", "yujin.choi"),     # ★
    ("090014", "강태민", "D710", "대리", "팀원", "taemin.kang"),
    ("130027", "윤가람", "D710", "주임", "팀원", "garam.yoon"),
    ("160022", "임도현", "D630", "사원", "팀원", "dohyun.lim"),
    ("180041", "장하준", "D630", "사원", "팀원", "hajun.jang"),
    ("050001", "강태호", "D100", "대표이사", "대표", "taeho.kang"),  # ★
    ("070002", "배성훈", "D300", "상무", "본부장", "sunghoon.bae"),
    ("090011", "임수빈", "D120", "부장", "팀장", "subin.lim"),
    ("100009", "노은정", "D500", "차장", "팀장", "eunjung.noh"),
    ("140019", "조현우", "D120", "과장", "파트장", "hyunwoo.jo"),
    ("220018", "황지민", "D120", "사원", "팀원", "jimin.hwang"),
    ("110008", "윤가영", "D130", "차장", "팀장", "gayoung.yoon"),  # ★
    ("120015", "서동민", "D130", "과장", "팀원", "dongmin.seo"),    # ★
    ("120024", "백다은", "D110", "대리", "팀원", "daeun.baek"),     # ERP 인사 담당(인사발령·사원등록). PMS에는 로그인이 필요 없어 시연 비밀번호를 주지 않는다(NO_LOGIN)
]
# PMS에 로그인할 일이 없는 사람: 조직 동기화가 계정을 자동으로 만들지만(`apply_org_sync`) 시연 비밀번호는 주지 않는다
NO_LOGIN = {"120024"}
# (사번, 이름, 근무부서코드, 이메일 머리, 소속업체) — 외부직원(소속외근로자) 송지호(ERP 시연). 구태오·정민규는 ERP가 보낸 행을 그대로 쓴다(`ext_rows`)
EXT_PEOPLE = [
    ("X250031", "송지호", "D630", "jiho.song", "한울산업(주)"),
]


def ext_rows() -> list[dict]:
    """ERP가 실제로 보낸 외부직원 행(견본 파일의 IF-PMS-01 건들). `changed_at`도 ERP가 쓴 값 그대로다."""
    from pms import demo

    return [row for r in demo.erp_fixture("IF-PMS-01") for row in (r["payload"].get("emps") or [])]
# 3.4절 표의 권한그룹 배정(기본 그룹 GENERAL·PARTNER는 동기화가 넣는다)
GROUPS = {"080003": ["PMO"], "150012": ["PM"], "110008": ["AUDIT"], "120015": ["SYSADMIN"], "050001": ["EXEC"]}


def _cv(table: dict, name: str) -> dict:
    return {"code": table[name], "name": name}


def build_payload() -> dict:
    """ERP가 IF-PMS-01로 보내는 모양의 전체(`full`) 본문."""
    at = BASE_CHANGED_AT
    emps = []
    for no, name, dept, grade, duty, mail in PEOPLE:
        emps.append({"emp_no": no, "emp_name": name, "email": f"{mail}@example.local", "dept_cd": dept,
                     "grade": {"code": f"2004{GRADES.index(grade) + 1:03d}", "name": grade},
                     "duty": {"code": f"2005{DUTIES.index(duty) + 1:03d}", "name": duty},
                     "work_status": _cv(STATUS, "재직"), "employ_type": _cv(EMPLOY, "정규직"), "cust_name": None,
                     "changed_at": at})
    for no, name, dept, mail, cust in EXT_PEOPLE:
        emps.append({"emp_no": no, "emp_name": name, "email": f"{mail}@example.local", "dept_cd": dept, "grade": None,
                     "duty": None, "work_status": _cv(STATUS, "재직"), "employ_type": _cv(EMPLOY, "소속외근로자"),
                     "cust_name": cust, "changed_at": at})
    emps += ext_rows()
    return {"kind": "full",
            "biz_units": [{"biz_unit_cd": cd, "biz_unit_name": name, "use_yn": True, "changed_at": at} for cd, name in BIZ_UNITS],
            "depts": [{"dept_cd": cd, "dept_name": name, "up_dept_cd": up, "biz_unit_cd": bu, "use_yn": True, "changed_at": at}
                      for cd, name, up, bu in DEPTS],
            "emps": emps}


def run(s):
    out = apply_org_sync(s, build_payload(), send_mail=False)
    if out["errors"]:
        raise RuntimeError(f"시연 조직 seed 오류: {out['errors']}")
    pw_hash = hash_password(DEMO_PASSWORD)
    normal = code("1007", "정상", session=s)
    now = clock.now()
    demo_nos = [p[0] for p in PEOPLE if p[0] not in NO_LOGIN] + [p[0] for p in EXT_PEOPLE] + [r["emp_no"] for r in ext_rows()]
    users = {u.emp_no: u for u in s.scalars(select(SyUser).where(SyUser.emp_no.in_(demo_nos)))}
    for u in users.values():
        u.pw_hash, u.pw_type_cd, u.pw_changed_at, u.pw_prev_hash = pw_hash, normal, now, None
    groups = {g.group_cd: g for g in s.scalars(select(SyRoleGroup))}
    for no, gcds in GROUPS.items():
        u = users[no]
        for gcd in gcds:
            g = groups[gcd]
            if s.get(SyRoleGroupMember, (g.group_seq, u.user_seq)) is None:
                s.add(SyRoleGroupMember(group_seq=g.group_seq, user_seq=u.user_seq, auto_yn=False))
                s.flush()
                audit("권한그룹구성원변경", "sy_role_group_member", u.user_seq, f"{u.login_id} / {gcd}", None,
                      {"group": gcd, "action": "추가"}, "시연 seed(3.4절)", session=s)
