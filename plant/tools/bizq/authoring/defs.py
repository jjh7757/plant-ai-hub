"""definitions.toml을 쓴다(작성용). 정의마다 코드·설계서의 판정 줄을 근거로 단다."""
from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
sys.path.insert(0, str(Path(__file__).resolve().parent))
from evidence import ROOT, find  # noqa: E402
from author import table_block, evfields  # noqa: E402  (author를 다시 돌린다 — 같은 결과를 쓴다)

BQ = ROOT / "plant/tools/bizq"
DB = sqlite3.connect("file::memory:", uri=True)
for s in ("erp", "mes", "pms"):
    DB.execute(f"ATTACH DATABASE ? AS {s}", ((BQ / "db" / f"{s}.db").as_uri() + "?mode=ro",))
TAB = {"erp": ("sy_minor_code", "minor_cd", "minor_name"), "mes": ("sy_code", "code_cd", "code_name"), "pms": ("sy_code", "code_cd", "code_name")}


def C(system: str, major: str, name: str) -> str:
    t, k, n = TAB[system]
    r = DB.execute(f"SELECT {k} FROM {system}.{t} WHERE major_cd = ? AND {n} = ?", (major, name)).fetchone()
    if not r:
        raise LookupError((system, major, name))
    return f"'{r[0]}'"


W = "docs/설계/30-MES/04-용접관리.md"
INSP = "plant/mes/backend/mes/modules/wd/insp_services.py"
WELD = "plant/mes/backend/mes/modules/wd/weld_services.py"

