"""이음 일람표 화면(04-10·04-11·04-18)이 함께 쓰는 칸·코드도움·도우미 (MES 04 5.18·5.19·5.26절).

- 코드도움 `wd_wps`(WPS 번호·제목)와 `wd_joint_type`(이음유형 약호·이름). 이음 시트의 WPS·이음유형 칸이 쓴다.
- 칸 목록: 이음 시트(04-10), 검사 요구·이력 탭, 04-11의 작업지시 요약과 이음 행, 04-18의 미리 보기 본문.
- Jump로 다른 일람표 화면을 열 때의 조회조건(`공장`+작업지시번호): `plant_cond_values`·`wo_cond`.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common.errors import Forbidden
from plant_common.screen import F, HelpRequest, ScreenContext, codehelp

from .... import lookups
from ...md.models import MdPlant
from ...wo.models import WoWorkorder
from ..models import WdJointType, WdWps
from ...md.screens._common import read_plants
from ._common import MM, PCT  # noqa: F401  (다른 화면이 같이 쓴다)

if "wd_wps" not in lookups.LOOKUPS:
    lookups.register_lookup("wd_wps", WdWps, "wps_seq", "wps_no", "title", code_suffix="_no")
if "wd_joint_type" not in lookups.LOOKUPS:
    lookups.register_lookup("wd_joint_type", WdJointType, "jt_seq", "jt_abbr", "jt_name")


@codehelp("wd_wps", columns=[("wd_wps_no", "WPS 번호"), ("wd_wps_nm", "제목"), ("current_rev_no", "유효 Rev")], value="wd_wps_seq")
def wps_help(h: HelpRequest) -> list[dict]:
    """유효 개정이 있는 WPS(일람표의 이음에 고를 수 있는 것)."""
    from ..models import WdWpsRev

    s = h.session
    q = select(WdWps).where(WdWps.use_yn == True, WdWps.current_rev_seq.is_not(None))  # noqa: E712
    if h.q:
        q = q.where(WdWps.wps_no.contains(h.q) | WdWps.title.contains(h.q))
    out = []
    for w in s.scalars(q.order_by(WdWps.wps_no).limit(h.limit)):
        rev = s.get(WdWpsRev, w.current_rev_seq)
        out.append({"wd_wps_seq": w.wps_seq, "wd_wps_no": w.wps_no, "wd_wps_nm": w.title, "current_rev_no": rev.rev_no if rev else None})
    return out


@codehelp("wd_joint_type", columns=[("wd_joint_type_cd", "약호"), ("wd_joint_type_nm", "이음유형"), ("weld_form", "용접 형태")], value="wd_joint_type_seq")
def joint_type_help(h: HelpRequest) -> list[dict]:
    q = select(WdJointType).where(WdJointType.use_yn == True)  # noqa: E712
    if h.q:
        q = q.where(WdJointType.jt_abbr.contains(h.q.upper()) | WdJointType.jt_name.contains(h.q))
    return [{"wd_joint_type_seq": t.jt_seq, "wd_joint_type_cd": t.jt_abbr, "wd_joint_type_nm": t.jt_name, "weld_form": t.weld_form}
            for t in h.session.scalars(q.order_by(WdJointType.sort_no, WdJointType.jt_seq).limit(h.limit))]


# ---------------------------------------------------------------- 04-10 칸

JOINT_COLS = [
    F("joint_seq", "이음", "int", hidden=True),
    F("wps_rev_seq", "WPS 개정", "int", hidden=True),
    F("combo_seq", "조합", "int", hidden=True),
    F("base_a_seq", "모재 A 키", "int", hidden=True),
    F("base_b_seq", "모재 B 키", "int", hidden=True),
    F("joint_no", "이음번호", readonly=True, width=110),
    F("jt_seq", "이음유형", "help", help="wd_joint_type", required=True, key_edit=True, width=100),
    F("sheet_no", "도면 시트", width=70),
    F("location", "위치", required=True, width=90),
    F("weld_position", "자세", required=True, width=60),
    F("od_mm", "외경(mm)", "rate", width=80),
    F("thk_mm", "두께(mm)", "rate", required=True, width=80),
    F("base_a_kind", "모재 A 구분", "code", major="3515", width=80),
    F("base_a_no", "모재 A 번호", width=130),
    F("base_b_kind", "모재 B 구분", "code", major="3515", width=80),
    F("base_b_no", "모재 B 번호", width=130),
    F("base_a_p_no", "모재 A P번호", readonly=True, width=70),
    F("base_b_p_no", "모재 B P번호", readonly=True, width=70),
    F("base_a_heat", "용해번호 A", readonly=True, width=100),
    F("base_b_heat", "용해번호 B", readonly=True, width=100),
    F("wps_seq", "WPS", "help", help="wd_wps", required=True, width=110),
    F("rev_no", "Rev", width=50),
    F("combo_no", "조합 번호", "int", width=70),
    F("pwht_req", "PWHT 요구", "check", width=70),
    F("status", "상태", "code", major="4504", readonly=True, width=70),
    F("is_void", "무효", "check", readonly=True, width=50),
    F("void_reason", "무효 사유", readonly=True, width=140),
    F("remark", "비고", width=140),
    F("issue_text", "확정 전 확인", readonly=True, width=240),
]

NDE_COLS = [
    F("nde_seq", "검사 요구", "int", hidden=True),
    F("joint_seq", "이음", "int", hidden=True),
    F("joint_no", "이음번호", readonly=True, width=110),
    F("repair_rev", "차수", "int", readonly=True, width=50),
    F("insp_item_seq", "방법", "help", help="wd_insp_item", required=True, width=160),
    F("extent_pct", "범위(%)", "rate", required=True, width=80),
    F("stage", "시점", "code", major="4508", required=True, width=80),
    F("req_status", "상태", "code", major="4509", readonly=True, width=70),
    F("insp_no", "검사번호", readonly=True, width=120),
    F("src_note", "생긴 곳", readonly=True, width=90),
]

HIST_COLS = [
    F("at", "일시", "datetime", readonly=True, width=140),
    F("joint_no", "이음번호", readonly=True, width=110),
    F("event", "사건", "code", major="4521", readonly=True, width=80),
    F("from_status", "이전 상태", "code", major="4504", readonly=True, width=70),
    F("to_status", "이후 상태", "code", major="4504", readonly=True, width=70),
    F("repair_rev", "차수", "int", readonly=True, width=50),
    F("ref_text", "참조", readonly=True, width=140),
    F("src", "경로", readonly=True, width=70),
    F("by_user_nm", "한 사람", readonly=True, width=90),
    F("detail", "내용", readonly=True, width=300),
]

# ---------------------------------------------------------------- 04-11·04-18 이음 행 보기 칸 (본문)

DISPLAY_COLS = [
    F("joint_seq", "이음", "int", hidden=True),
    F("wo_seq", "작업지시", "int", hidden=True),
    F("joint_no", "이음번호", readonly=True, width=110),
    F("status_text", "상태", readonly=True, width=90),
    F("repair_rev", "차수", "int", readonly=True, width=50),
    F("jt_abbr", "유형", readonly=True, width=50),
    F("jt_name", "이음유형", readonly=True, width=110),
    F("sheet_no", "도면 시트", readonly=True, width=60),
    F("location", "위치", readonly=True, width=80),
    F("weld_position", "자세", readonly=True, width=50),
    F("od_mm", "외경(mm)", "rate", readonly=True, width=70),
    F("thk_mm", "두께(mm)", "rate", readonly=True, width=70),
    F("wps_text", "WPS·Rev", readonly=True, width=140),
    F("combo_no", "조합", "int", readonly=True, width=50),
    F("welders_text", "용접사", readonly=True, width=110),
    F("filler_text", "재료 분류", readonly=True, width=100),
    F("lots_text", "재료 Lot", readonly=True, width=120),
    F("base_a_text", "모재 A (번호·용해번호)", readonly=True, width=180),
    F("base_b_text", "모재 B (번호·용해번호)", readonly=True, width=180),
    F("preheat_text", "예열(최소~최대)", readonly=True, width=90),
    F("interpass_text", "층간(최소~최대)", readonly=True, width=90),
    F("fitup_at", "취부일", "datetime", readonly=True, width=130),
    F("welded_at", "용접 완료일", "datetime", readonly=True, width=130),
    F("nde_text", "검사 요구와 결과", readonly=True, width=240),
    F("last_insp_no", "최근 검사번호", readonly=True, width=110),
    F("pwht_charge_no", "PWHT 차지", readonly=True, width=110),
    F("pwht_done_at", "PWHT 일", "datetime", readonly=True, width=130),
    F("ncr_no", "부적합번호", readonly=True, width=110),
]

WO_SUM_COLS = [
    F("wo_seq", "작업지시", "int", hidden=True),
    F("erp_wo_no", "작업지시번호", readonly=True, width=120),
    F("item_name", "품명", readonly=True, width=200),
    F("joint_cnt", "이음 수", "int", readonly=True, width=70),
    F("cnt_not_started", "미착수", "int", readonly=True, width=60),
    F("cnt_fitup", "취부", "int", readonly=True, width=60),
    F("cnt_welding", "용접", "int", readonly=True, width=60),
    F("cnt_wait_insp", "검사대기", "int", readonly=True, width=70),
    F("cnt_pass", "합격", "int", readonly=True, width=60),
    F("cnt_fail", "불합격", "int", readonly=True, width=60),
    F("cnt_repair", "보수", "int", readonly=True, width=60),
    F("repair_open", "보수 차수 열린 수", "int", readonly=True, width=110),
    F("progress_pct", "용접 진척(%)", "rate", readonly=True, width=90),
]


# ---------------------------------------------------------------- Jump 조건


def plant_cond_values(s: Session, plant_seq: int | None) -> dict:
    """대상 화면의 조회조건 `공장`(코드도움 칸 `plant_seq`)을 채울 값."""
    if plant_seq is None:
        return {}
    p = s.get(MdPlant, plant_seq)
    return {"plant_seq": plant_seq, "plant_cd": p.biz_unit_cd if p else None, "plant_nm": p.plant_name if p else None}


def wo_cond(ctx: ScreenContext, row: dict, **extra) -> dict:
    """고른 행(작업지시 키·번호나 공장·작업지시번호)에서 `{plant_seq(+_cd·_nm), erp_wo_no}`. 행에 공장이 없으면 작업지시에서 찾는다."""
    s = ctx.session
    plant = row.get("plant_seq")
    wo_no = row.get("erp_wo_no") or None
    wo = None
    if row.get("wo_seq"):
        wo = s.get(WoWorkorder, int(row["wo_seq"]))
    elif wo_no:
        wo = s.scalars(select(WoWorkorder).where(WoWorkorder.erp_wo_no == str(wo_no).strip())).first()
    if wo is not None:
        if wo.plant_seq not in read_plants(ctx):  # 읽기 범위 밖 공장의 작업지시번호·공장은 돌려주지 않는다
            raise Forbidden("이 작업지시를 볼 수 있는 데이터 권한이 없습니다.")
        plant, wo_no = wo.plant_seq, wo.erp_wo_no
    cond = {**plant_cond_values(s, plant)}
    if wo_no:
        cond["erp_wo_no"] = wo_no
    cond.update({k: v for k, v in extra.items() if v is not None})
    return cond
