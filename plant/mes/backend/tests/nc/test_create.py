"""05 7.11절 부적합 발행(`ncr_create`)·초안·수정·지우기와 7.15절 IF-MES-07(발행). 검사 불합격 확정(진짜 묶음 확정)이 자동 초안을 만든다."""

from __future__ import annotations

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name

from mes.modules.nc import ncr_services as ns
from mes.modules.nc import services as nc
from mes.modules.nc.models import NcNcr, NcNcrHist, NcNcrTarget
from mes.modules.qi.common import Actor
from mes.modules.wd.models import WdJoint

from ..conftest import _add_worker
from ..qi.helpers import nt_count, outbox_rows
from .helpers import ERP_KEYS, SYS, issued, ncr, scene, step


def test_auto_draft_from_rt_reject(db, d0118):  # 7.11 순서 4·5·6, 7.5: 불합격 확정 → 자동 초안(번호 없음, ERP로 안 감), qi_insp.ncr_seq
    with db() as s:
        x = scene(s, "A1")
        assert len(x.drafts) == 1
        n = ncr(s, x.drafts[0])
        assert n.ncr_no is None and n.status is None and step(s, n) == (None, "초안")
        assert n.wo_seq == x.sc.wos["P50"].wo_seq  # 결함을 만든 작업지시 = 이음의 용접 작업지시(C5)
        assert n.found_wo_seq == x.sc.wos["P70"].wo_seq and n.found_insp_seq == x.insp
        assert code_name(n.found_via) == "검사" and n.target_text.endswith(x.fails[0].joint_no)
        assert not n.target_text.startswith("이음 ")  # 이음유형 이름 + 이음번호(개요 C5)
        t = s.scalars(select(NcNcrTarget).where(NcNcrTarget.ncr_seq == n.ncr_seq)).one()
        assert t.joint_seq == x.fails[0].joint_seq and t.defect_rev == 0
        from mes.modules.qi.models import QiInsp

        assert s.get(QiInsp, x.insp).ncr_seq == n.ncr_seq
        assert outbox_rows(s, if_no="IF-MES-07") and all(r["path"].endswith("inspections") for r in outbox_rows(s))  # 초안은 보내지 않음
        h = s.scalars(select(NcNcrHist).where(NcNcrHist.ncr_seq == n.ncr_seq)).one()
        assert code_name(h.event) == "초안" and h.src == "관리화면"


def test_issue_numbers_and_if_body(db, d0118):  # 7.11 순서 7, 7.15, 9.2(ERP 키): 번호·발행·IF-MES-07 순번 1, 처리유형확정 0
    with db() as s:
        x = scene(s, "A2")
        n = ncr(s, x.drafts[0])
        ns.ncr_update(n.ncr_seq, {"proposed_disp": "보수"}, SYS, session=s)
        n = issued(s, x)
        assert n.ncr_no.startswith("NCR-2027-") and len(n.ncr_no) == len("NCR-2027-0031") and step(s, n) == ("발행", "결정대기")
        assert str(n.issue_date) == "2027-01-18" and n.last_seq_no == 1
        ob = outbox_rows(s, n.ncr_no)
        assert len(ob) == 1 and ob[0]["path"].endswith("/ncrs") and ob[0]["seq_no"] == 1
        b = ob[0]["body"]
        assert set(b) == ERP_KEYS  # ERP qc/interfaces/mes_quality.py의 키 그대로
        assert b["status"] == "발행" and b["disp_kind"] == "보수" and b["disp_confirmed"] == 0 and b["repair_rev"] is None
        assert b["wo_no"] == x.sc.wos["P50"].erp_wo_no and b["proc_cd"] == "P50" and b["found_insp_no"] == x.confirm["insp_no"]
        assert b["defect_type_cd"] == "DT03" and b["qty"] == "1" and isinstance(b["sec_grade"], int) and b["data_origin"] == 1
        assert code_name(s.scalars(select(NcNcrHist).where(NcNcrHist.ncr_seq == n.ncr_seq).order_by(NcNcrHist.hist_seq.desc())).first().event) == "발행"
        with pytest.raises(nc.NcReject) as e:  # 7.11: 초안만 발행
            ns.ncr_issue(n.ncr_seq, SYS, session=s)
        assert e.value.code == "bad_state"