DEFS = [
    dict(id="CurrentProjectRev", label="지금 차수 프로젝트(ERP)", cls="Project",
         meaning="ERP 프로젝트는 차수가 바뀔 때마다 행이 늘어납니다. 한 프로젝트의 지금 값은 is_current = 1인 한 행입니다. 다른 테이블의 pjt_seq는 차수와 상관없이 같은 값입니다.",
         sql="SELECT p.* FROM erp.pj_project p WHERE p.is_current = 1",
         ev=("docs/설계/10-ERP/02-프로젝트.md", r"현재 차수는 `is_current = 1`인 행이다", 1), also=[("docs/설계/10-ERP/02-프로젝트.md", r"^\| is_current \| bit \| \| 현재 차수 한 줄만 1 \|", 1)]),
    dict(id="ValidWeldJoint", label="유효 용접부", cls="WeldJoint",
         meaning="무효 표시(is_void)가 없는 이음입니다. 무효는 상태가 아니라 표시이고, 무효 이음은 용접 완료 판정과 검사 대상에서 빠집니다. 이음을 셀 때는 보통 유효 용접부만 셉니다.",
         sql="SELECT j.* FROM mes.wd_joint j WHERE j.is_void = 0",
         ev=(W, r"^- 무효는 상태가 아니라 표시\(`is_void`\)다", 1), also=[(WELD, r"def wo_targets", 15)]),
    dict(id="NotStartedWeldJoint", label="미착수 용접부", cls="WeldJoint",
         meaning="일람표에 등록했고 아직 취부하지 않은 유효 이음입니다. 합격 취부 기록을 저장하면 `취부`가 되고, 그 취부를 취소하면 다시 `미착수`가 됩니다.",
         sql=f"SELECT j.* FROM mes.wd_joint j WHERE j.status = {C('mes','4504','미착수')} AND j.is_void = 0",
         ev=(W, r"^\| 미착수 \| 일람표에 이음 저장 \|", 1), also=[(WELD, r"j.status = _c\(\"4504\", \"취부\", s\) if _n\(j.status, s\) == \"미착수\"", 3)]),
    dict(id="AwaitingInspectionWeldJoint", label="검사대기 용접부", cls="WeldJoint",
         meaning="용접은 끝났고 지금 차수의 검사 요구 중 `대기`·`보류`가 남은 유효 이음입니다.",
         sql=f"SELECT j.* FROM mes.wd_joint j WHERE j.status = {C('mes','4504','검사대기')} AND j.is_void = 0",
         ev=(WELD, r"def status_after_weld", 6), also=[(INSP, r"def recalc_status", 9)]),
    dict(id="PassedWeldJoint", label="합격 용접부", cls="WeldJoint",
         meaning="지금 차수의 검사 요구가 모두 `합격`·`면제`인(또는 요구가 없는) 유효 이음입니다. 검사 확정이 이음 상태를 다시 계산해 정합니다.",
         sql=f"SELECT j.* FROM mes.wd_joint j WHERE j.status = {C('mes','4504','합격')} AND j.is_void = 0",
         ev=(INSP, r"def recalc_status", 9)),
    dict(id="FailedWeldJoint", label="불합격 용접부", cls="WeldJoint",
         meaning="확정된 검사의 판정이 반영되어 지금 차수의 검사 요구 중 하나라도 `불합격`인 유효 이음입니다. 보수 차수가 열려도 첫 보수 기록 전까지는 `불합격`이고, 보수를 시작하면 `보수`가 됩니다.",
         sql=f"SELECT j.* FROM mes.wd_joint j WHERE j.status = {C('mes','4504','불합격')} AND j.is_void = 0",
         ev=(INSP, r"def recalc_status", 9), also=[(W, r"^- 보수 차수가 열려도\(`joint_start_repair`\) 첫 보수 기록 전까지는 `불합격`이다", 1)]),
    dict(id="OpenInspectionRequirement", label="끝나지 않은 검사 요구", cls="InspectionRequirement",
         meaning="유효 이음의 지금 차수(wd_joint.repair_rev) 검사 요구 중 상태가 `대기`·`보류`인 것입니다. 보수 취소로 무효 표시한 요구(src_note가 '보수 취소(무효)'로 시작)는 뺍니다. 검사항목별로 보려면 insp_item_seq를 검사항목(md_insp_item.insp_item_cd)으로 거릅니다.",
         sql=(f"SELECT n.* FROM mes.wd_joint_nde n JOIN mes.wd_joint j ON j.joint_seq = n.joint_seq "
              f"WHERE j.is_void = 0 AND n.repair_rev = j.repair_rev AND n.req_status IN ({C('mes','4509','대기')}, {C('mes','4509','보류')}) "
              f"AND COALESCE(n.src_note, '') NOT LIKE '보수 취소(무효)%'"),
         ev=(WELD, r"def status_after_weld", 6), also=[(WELD, r"def nde_rows", 4), (WELD, r"^VOID_NOTE = ", 1)]),
    dict(id="JointWithOpenInspection", label="검사가 남은 용접부", cls="WeldJoint",
         meaning="끝나지 않은 검사 요구가 하나라도 있는 유효 이음입니다. 용접이 끝났으면 상태가 `검사대기`이고, 아직 용접 전이면(미착수·취부) 요구는 `대기`로 미리 있습니다.",
         sql=(f"SELECT j.* FROM mes.wd_joint j WHERE j.is_void = 0 AND EXISTS (SELECT 1 FROM mes.wd_joint_nde n WHERE n.joint_seq = j.joint_seq "
              f"AND n.repair_rev = j.repair_rev AND n.req_status IN ({C('mes','4509','대기')}, {C('mes','4509','보류')}) AND COALESCE(n.src_note, '') NOT LIKE '보수 취소(무효)%')"),
         ev=(WELD, r"def status_after_weld", 6), also=[(WELD, r"def nde_rows", 4)]),
    dict(id="WeldDoneJointRev", label="용접이 끝난 이음 차수", cls="WeldRecord",
         meaning="이음 × 차수의 용접 기록 중 취소가 아니고 상태가 `완료`이며 진행 중인 패스가 없는 것입니다. 작업지시의 용접 완료 판정(wo_weld_done)이 이 기준으로 셉니다.",
         sql=(f"SELECT w.* FROM mes.wd_weld w WHERE w.status = {C('mes','4522','완료')} AND NOT EXISTS (SELECT 1 FROM mes.wd_weld_pass p "
              f"WHERE p.weld_seq = w.weld_seq AND p.status = {C('mes','4523','진행')})"),
         ev=(WELD, r"welded, pending = 0, \[\]", 9), also=[(WELD, r"def weld_of", 4), (WELD, r"def wo_targets", 15)]),
    dict(id="ConfirmedInspection", label="확정된 검사", cls="Inspection",
         meaning="상태가 `확정`인 MES 검사 기록입니다. 비파괴검사는 확정할 때 이음별 판정이 검사 요구와 이음 상태에 반영됩니다. `작성` 중인 기록의 판정은 아직 반영되지 않습니다.",
         sql=f"SELECT i.* FROM mes.qi_insp i WHERE i.status = {C('mes','5509','확정')}",
         ev=("plant/mes/backend/mes/modules/qi/insp_services.py", r"if form == \"비파괴검사\" and not witness:", 9)),
    dict(id="OpenNcrMes", label="미결 부적합(MES)", cls="NonConformance",
         meaning="세부 진행(5515)이 `종결`이 아닌 MES 부적합입니다. 초안(번호·상태가 아직 없음)도 들어갑니다. 발행된 것만 보려면 ncr_no가 있는 것으로 거릅니다.",
         sql=f"SELECT n.* FROM mes.nc_ncr n WHERE n.detail_step <> {C('mes','5515','종결')}",
         ev=("plant/mes/backend/mes/modules/nc/ncr_services.py", r"def _same_open", 13)),
    dict(id="OpenNcrPms", label="미결 부적합(PMS)", cls="NonConformance",
         meaning="PMS가 받은 부적합 중 미결 표시(is_open)가 켜져 있고 ERP에서 없어지지 않은 것입니다. 상태가 발행·처리중·재검사대기면 미결, 종결이면 닫힌 것입니다(모르는 상태값이면 미결).",
         sql="SELECT n.* FROM pms.mf_ncr n WHERE n.is_open = 1 AND n.is_gone = 0",
         ev=("plant/pms/backend/pms/modules/mf/ncr.py", r"def select_ncrs", 8), also=[("plant/pms/backend/pms/modules/mf/quality_in.py", r"n.is_open = codes.num\(\"5004\"", 1)]),
    dict(id="OpenRepair", label="열린 보수", cls="Repair",
         meaning="상태가 `대기`·`보수중`·`용접완료`인 보수 차수입니다. `합격`·`불합격`·`취소`는 닫힌 것입니다.",
         sql=f"SELECT r.* FROM mes.wd_repair r WHERE r.status IN ({C('mes','4510','대기')}, {C('mes','4510','보수중')}, {C('mes','4510','용접완료')})",
         ev=(WELD, r"^OPEN_REPAIR = ", 1), also=[(WELD, r"def open_repair_of", 4)]),
    dict(id="UsableIdTag", label="쓸 수 있는 식별표", cls="IdTag",
         meaning="용해번호 대조를 마친(상태 `대조완료`) 식별표 중 그 출고가 ERP에서 출고취소되지 않은 것입니다. 그 밖의 식별표는 자르거나 투입할 수 없습니다.",
         sql=(f"SELECT t.* FROM mes.mt_idtag t JOIN mes.mt_issue i ON i.issue_seq = t.issue_seq WHERE t.status = {C('mes','3511','대조완료')} "
              f"AND i.recv_status <> {C('mes','3509','출고취소')}"),
         ev=("plant/mes/backend/mes/modules/mt/tag_services.py", r"def tag_block_reason", 11)),
    dict(id="WoDispatchedPastDue", label="납기일을 넘겨 배분된 작업지시", cls="WorkOrder",
         meaning="배분한 예정 종료일(plan_end)이 작업지시 납기일(due_date)보다 늦은 MES 작업지시입니다. 배분 화면이 경고(막지 않음)로 알리는 조건입니다. 실제 완료 여부와는 상관없는 계획상의 조건입니다.",
         sql="SELECT w.* FROM mes.wo_workorder w WHERE w.due_date IS NOT NULL AND w.plan_end IS NOT NULL AND w.plan_end > w.due_date",
         ev=("plant/mes/backend/mes/modules/wo/dispatch_services.py", r"if w.due_date is not None and end > w.due_date:", 2)),
    dict(id="LatePoLine", label="납품 지연 발주 줄", cls="PurchaseOrderLine",
         meaning="중단되지 않은 발주 줄 중 지연일수가 0보다 큰 것입니다. 지연일수 = 기준일 − 현재 납품예정일(due_date)이고, 기준일은 미납수량(발주수량 − 납품수량)이 있으면 오늘, 다 납품했으면 마지막 납품일입니다. :today는 오늘(시드 기준일)입니다.",
         sql=("SELECT r.* FROM erp.pu_po_row r WHERE r.is_stopped = 0 AND r.due_date IS NOT NULL AND ("
              "(r.po_qty - r.delv_qty > 0 AND :today > r.due_date) OR "
              "(r.po_qty - r.delv_qty <= 0 AND (SELECT MAX(d.delv_date) FROM erp.pu_delv d JOIN erp.pu_delv_row dr ON dr.delv_seq = d.delv_seq "
              "WHERE dr.from_kind = 'PUPO' AND dr.from_seq = r.po_seq AND dr.from_serl = r.serl) > r.due_date))"),
         params=["today"],
         ev=("plant/erp/backend/erp/modules/pu/po_services.py", r"def delay_days", 9),
         also=[("plant/erp/backend/erp/modules/pu/po_services.py", r"def open_delv_qty", 3), ("plant/erp/backend/erp/modules/pu/po_services.py", r"def last_delv_date", 3)]),
    dict(id="DelayedTaskPms", label="지연 작업(PMS)", cls="WbsTask",
         meaning="PMS가 판정 기준일(judged_on)에 `지연`으로 판정한 작업입니다. 말단 작업은 기준일이 계획 시작일을 지났는데 실적 시작이 없으면 착수지연, 계획 종료일을 지났는데 완료(진척 100%)가 아니면 완료지연입니다. 상위 작업은 아래에 지연이 있으면 지연입니다. 판정은 매일 배치가 저장한 값이므로 기준일을 함께 봅니다.",
         sql=f"SELECT s.* FROM pms.wk_task_state s WHERE s.status_cd = {C('pms','3010','지연')}",
         ev=("plant/pms/backend/pms/modules/wk/judge.py", r"def leaf_state", 19), also=[("plant/pms/backend/pms/modules/wk/judge.py", r"def summary_state", 10)]),
    dict(id="SlowTaskPms", label="지연진행 작업(PMS)", cls="WbsTask",
         meaning="시작한 작업 중 진척률이 계획 진척률보다 낮거나 계획 종료일을 지났거나 공기 초과가 유효한 작업입니다(작업 진행 `지연진행`).",
         sql=f"SELECT s.* FROM pms.wk_task_state s WHERE s.work_status_cd = {C('pms','3020','지연진행')}",
         ev=("plant/pms/backend/pms/modules/wk/judge.py", r"def leaf_state", 19)),
    dict(id="DelayedProjectPms", label="지연 프로젝트(기준일별, PMS)", cls="Project",
         meaning="기준일(base_date)마다 계획 진척률(기준선) − 실적 진척률의 차이가 기준(기본 10) 이상이면 `지연`, −기준 이하면 `선행`, 그 사이는 `정상`, 값이 없으면 `판정 불가`입니다. 기준일마다 한 줄이 쌓입니다.",
         sql=f"SELECT d.* FROM pms.wk_project_delay d WHERE d.judge_cd = {C('pms','3120','지연')}",
         ev=("plant/pms/backend/pms/modules/wk/judge.py", r"def judge_project_delay", 14)),
    dict(id="AtRiskUnit", label="납기 위험·지연 호기(PMS)", cls="Unit",
         meaning="PMS 납기 판정이 `위험`(출하 여유 < 0) 또는 `지연`(기준일 > 현재 납품예정일)인 미납품 호기입니다. 납품한 호기는 `준수`·`지연납품`으로 판정이 끝납니다.",
         sql=f"SELECT u.* FROM pms.mf_unit u WHERE u.due_judge_cd IN ({C('pms','5008','위험')}, {C('pms','5008','지연')})",
         ev=("plant/pms/backend/pms/modules/mf/due.py", r"def decide", 11)),
]

