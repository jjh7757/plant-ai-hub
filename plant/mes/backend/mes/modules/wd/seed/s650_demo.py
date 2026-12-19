"""04 용접관리 시연 기준 견본 (04 7.18절): PQR·WPS·용접재료 기준·용접사·자격(WPQ)·연속성 기록. `uv run mes reset`에만 들어간다.

기준 seed(`s600_base.py`)는 "시연 자료(WPS·PQR·용접사·자격 …)는 뒤 시연 seed(ORDER 650대) 몫"이라고 적었다. 그 자리다.
처리를 불러 만든다: `pqr_create`·`pqr_certify`(윤가람 작성, 강태민 인증), `wps_create`·`rev_save_children`·`rev_submit`·`rev_approve`,
`welder_register`, `wpq_create`.

직접 넣은 자리(처리가 없거나 시간을 거슬러 쌓아야 하는 것)
- 용접재료 기준(`wd_consumable`): 04-07 화면의 저장 처리가 화면 틀 안에 있어 seed에서 부르기 어렵다. 값은 7.18절 표.
- 용접재료 품목 `CM-E7018-32`(ERP 기준정보 수신본 모양): 01 seed가 이 품목을 넣지 않았다(7.18절이 쓴다).
- 연속성 기록(`wd_welder_log`)의 지난 사슬: 시험일부터 6개월 안에 끊기지 않게 5개월 간격으로 "용접기록(seed)" 줄을 넣는다.
  설계서가 "마지막 사용"만 적은 사람은 그 날짜까지 이어 붙인다(송지호 GTAW 2026-06-08 등). 줄 수는 설계서에 없다 -> 자체 값.
  장하준 GTAW 2026-12-09는 수동 기록(승인)으로 넣는다(증빙 사진은 생략, 자체).
- 용접사 `W-15`·`W-23`(야간조, "이름·사번 seed")은 01 seed에 사람이 없어 넣지 않았다.
- 드럼 WPS `WPS-SA-004`·PQR(1호기 드럼용)과 PWHT 차지 `HT-2026-0042`는 2호기 용접 흐름과 무관해 넣지 않았다(1호기 몫).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.context import use

from mes.demo_util import freeze_at, pdf, principal, unfreeze, user_seq, worker_seq
from mes.modules.md.models import MdItem
from mes.modules.md.seedkit import as_erp, received
from mes.modules.sy import attach_services as att
from mes.modules.sy.services import system_user
from mes.modules.wd import qual_services as qs
from mes.modules.wd import wps_services as ws
from mes.modules.wd.models import WdConsumable, WdWelderLog, WdWpq, WdWps

ORDER = 650
DEMO = True


def _ctx(s, emp):
    return use(user_seq=user_seq(s, emp), actor_kind="user", actor_label=f"seed(견본 {emp})")


def _pqr(s, no, tested, **kw):
    """윤가람이 넣고 강태민이 인증한 PQR."""
    freeze_at(f"{tested:%Y-%m-%d} 10:00")
    with _ctx(s, "130027"):
        r = ws.pqr_create({"pqr_no": no, "test_date": tested, "witness": "강태민", **kw}, session=s)
        att.attach_put(r.attach_group_seq, [(f"{no}.pdf", pdf())], "대외비", "자사", "04", "wd_pqr", r.pqr_seq, session=s)
    freeze_at(f"{tested:%Y-%m-%d} 14:00")
    ws.pqr_certify(r.pqr_seq, principal(s, "090014"), session=s)
    return r


def _wps(s, no, title, rev_no, written, approved, effective, head, combos, layers, *, wps=None, changes=None):
    freeze_at(f"{written} 09:00")
    with _ctx(s, "130027"):
        if wps is None:
            w, rev = ws.wps_create({"wps_no": no, "title": title, "rev_no": rev_no, "effective_date": effective, **head}, session=s)
        else:
            w = wps
            rev = ws.rev_new(w.wps_seq, rev_no=rev_no, session=s)
            rev.effective_date = effective
        ws.rev_save_children(rev, combos=combos, layers=layers, changes=changes, session=s)
        att.attach_put(rev.attach_group_seq, [(f"{no}_Rev{rev_no}.pdf", pdf())], "사내", "자사", "04", "wd_wps_rev", rev.wps_rev_seq, session=s)
        ws.rev_submit(rev.wps_rev_seq, session=s)
    freeze_at(f"{approved} 15:00")
    ws.rev_approve(rev.wps_rev_seq, principal(s, "090014"), today=date.fromisoformat(approved), session=s)
    if rev.effective_date > date.fromisoformat(approved):
        freeze_at(f"{effective:%Y-%m-%d} 05:00")
        ws.wps_effective_due(effective, session=s)
    return w, rev


def _add_months(d: date, n: int) -> date:
    return qs.add_months(d, n)


def _chain(s, welder_seq, process, start: date, last: date, *, src="용접기록"):
    """시험일(start) 뒤 6개월 안에 끊기지 않는 사용일 사슬. 마지막 줄 = last."""
    sysu = system_user("SYSTEM", session=s)
    pc = qs.process_cd(process, s)
    days, d = [], start
    while True:
        d = _add_months(d, 5)
        if d >= last:
            break
        days.append(d)
    days.append(last)
    for d in days:
        s.add(WdWelderLog(welder_seq=welder_seq, process=pc, used_date=d, src_kind=code("4506", "수동기록" if src == "수동기록" and d == last else "용접기록", session=s),
                          pass_count=0 if src == "수동기록" and d == last else 6, approval=code("4507", "승인", session=s),
                          entered_by=sysu, entered_at=clock.now(), is_corrected=False,
                          approved_by=sysu if src == "수동기록" and d == last else None,
                          approved_at=clock.now() if src == "수동기록" and d == last else None,
                          place_text="3공장 보일러 튜브 교체 수리(작업 번호 seed)" if src == "수동기록" and d == last else None,
                          supervisor="3공장 정비반장(seed)" if src == "수동기록" and d == last else None))
    s.flush()


# (사번, 스탬프) 와 WPQ: (프로세스, 번호, 시험일, 시험편 두께, 외경, 자세 범위, 두께 상한, 외경 하한, F, 마지막 사용, 마지막 출처)
WELDERS = [("190027", "W-07"), ("X250031", "W-19"), ("160022", "W-03"), ("180041", "W-11")]
ALL_POS = "1G,2G,3G,4G,5G,6G"
WPQS = {
    "190027": [("GTAW", "WQ-W07-GT-01", date(2020, 5, 12), "4.0", "38.1", "8.0", "25", "6", date(2026, 10, 31), "용접기록"),
               ("SMAW", "WQ-W07-SM-01", date(2021, 3, 8), "12", "114.3", "24", "73", "4", date(2026, 10, 20), "용접기록")],
    "X250031": [("GTAW", "WQ-W19-GT-01", date(2025, 2, 10), "4.0", "38.1", "8.0", "25", "6", date(2026, 6, 8), "용접기록"),
                ("SMAW", "WQ-W19-SM-01", date(2025, 2, 11), "12", "114.3", "24", "73", "4", date(2026, 11, 22), "용접기록")],
    "160022": [("GTAW", "WQ-W03-GT-02", date(2023, 6, 14), "8.6", "114.3", "17.2", "73", "6", date(2026, 12, 13), "용접기록"),
               ("SMAW", "WQ-W03-SM-01", date(2023, 6, 14), "18", "114.3", None, "73", "4", date(2026, 12, 13), "용접기록")],
    "180041": [("GTAW", "WQ-W11-GT-01", date(2022, 9, 20), "8.6", "114.3", "17.2", "73", "6", date(2026, 12, 9), "수동기록"),
               ("SMAW", "WQ-W11-SM-01", date(2022, 9, 20), "18", "114.3", None, "73", "4", date(2026, 12, 14), "용접기록")],
}


def _consumables(s):
    """용접재료 기준(7.18절 표)과 E7018 품목."""
    with as_erp(s):
        if s.scalar(select(MdItem.item_seq).where(MdItem.item_no == "CM-E7018-32")) is None:
            s.add(MdItem(**received(item_no="CM-E7018-32", item_name="용접봉 E7018", spec="E7018 Ø3.2×350", asset_name="부자재",
                                    item_class_name="구매품(공용)", base_unit_cd="KG", base_unit_name="KG", proc_type=code("1107", "구매", session=s),
                                    is_lot=True, material="E7018", item_status=code("1105", "사용", session=s),
                                    sec_grade=code("1511", "사내", session=s), data_origin=code("1512", "자사", session=s), item_abbr="7018")))
        s.flush()
    rows = [("CM-ER70S2-24", "SFA-5.18", "ER70S-2", "6", "1", "솔리드와이어", "2.4", "GTAW", False, None, None, None, None, None),
            ("CM-ER90SB3-24", "SFA-5.28", "ER90S-B3", "6", "4", "솔리드와이어", "2.4", "GTAW", False, None, None, None, None, None),
            ("CM-E7018-32", "SFA-5.1", "E7018", "4", "1", "피복봉", "3.2", "SMAW", True, 350, "1", 120, 65, "4")]
    for no, sfa, cls, f, a, form, dia, proc, dry, dt, dh, oven, quiver, expo in rows:
        item = s.scalar(select(MdItem.item_seq).where(MdItem.item_no == no))
        s.add(WdConsumable(item_seq=item, sfa_spec=sfa, aws_class=cls, f_no=f, a_no=a, form=code("4511", form, session=s), dia_mm=Decimal(dia),
                           processes=code("4501", proc, session=s) if False else proc, brand="시연 견본", dry_required=dry, dry_temp_c=dt,
                           dry_hours=Decimal(dh) if dh else None, hold_oven_temp_c=oven, quiver_temp_c=quiver,
                           exposure_hours=Decimal(expo) if expo else None, redry_max=1 if dry else None, use_yn=True))
    s.flush()


def run(s):
    # ---- PQR (7.18절 표)
    q_a = _pqr(s, "PQR-GT-012A", date(2024, 4, 15), processes="GTAW", base_spec_a="SA-210 Gr.A1", base_spec_b="SA-210 Gr.A1", p_no_a="1",
               p_no_b="1", thk_mm=Decimal("4.0"), od_mm=Decimal("38.1"), filler_class="ER70S-2", f_no="6", a_no="1", position="6G",
               test_summary="인장·굽힘 합격")
    q_b = _pqr(s, "PQR-GT-012B", date(2024, 5, 20), processes="GTAW", base_spec_a="SA-213 T22", base_spec_b="SA-213 T22", p_no_a="5A",
               p_no_b="5A", thk_mm=Decimal("4.0"), od_mm=Decimal("38.1"), filler_class="ER90S-B3", f_no="6", a_no="4", position="6G",
               test_summary="인장·굽힘 합격")
    q_g = _pqr(s, "PQR-GS-021", date(2025, 10, 10), processes="GTAW+SMAW", base_spec_a="SA-106 Gr.C", base_spec_b="SA-516 Gr.70", p_no_a="1",
               p_no_b="1", thk_mm=Decimal("16"), filler_class="ER70S-2 / E7018", f_no="6", position="6G", test_summary="인장·굽힘 합격")
    gt_layers = [{"_state": "A", "layer_kind": k, "process": "GTAW", "filler_form": "솔리드와이어", "filler_dia_text": "2.4",
                  "current_range": "80~130A", "voltage_range": "10~14V", "polarity": "DCEN"} for k in ("가용접", "루트", "필러", "캡")]
    gt_head = {"joint_design": "V형 개선 37.5°, 루트 간격 2~3mm", "positions": "1G,2G,5G,6G", "purge_required": True,
               "gas_text": "내부 아르곤 퍼지", "sec_grade": "사내"}

    def gt_combos(a):
        return [{"_state": "A", "p_no_a": "1", "p_no_b": "1", "thk_min_mm": "1.5", "thk_max_mm": "8.0", "od_min_mm": "25",
                 "filler_spec": "SFA-5.18", "filler_class": "ER70S-2", "f_no": "6", "a_no": "1", "preheat_min_c": 10, "interpass_max_c": 250,
                 "pwht_req": False, "pqr_seq": q_a.pqr_seq},
                {"_state": "A", "p_no_a": "5A", "p_no_b": "5A", "thk_min_mm": "1.5", "thk_max_mm": "8.0", "od_min_mm": "25",
                 "filler_spec": "SFA-5.28", "filler_class": "ER90S-B3", "f_no": "6", "a_no": "4", "preheat_min_c": 150, "interpass_max_c": 300,
                 "pwht_req": False, "pwht_note": "WPS 본문 4.2항의 면제 조건 — 작성자 확인", "pqr_seq": q_b.pqr_seq}]

    # WPS-GT-012: Rev.1(2025-05-01 시행) -> Rev.2(2025-08-01 시행, Rev.1 폐지)
    w, _r1 = _wps(s, "WPS-GT-012", "튜브 원주 맞대기 GTAW", "1", "2025-04-20", "2025-04-25", date(2025, 5, 1), gt_head, gt_combos(0), gt_layers)
    _wps(s, "WPS-GT-012", "", "2", "2025-07-20", "2025-07-25", date(2025, 8, 1), gt_head, None, None, wps=w,
         changes=[{"_state": "A", "item": "층 표 전류 범위", "before_text": "80~120A", "after_text": "80~130A(설명 보완)", "var_kind": "비필수"}])
    # WPS-GS-021 Rev.1 (2025-11-15 시행)
    gs_layers = [{"_state": "A", "layer_kind": "루트", "process": "GTAW", "filler_form": "솔리드와이어", "filler_class": "ER70S-2", "f_no": "6",
                  "filler_dia_text": "2.4", "current_range": "80~130A", "polarity": "DCEN"},
                 {"_state": "A", "layer_kind": "필러", "process": "SMAW", "filler_form": "피복봉", "filler_class": "E7018", "f_no": "4",
                  "filler_dia_text": "3.2", "current_range": "100~140A", "polarity": "DCEP"},
                 {"_state": "A", "layer_kind": "캡", "process": "SMAW", "filler_form": "피복봉", "filler_class": "E7018", "f_no": "4",
                  "filler_dia_text": "3.2", "current_range": "100~140A", "polarity": "DCEP"}]
    gs_combo = [{"_state": "A", "p_no_a": "1", "p_no_b": "1", "thk_min_mm": "5", "thk_max_mm": "32", "od_min_mm": "73",
                 "filler_spec": "SFA-5.18 / SFA-5.1", "filler_class": "ER70S-2 / E7018", "f_no": "6", "preheat_min_c": 80, "interpass_max_c": 300,
                 "pwht_req": False, "pwht_note": "두께 기준 면제 — WPS 본문 5항", "pqr_seq": q_g.pqr_seq}]
    _wps(s, "WPS-GS-021", "헤더 맞대기·노즐 GTAW 루트 + SMAW 필러", "1", "2025-11-05", "2025-11-10", date(2025, 11, 15),
         {"joint_design": "V형 개선 60°, 루트 간격 2mm", "positions": "1G,2G,3G,4G,5G,6G", "purge_required": False, "sec_grade": "사내"},
         gs_combo, gs_layers)

    # ---- 용접재료 기준, 용접사, 자격
    freeze_at("2026-11-01 09:00")
    _consumables(s)
    for emp, stamp in WELDERS:
        freeze_at("2025-12-05 09:00")
        w_ = qs.welder_register({"worker_seq": worker_seq(s, emp), "stamp_no": stamp}, principal(s, "130027"), session=s)
        for proc, no, tested, thk, od, rthk, rod, f, last, last_src in WPQS[emp]:
            freeze_at(f"{max(tested, date(2025, 12, 5)):%Y-%m-%d} 09:00") if False else freeze_at("2025-12-05 09:30")
            grp = att.attach_put(None, [(f"{no}.pdf", pdf())], "사내", "자사", "04", None, None, session=s)[0]
            qs.wpq_create(w_.welder_seq, {
                "wpq_no": no, "process": proc, "test_kind": "최초", "test_date": tested, "cp_p_no": "1" if proc == "GTAW" else "1",
                "cp_thk_mm": Decimal(thk), "cp_od_mm": Decimal(od), "cp_position": "6G", "cp_f_no": f, "cp_backing": "없음",
                "test_method": "굽힘", "result": "합격", "witness": "강태민", "rng_thk_max_mm": Decimal(rthk) if rthk else None,
                "rng_od_min_mm": Decimal(rod), "rng_positions": ALL_POS, "rng_f_nos": f}, principal(s, "130027"), attach_group_seq=grp, session=s)
            _chain(s, w_.welder_seq, proc, tested, last, src=last_src)
    unfreeze()