def test_issue_permission(db, d0118):  # 7.11 순서 1, 8.4: 작업자·반장은 초안만(NC.ISSUE 없음), 검사원은 발행
    with db() as s:
        x = scene(s, "A3")
        wk = _add_worker(s, "TNCWK1", plant="TP1", ext=False, groups=("WORKER",), pop=True, work_status="재직", employ_type=None, job=None,
                         contract_from=None, contract_to=None, name="작업시험", email=None)
        worker = Actor(who=wk, worker_seq=wk, channel="POP")
        with pytest.raises(nc.NcReject) as e:
            ns.ncr_issue(x.drafts[0], worker, session=s)
        assert e.value.code == "no_permission" and e.value.status == 403
        ctx = {"channel": "POP", "wo_seq": x.sc.wos["P50"].wo_seq, "worker_seq": wk, "targets": [{"target_kind": "이음", "joint_seq": x.joints[0].joint_seq}],
               "src": "MANUAL"}
        data = {"defect_type_cd": "DT01", "content": "공정 중 기공 발견", "found_via": "공정중"}
        with pytest.raises(nc.NcReject) as e:
            nc.ncr_create(ctx, data, "발행", session=s)
        assert e.value.code == "no_permission"
        r = nc.ncr_create(ctx, data, "초안", session=s)
        assert r["ncr_no"] is None and r["detail_step_name"] == "초안" and ncr(s, r["ncr_seq"]).drafted_by == wk
        insp = Actor(who=x.reader, worker_seq=x.reader, channel="POP")
        out = ns.ncr_issue(r["ncr_seq"], insp, session=s)
        assert out["ncr_no"] and ncr(s, r["ncr_seq"]).issued_by == x.reader
        assert nt_count(s, "NC-DRAFT") >= 0


def test_create_rejections(db, d0118):  # 7.11 순서 2·3·5: 대상 없음, 무효 이음, 작업지시가 다른 대상, 필수 항목
    with db() as s:
        x = scene(s, "A4", fail=())
        base = {"channel": "관리화면", "wo_seq": x.sc.wos["P70"].wo_seq, "src": "MANUAL"}
        data = {"defect_type_cd": "DT03", "content": "내용", "found_via": "공정중"}
        with pytest.raises(nc.NcReject) as e:
            nc.ncr_create({**base, "targets": []}, data, "초안", session=s)
        assert e.value.code == "no_target" and e.value.status == 422
        s.get(WdJoint, x.joints[0].joint_seq).is_void = True
        s.flush()
        with pytest.raises(nc.NcReject) as e:
            nc.ncr_create({**base, "targets": [{"target_kind": "이음", "joint_seq": x.joints[0].joint_seq}]}, data, "초안", session=s)
        assert e.value.code == "bad_target"
        from ..qi.helpers import rec_scene

        other = rec_scene(s, "A4B", n_joints=1, itp=False)
        with pytest.raises(nc.NcReject) as e:  # 대상의 결함 작업지시가 둘 → 나눠 발행
            nc.ncr_create({**base, "targets": [{"target_kind": "이음", "joint_seq": x.joints[1].joint_seq},
                                               {"target_kind": "이음", "joint_seq": other.joints[0].joint_seq}]}, data, "초안", session=s)
        assert e.value.code == "split_by_wo"
        with pytest.raises(nc.NcReject) as e:
            nc.ncr_create({**base, "targets": [{"target_kind": "이음", "joint_seq": x.joints[1].joint_seq}]}, {"found_via": "공정중"}, "초안", session=s)
        assert e.value.code == "missing_field" and set(e.value.detail["fields"]) == {"defect_type_seq", "content"}
        with pytest.raises(nc.NcReject) as e:
            nc.ncr_create({**base, "targets": [{"target_kind": "우주선", "target_no": "X"}]}, data, "초안", session=s)
        assert e.value.code == "bad_target"