lines = ["""# 업무 정의(업무 질의 온톨로지). 화면·서비스가 그 상태를 어떻게 판정하는지를 코드에서 찾아 그대로 옮겼습니다.
# 근거가 코드·설계서에 없는 정의는 넣지 않았습니다.
#
# id·label = 정의 이름, class = 이 정의에 드는 개체의 클래스(core.ttl), meaning = 뜻,
# sql = 이 정의에 드는 행을 고르는 읽기 질의(테이블은 시스템.테이블), params = 질의의 이름 붙은 값(:today = 오늘, 시드 기준일).
# 코드값은 codes.toml의 값입니다. 근거: source·lines·checked(줄 끝을 \\n으로 맞춘 파일 SHA-256), also는 덧붙인 근거입니다.
"""]
for d in DEFS:
    e = find(*d["ev"])
    also = [find(*a) for a in d.get("also", [])]
    lines.append(table_block("definition", {"id": f"bq:{d['id']}", "label": d["label"], "class": f"bq:{d['cls']}", "meaning": d["meaning"],
                                            "sql": d["sql"], "params": d.get("params"), **evfields(e, also)}))
(BQ / "ontology/definitions.toml").write_text("\n\n".join(lines) + "\n", encoding="utf-8", newline="\n")
print("definitions", len(DEFS))