def test_target_text_and_item_target(db, d0118):  # 7.11 순서 3·5: 여러 이음 "외 n", 품목 대상은 발견한 작업지시
    with db() as s:
        x = scene(s, "A5", fail=())
        base = {"channel": "관리화면", "wo_seq": x.sc.wos["P70"].wo_seq, "src": "MANUAL"}
        data = {"defect_type_cd": "DT03", "content": "내용", "found_via": "공정중"}
        r = nc.ncr_create({**base, "targets": [{"target_kind": "이음", "joint_seq": j.joint_seq} for j in x.joints]}, data, "초안", session=s)
        n = ncr(s, r["ncr_seq"])
        assert n.target_text.endswith(" 외 2") and n.qty == 3
        r2 = nc.ncr_create({**base, "targets": [{"target_kind": "품목", "item_seq": x.sc.wos["P70"].item_seq}]}, data, "초안", session=s)
        n2 = ncr(s, r2["ncr_seq"])
        assert n2.wo_seq == x.sc.wos["P70"].wo_seq and n2.target_text.startswith("품목 ")


def test_dedup_auto_draft_then_pop_issue(db, d0118):  # 정함: 같은 발견 검사·대상의 초안이 있으면 [발행]이 그 초안을 발행
    with db() as s:
        x = scene(s, "A6")
        ctx = {"channel": "POP", "wo_seq": x.sc.wos["P70"].wo_seq, "found_insp_seq": x.insp, "src": "QI", "worker_seq": x.reader, "who": x.reader,
               "targets": [{"target_kind": "이음", "joint_seq": x.fails[0].joint_seq, "defect_rev": 0, "qty": 1, "stamps": ["W-1"]}]}
        r = nc.ncr_create(ctx, {"defect_type_cd": "DT03", "content": "RT 융합불량 6mm"}, "발행", session=s)
        assert r["existing"] is True and r["ncr_seq"] == x.drafts[0] and r["ncr_no"]
        assert ncr(s, x.drafts[0]).content == "RT 융합불량 6mm"
        assert len(list(s.scalars(select(NcNcr)))) == 1
        r2 = nc.ncr_create(ctx, {"defect_type_cd": "DT03", "content": "또"}, "초안", session=s)
        assert r2["existing"] and r2["ncr_seq"] == x.drafts[0]


def test_update_and_delete_rules(db, d0118):  # 8.2 NC.ISSUE "내용 수정(결정 전)", 7.14 "지우지 않음", 7.15 내용이 바뀌면 IF-MES-07
    with db() as s:
        x = scene(s, "A7")
        with pytest.raises(nc.NcReject) as e:  # 검사 기록이 가리키는 초안은 지우지 않는다(정함)
            ns.ncr_delete_draft(x.drafts[0], SYS, session=s)
        assert e.value.code == "bad_state"
        n = issued(s, x)
        r = ns.ncr_update(n.ncr_seq, {"content": "고친 내용", "defect_cause_cd": "DC01"}, SYS, session=s)
        assert {c["field"] for c in r["changes"]} == {"content", "defect_cause_seq"}
        assert [o["seq_no"] for o in outbox_rows(s, n.ncr_no)] == [1, 2] and outbox_rows(s, n.ncr_no)[-1]["body"]["content"] == "고친 내용"
        ns.ncr_decide(n.ncr_seq, {"disp_kind": "보수"}, SYS, session=s)
        with pytest.raises(nc.NcReject) as e:
            ns.ncr_update(n.ncr_seq, {"content": "또"}, SYS, session=s)
        assert e.value.code == "bad_state"
        with pytest.raises(nc.NcReject) as e:
            ns.ncr_delete_draft(n.ncr_seq, SYS, session=s)
        assert e.value.code == "bad_state"
        # 손으로 만든 초안(검사 기록이 가리키지 않음)은 지운다
        d = nc.ncr_create({"channel": "관리화면", "wo_seq": x.sc.wos["P50"].wo_seq, "src": "MANUAL",
                           "targets": [{"target_kind": "이음", "joint_seq": x.joints[0].joint_seq}]},
                          {"defect_type_cd": "DT01", "content": "x", "found_via": "공정중"}, "초안", session=s)
        assert ns.ncr_delete_draft(d["ncr_seq"], SYS, session=s)["deleted"] and s.get(NcNcr, d["ncr_seq"]) is None
