"""06 7.11절 데이터북 점검 `book_check(book, kind)`: 점검항목 18개(6514)마다 통과·막음·경고·해당없음, 기록·반환, 확인할 수 없는 항목은 통과가 아니라 막음."""

from __future__ import annotations

from datetime import date, datetime

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name

from mes.modules.book import book_services as bs
from mes.modules.book import check_services as cks
from mes.modules.book.check_services import CHECK_ORDER, block_summary, run_check
from mes.modules.book.models import DbBookHist, DbBookItem, DbCheckItem, DbCheckRun
from mes.modules.book.scope import Scope
from mes.modules.book.services import BookReject, book_check
from mes.modules.nc import services as nc
from mes.modules.sy.models import SyUser
from mes.modules.tr.models import TrDiff

from ..cl.helpers import make_calib, make_gauge
from ..qi.helpers import make_insp
from ..wd.helpers import _add_nde, make_joint, make_wps
from .book_helpers import check_result, fake_origin, fill_required, make_book, make_unit, results, upload


def test_structure_order_and_persistence(db, d0118):  # 7.11 출력 {check_seq, result, block_cnt, warn_cnt, items}, db_check_run·db_check_item, 마지막 점검 칸
    with db() as s:
        u, b = make_book(s, "K1")
        c = book_check(b.book_no, "수동", session=s)  # 9.3절 서명: book_no(str)도 받는다
        assert set(c) >= {"check_seq", "result", "block_cnt", "warn_cnt", "items"} and [i["check_name"] for i in c["items"]] == list(CHECK_ORDER)
        assert len(c["items"]) == 18 and all(set(i) >= {"check_cd", "result", "target_text", "target_cnt", "detail", "src_call", "link_program"} for i in c["items"])
        assert c["block_cnt"] + c["warn_cnt"] + c["pass_cnt"] <= 18 and c["result"] == code("6515", "막음", session=s)  # 7자리 코드값
        run = s.get(DbCheckRun, c["check_seq"])
        assert run.book_seq == b.book_seq and code_name(run.run_kind, session=s) == "수동" and run.run_at == datetime(2027, 1, 18, 9, 0)
        assert (run.block_cnt, run.warn_cnt, run.pass_cnt) == (c["block_cnt"], c["warn_cnt"], c["pass_cnt"])
        rows = list(s.scalars(select(DbCheckItem).where(DbCheckItem.check_seq == run.check_seq).order_by(DbCheckItem.line_no)))
        assert [code_name(r.check_cd, session=s) for r in rows] == list(CHECK_ORDER) and code_name(rows[0].result, session=s) in ("통과", "막음")
        assert (b.last_check_seq, b.block_cnt, b.warn_cnt) == (run.check_seq, c["block_cnt"], c["warn_cnt"])
        assert "점검" in [code_name(h.event, session=s) for h in s.scalars(select(DbBookHist).where(DbBookHist.book_seq == b.book_seq))]
        assert all(code_name(i["check_cd"], session=s) == i["check_name"] for i in c["items"])


def test_kinds_and_rejections(db, d0118):  # 9.3 오류: not_found·bad_kind·void_book, 자동 점검의 실행자는 SYSTEM, 발행전은 대상 Rev를 남긴다
    with db() as s:
        u, b = make_book(s, "K2")
        with pytest.raises(BookReject) as e:
            book_check(b.book_seq, "아무때나", session=s)
        assert e.value.code == "bad_kind"
        with pytest.raises(BookReject) as e:
            book_check("DB-없는번호", "수동", session=s)
        assert e.value.code == "not_found"
        a = book_check(b.book_seq, "자동", session=s)
        assert s.get(DbCheckRun, a["check_seq"]).run_by == s.scalars(select(SyUser.user_seq).where(SyUser.user_id == "SYSTEM")).one()
        r = run_check(b, "발행전", target_rev=0, session=s)
        assert s.get(DbCheckRun, r["check_seq"]).target_rev == 0 and code_name(s.get(DbCheckRun, r["check_seq"]).run_kind, session=s) == "발행전"
        bs.book_void(b, "무효", session=s)
        with pytest.raises(BookReject) as e:
            book_check(b.book_seq, "수동", session=s)
        assert e.value.code == "void_book"


def test_open_ncr(db, monkeypatch):  # 7.11 미결부적합: 0건 통과, 있으면 막음(대상 = 부적합번호들), **05가 구현 전이면 확인 불가 = 막음(통과시키지 않는다)**
    with db() as s:
        u, b = make_book(s, "K3")

        def unavailable(scope, *, session=None):
            raise NotImplementedError("05 open_ncr: 아직 구현 전")

        monkeypatch.setattr(nc, "open_ncr", unavailable)
        r = check_result(run_check(b, "수동", session=s), "미결부적합")
        assert r["result_name"] == "막음" and r["detail"].startswith("확인 불가") and r["target_cnt"] == 0 and r["link_program"] == "05-10"
        monkeypatch.setattr(nc, "open_ncr", lambda scope, *, session=None: [{"ncr_no": "NCR-T-1"}, {"ncr_no": "NCR-T-2"}])
        r = check_result(run_check(b, "수동", session=s), "미결부적합")
        assert r["result_name"] == "막음" and r["target_text"] == "NCR-T-1, NCR-T-2" and r["target_cnt"] == 2 and "open_ncr" in r["src_call"]
        monkeypatch.setattr(nc, "open_ncr", lambda scope, *, session=None: [])
        assert check_result(run_check(b, "수동", session=s), "미결부적합")["result_name"] == "통과"


def test_trv_and_wo_done(db, monkeypatch):  # 7.11 이동표확인(ITP 없는 계획도 막음)·작업지시완료(재작업지시 포함, 완료·취소만 통과)
    with db() as s:
        u, b = make_book(s, "K4", n_plans=2, wo_status="진행")
        r = check_result(run_check(b, "수동", session=s), "이동표확인")
        assert r["result_name"] == "막음" and r["target_cnt"] == 2 and "ITP 없음" in r["target_text"]
        monkeypatch.setattr(Scope, "trv", lambda self, plan_seq: {"trv_status": "진행", "missing": [{"x": 1}]})
        assert "진행, 미완료 칸 1" in check_result(run_check(b, "수동", session=s), "이동표확인")["target_text"]
        monkeypatch.setattr(Scope, "trv", lambda self, plan_seq: {"trv_status": "확인완료", "missing": []})
        assert check_result(run_check(b, "수동", session=s), "이동표확인")["result_name"] == "통과"
        w = check_result(run_check(b, "수동", session=s), "작업지시완료")
        assert w["result_name"] == "막음" and w["target_cnt"] == 2 and "(진행)" in w["target_text"]
        u.wos[0].status = code("2501", "완료", session=s)
        u.wos[1].status = code("2501", "취소", session=s)
        s.flush()
        assert check_result(run_check(b, "수동", session=s), "작업지시완료")["result_name"] == "통과"
        u.wos[1].status = code("2501", "공정완료", session=s)  # 공정완료는 완료가 아니다
        s.flush()
        assert check_result(run_check(b, "수동", session=s), "작업지시완료")["result_name"] == "막음"


def test_joint_judgement(db):  # 7.11 이음판정: 합격 또는 (용접이고 검사 요구 없음)만 통과, 해당 이음이 없으면 해당없음
    with db() as s:
        u, b = make_book(s, "K5", wo_status="완료", procs=(("P50", 10),))
        r0 = check_result(run_check(b, "수동", session=s), "이음판정")  # 중-9: 용접 작업지시(P50)가 있는데 이음이 없다 = 대상 없음이 아니라 아직 기록되지 않음
        assert r0["result_name"] == "막음" and u.wos[0].erp_wo_no in r0["target_text"]
        assert results(run_check(b, "수동", session=s))["필수목차"] in ("통과", "막음")
        u0, b0 = make_book(s, "K5N", wo_status="완료")  # 용접 공정이 없는 호기만 해당없음
        assert check_result(run_check(b0, "수동", session=s), "이음판정")["result_name"] == "해당없음"
        w = make_wps(s, "WPS-TBK5")
        wo = u.wos[0]
        make_joint(s, w.rev, w.combos[0], "TBK5-CW-001", wo=wo, status="합격")
        j2 = make_joint(s, w.rev, w.combos[0], "TBK5-CW-002", wo=wo, status="용접")  # 검사 요구 없음
        assert check_result(run_check(b, "수동", session=s), "이음판정")["result_name"] == "통과"
        _add_nde(s, j2)  # 검사 요구가 생기면 합격해야 한다
        r = check_result(run_check(b, "수동", session=s), "이음판정")
        assert r["result_name"] == "막음" and r["target_text"] == "TBK5-CW-002(용접)"
        j3 = make_joint(s, w.rev, w.combos[0], "TBK5-CW-003", wo=wo, status="불합격")
        assert check_result(run_check(b, "수동", session=s), "이음판정")["target_cnt"] == 2 and j3.joint_no in check_result(run_check(b, "수동", session=s), "이음판정")["target_text"]


_OUT = iter(range(1, 1000))


def _iss(group):
    """`mt_tag_get`의 출고 통지 값(출고 행 하나)."""
    n = next(_OUT)
    return {"issue_seq": n, "erp_out_no": f"TO{n:03d}", "erp_out_serl": 1, "attach_group_seq": group, "mill_cert_no": f"MC{n}"}


def _inputs(monkeypatch, inputs, tags):
    monkeypatch.setattr(Scope, "material_inputs", property(lambda self: inputs))
    monkeypatch.setattr(Scope, "tag", lambda self, tag_no: tags.get(tag_no))


def test_heat_and_certs(db, monkeypatch):  # 7.11 용해번호대조(일치 또는 불일치+해제 기록)·자재성적서(묶음과 파일, ERP 사본 가져오기 완료)
    with db() as s:
        u, b = make_book(s, "K6")
        ok_group, no_group, pend = upload(s, owner="03", table="mt_issue"), None, upload(s, owner="03", table="mt_issue")
        from mes.modules.sy.models import SyAttachFile

        s.get(SyAttachFile, (pend, 1)).fetch_status = "대기"
        s.flush()
        tags = {
            "T-OK": {"tag_no": "T-OK", "verify": {"result_name": "일치"}, "issue": _iss(ok_group)},
            "T-REL": {"tag_no": "T-REL", "verify": {"result_name": "불일치"}, "released_at": datetime(2027, 1, 2), "issue": _iss(ok_group)},
            "T-BAD": {"tag_no": "T-BAD", "verify": {"result_name": "불일치"}, "released_at": None, "issue": _iss(no_group)},
            "T-NEW": {"tag_no": "T-NEW", "verify": {"result_name": None}, "issue": _iss(pend)},
        }
        _inputs(monkeypatch, [{"tag_no_resolved": n, "piece_no": None, "tag_no": n, "wo_seq": 0} for n in tags], tags)
        c = run_check(b, "수동", session=s)
        h = check_result(c, "용해번호대조")
        assert h["result_name"] == "막음" and "T-BAD(불일치)" in h["target_text"] and "T-NEW(대조 전)" in h["target_text"] and "T-OK" not in h["target_text"] and "T-REL" not in h["target_text"]
        m = check_result(c, "자재성적서")
        assert m["result_name"] == "막음" and "T-BAD(묶음 없음)" in m["target_text"] and "ERP 사본 가져오기 미완료" in m["target_text"] and "T-OK" not in m["target_text"]
        _inputs(monkeypatch, [{"tag_no_resolved": n, "piece_no": None, "tag_no": n, "wo_seq": 0} for n in ("T-OK", "T-REL")], tags)
        c = run_check(b, "수동", session=s)
        assert results(c)["용해번호대조"] == "통과" and results(c)["자재성적서"] == "통과"
        _inputs(monkeypatch, [{"tag_no_resolved": None, "piece_no": "MI-X-01", "tag_no": None, "wo_seq": 0}], tags)  # 식별표를 못 찾은 투입은 통과시키지 않는다
        assert check_result(run_check(b, "수동", session=s), "용해번호대조")["result_name"] == "막음"
        _inputs(monkeypatch, [], tags)
        assert results(run_check(b, "수동", session=s))["용해번호대조"] == "해당없음"
        monkeypatch.setattr(Scope, "pass_tag_nos", property(lambda self: ["T-BAD"]))
        assert check_result(run_check(b, "수동", session=s), "용접재료성적서")["result_name"] == "막음"
        monkeypatch.setattr(Scope, "pass_tag_nos", property(lambda self: ["T-OK"]))
        assert check_result(run_check(b, "수동", session=s), "용접재료성적서")["result_name"] == "통과"


def test_hold_and_witness(db, monkeypatch):  # 7.11 H포인트·입회서명본: missing에 H 칸이 없고, 수압시험마다 입회확인 번호와 서명본 파일이 있어야
    with db() as s:
        u, b = make_book(s, "K7")
        monkeypatch.setattr(Scope, "trv", lambda self, plan_seq: {"trv_status": "진행", "missing": [{"act_no": 60, "act_name": "RT", "point_kind_name": "H"},
                                                                                                     {"act_no": 70, "act_name": "R", "point_kind_name": "R"}]})
        r = check_result(run_check(b, "수동", session=s), "H포인트·입회서명본")
        assert r["result_name"] == "막음" and "H 미완료" in r["target_text"] and "수압시험 기록 없음" in r["target_text"]
        assert "R 60" not in r["target_text"] and r["target_cnt"] == 2  # R 포인트는 막지 않는다
        from .book_helpers import make_witness_insp

        monkeypatch.setattr(Scope, "trv", lambda self, plan_seq: {"trv_status": "확인완료", "missing": []})
        base = Scope.insp_items.fget
        monkeypatch.setattr(Scope, "insp_items", property(lambda self: {**base(self), "hydro_reports": [{"insp_no": "QI-T-H9", "witness_insp_nos": []}]}))
        assert "입회확인 서명본 없음" in check_result(run_check(b, "수동", session=s), "H포인트·입회서명본")["target_text"]
        make_witness_insp(s, u.wos[0], upload(s, owner="05", table="qi_insp"))
        monkeypatch.setattr(Scope, "insp_items", property(lambda self: {**base(self), "hydro_reports": [{"insp_no": "QI-T-H9", "witness_insp_nos": ["QI-T-BKWIT"]}]}))
        assert check_result(run_check(b, "수동", session=s), "H포인트·입회서명본")["result_name"] == "통과"


def test_calibration(db, d0118):  # 7.11 교정유효: 쓴 계측기마다 그때 유효했던 교정과 성적서, 그 호기 기록이 걸린 영향 조사(cl_oot) 조사중이면 막음
    with db() as s:
        u, b = make_book(s, "K8")
        plant = u.plant_seq
        assert check_result(run_check(b, "수동", session=s), "교정유효")["result_name"] == "해당없음"
        make_gauge(s, plant, "TG-BK8")
        make_calib(s, "TG-BK8", date(2026, 7, 1), due=date(2027, 6, 30))
        i = make_insp(s, u.wos[0], no="QI-T-BK8", d=date(2027, 1, 17))
        from mes.modules.cl.models import ClGauge
        from mes.modules.qi.models import QiInspGauge

        gseq = s.scalars(select(ClGauge.gauge_seq).where(ClGauge.gauge_no == "TG-BK8")).one()
        s.add(QiInspGauge(insp_seq=i.insp_seq, gauge_seq=gseq, gauge_no="TG-BK8", valid_at_use=True, use_role="측정"))
        s.flush()
        assert check_result(run_check(b, "수동", session=s), "교정유효")["result_name"] == "통과"
        i.insp_date = date(2025, 1, 1)  # 그때 유효한 교정이 없었다
        s.flush()
        r = check_result(run_check(b, "수동", session=s), "교정유효")
        assert r["result_name"] == "막음" and "TG-BK8" in r["target_text"] and "QI-T-BK8" in r["target_text"]
        i.insp_date = date(2027, 1, 17)
        from mes.modules.cl.models import ClGauge, ClOot, ClOotItem

        g = s.scalars(select(ClGauge).where(ClGauge.gauge_no == "TG-BK8")).one()
        o = ClOot(gauge_seq=g.gauge_seq, trigger="이탈", period_from=date(2027, 1, 1), period_to=date(2027, 1, 10), status=code("5530", "조사중", session=s))
        s.add(o)
        s.flush()
        s.add(ClOotItem(oot_seq=o.oot_seq, serl=1, src_kind="검사", insp_seq=i.insp_seq, use_date=date(2027, 1, 5), unit_no=u.unit_no, action="영향없음"))
        s.flush()
        r = check_result(run_check(b, "수동", session=s), "교정유효")
        assert r["result_name"] == "막음" and "교정 이탈 영향 조사중" in r["target_text"]
        o.status = code("5530", "영향없음", session=s)
        s.flush()
        assert check_result(run_check(b, "수동", session=s), "교정유효")["result_name"] == "통과"


def test_pwht_and_wpq(db, monkeypatch):  # 7.11 PWHT기록(요구 없으면 해당없음, 요구 이음이 반영되고 차지 합격·차트 파일) · 용접사WPQ(WPQ 묶음에 파일)
    with db() as s:
        u, b = make_book(s, "K9", wo_status="완료")
        w = make_wps(s, "WPS-TBK9")
        j = make_joint(s, w.rev, w.combos[0], "TBK9-CW-001", wo=u.wos[0], status="합격", pwht_req=True)
        assert check_result(run_check(b, "수동", session=s), "PWHT기록")["result_name"] == "막음"  # 요구 이음이 반영되지 않음
        j.pwht_done_at = datetime(2027, 1, 10)
        s.flush()
        base = Scope.weld_items.fget
        chart = upload(s, owner="04", table="ht_charge")
        monkeypatch.setattr(Scope, "weld_items", property(lambda self: {**base(self), "pwht": [{"charge_no": "HT-T-1", "judge_name": "합격", "chart_bundle": chart}]}))
        assert check_result(run_check(b, "수동", session=s), "PWHT기록")["result_name"] == "통과"
        monkeypatch.setattr(Scope, "weld_items", property(lambda self: {**base(self), "pwht": [{"charge_no": "HT-T-1", "judge_name": "불합격", "chart_bundle": chart}]}))
        assert "판정 불합격" in check_result(run_check(b, "수동", session=s), "PWHT기록")["target_text"]
        monkeypatch.setattr(Scope, "weld_items", property(lambda self: {**base(self), "pwht": [{"charge_no": "HT-T-1", "judge_name": "합격", "chart_bundle": None}]}))
        assert "차트 파일 없음" in check_result(run_check(b, "수동", session=s), "PWHT기록")["target_text"]
        monkeypatch.setattr(Scope, "weld_items", property(lambda self: {**base(self), "pwht": [], "missing": [{"kind": "pwht", "ref": "x", "reason": "자료 오류"}]}))
        assert "PWHT 자료 못 만듦" in check_result(run_check(b, "수동", session=s), "PWHT기록")["target_text"]
        # 용접사 WPQ
        monkeypatch.setattr(Scope, "weld_items", property(lambda self: {**base(self), "wpq": []}))
        assert check_result(run_check(b, "수동", session=s), "용접사WPQ")["result_name"] == "막음"  # 용접한 이음이 있는데 WPQ 기록이 없다
        monkeypatch.setattr(Scope, "weld_items", property(lambda self: {**base(self), "wpq": [{"wpq_no": "WQ-T-1", "bundle": upload(s, owner="04", table="wd_wpq")}]}))
        assert check_result(run_check(b, "수동", session=s), "용접사WPQ")["result_name"] == "통과"
        monkeypatch.setattr(Scope, "weld_items", property(lambda self: {**base(self), "wpq": [{"wpq_no": "WQ-T-2", "bundle": None}]}))
        assert "WQ-T-2(묶음 없음)" in check_result(run_check(b, "수동", session=s), "용접사WPQ")["target_text"]


def test_attach_import_and_gaps(db, monkeypatch):  # 7.11 첨부가져오기: 사용 항목마다 파일 하나 이상·ERP 사본 완료, 원천이 못 만든 자료(04 missing)도 막음
    with db() as s:
        u, b = make_book(s, "KA")
        from mes.modules.sy.attach_services import attach_new_group

        empty = attach_new_group("06", "db_book_item", None, "사내", "자사", session=s)
        it = bs.item_add(b, "02", "파일 올림", attach_group_seq=upload(s, text="ok"), session=s)
        assert check_result(run_check(b, "수동", session=s), "첨부가져오기")["result_name"] == "통과"
        it.attach_group_seq = empty  # 파일이 없는 묶음
        s.flush()
        r = check_result(run_check(b, "수동", session=s), "첨부가져오기")
        assert r["result_name"] == "막음" and "파일 올림(파일 없음)" in r["target_text"]
        base = Scope.weld_items.fget
        monkeypatch.setattr(Scope, "weld_items", property(lambda self: {**base(self), "missing": [{"kind": "weld_map", "ref": "TWO1", "reason": "일람표 PDF를 만들 수 없음"}]}))
        it.attach_group_seq = upload(s, text="ok2")
        s.flush()
        r = check_result(run_check(b, "수동", session=s), "첨부가져오기")
        assert r["result_name"] == "막음" and "weld_map TWO1" in r["target_text"]


def test_required_and_conditional_sections(db):  # 7.11 필수목차(누락 없음)·해당시목차(판단대기 없음, 사람이 수록하거나 사유와 함께 해당없음)
    with db() as s:
        u, b = make_book(s, "KB")
        c = run_check(b, "수동", session=s)
        req, cond = check_result(c, "필수목차"), check_result(c, "해당시목차")
        assert req["result_name"] == "막음" and "02 " in req["target_text"] and "필수 목차 11개 중 누락" in req["detail"]  # 시연 기대: 필수 11개
        assert cond["result_name"] == "막음" and "05 " in cond["target_text"]
        fill_required(s, b)
        c = run_check(b, "수동", session=s)
        assert results(c)["필수목차"] == "통과" and results(c)["해당시목차"] == "통과"
        assert check_result(c, "필수목차")["target_cnt"] == 0


def test_warnings_orphan_diff_grade(db, d0118):  # 7.11 경고 항목: 수록원천없음·색인차이·등급(올림, 통제기술은 반출 제한)
    with db() as s:
        u, b = make_book(s, "KC")
        it = bs.item_add(b, "02", "원천이 사라질 항목", attach_group_seq=upload(s, text="g"), session=s)
        it.item_status = code("6521", "원천없음", session=s)
        s.flush()
        r = check_result(run_check(b, "수동", session=s), "수록원천없음")
        assert r["result_name"] == "경고" and "02 원천이 사라질 항목" in r["target_text"]
        assert check_result(run_check(b, "수동", session=s), "색인차이")["result_name"] == "통과"
        s.add(TrDiff(run_seq=1, diff_kind=code("6505", "값다름", session=s), src_table="wd_joint", src_seq=1, unit_no=u.unit_no, detail="상태가 다르다",
                     status=code("6506", "열림", session=s), found_at=datetime(2027, 1, 18, 5, 30)))
        s.flush()
        assert check_result(run_check(b, "수동", session=s), "색인차이")["result_name"] == "경고"
        s.scalars(select(TrDiff)).first().status = code("6506", "해소", session=s)
        s.flush()
        assert check_result(run_check(b, "수동", session=s), "색인차이")["result_name"] == "통과"
        # 등급
        assert check_result(run_check(b, "수동", session=s), "등급")["result_name"] == "통과"
        s.add(DbBookItem(book_seq=b.book_seq, sec_no="03", line_no=1, title="통제기술 자료", src_kind=code("6513", "사람", session=s), collect_key="MAN:90",
                         attach_group_seq=upload(s, grade="통제기술", text="ctl"), file_cnt=1, sec_grade=code("1511", "통제기술", session=s),
                         item_status=code("6521", "사용", session=s), add_kind="사람", added_by=1, added_at=datetime(2027, 1, 18)))
        s.flush()
        g = check_result(run_check(b, "수동", session=s), "등급")
        assert g["result_name"] == "경고" and "등급을" in g["detail"] and "반출이 제한" in g["detail"] and g["target_text"] == "통제기술 자료"
        assert code_name(b.sec_grade, session=s) == "통제기술"  # 낮출 수 없다


def test_drawing_revision_warning(db, monkeypatch):  # 7.11 도면개정: 데이터북 기준일 뒤 새 유효 개정이 있으면 경고(as-built 개정 확인)
    with db() as s:
        u, b = make_book(s, "KD")
        g_old, g_new = upload(s, owner="01", table="md_drawing_rev", text="old"), upload(s, owner="01", table="md_drawing_rev", text="new")
        s.add(DbBookItem(book_seq=b.book_seq, sec_no="04", line_no=1, title="도면 D-1 Rev.A", src_kind=code("6513", "01도면", session=s), collect_key="01도면:D-T-1",
                         src_no="D-T-1", attach_group_seq=g_old, file_cnt=1, sec_grade=b.sec_grade, item_status=code("6521", "사용", session=s), add_kind="자동", added_by=1,
                         added_at=datetime(2027, 1, 18)))
        s.flush()
        monkeypatch.setattr(cks, "doc_list", lambda *a, **k: [{"doc_no": "D-T-1", "rev_no": "A", "attach_group_seq": g_old}])
        assert check_result(run_check(b, "수동", session=s), "도면개정")["result_name"] == "통과"
        monkeypatch.setattr(cks, "doc_list", lambda *a, **k: [{"doc_no": "D-T-1", "rev_no": "B", "attach_group_seq": g_new}])
        r = check_result(run_check(b, "수동", session=s), "도면개정")
        assert r["result_name"] == "경고" and r["target_text"] == "D-T-1 Rev.B" and "as-built" in r["detail"]


def test_block_summary_order():  # 7.11 끝: 06-09는 막는 항목 중 앞 둘(미결부적합 → 이동표확인 → 작업지시완료 → 이음판정 순)을 요약으로 보인다
    items = [{"check_name": "미결부적합", "result_name": "막음", "target_text": "NCR-2027-0031"},
             {"check_name": "이동표확인", "result_name": "막음", "target_text": "A, B, C"},
             {"check_name": "작업지시완료", "result_name": "막음", "target_text": "x"}, {"check_name": "필수목차", "result_name": "막음", "target_text": "y"}]
    assert block_summary(items) == "미결부적합 NCR-2027-0031 · 이동표확인 A, B, C"
    assert block_summary([{"check_name": "교정유효", "result_name": "경고"}, {"check_name": "필수목차", "result_name": "막음", "target_text": "y"}]) == "필수목차"


def test_heat_remismatch_after_release_blocks(db, monkeypatch):  # 상-1: 불일치 → 해제 → 재대조 불일치는 옛 해제 기록으로 통과하지 못한다(해제 시각 ≥ 마지막 대조 시각일 때만)
    with db() as s:
        u, b = make_book(s, "K6R")
        g = upload(s, owner="03", table="mt_issue")
        tags = {
            "T-RE": {"tag_no": "T-RE", "verify": {"result_name": "불일치", "verified_at": datetime(2027, 1, 5)}, "released_at": datetime(2027, 1, 2), "issue": _iss(g)},
            "T-AFTER": {"tag_no": "T-AFTER", "verify": {"result_name": "불일치", "verified_at": datetime(2027, 1, 2)}, "released_at": datetime(2027, 1, 3), "issue": _iss(g)},
        }
        _inputs(monkeypatch, [{"tag_no_resolved": "T-RE", "piece_no": None, "tag_no": "T-RE", "wo_seq": 0}], tags)
        h = check_result(run_check(b, "수동", session=s), "용해번호대조")
        assert h["result_name"] == "막음" and "T-RE(불일치)" in h["target_text"]
        _inputs(monkeypatch, [{"tag_no_resolved": "T-AFTER", "piece_no": None, "tag_no": "T-AFTER", "wo_seq": 0}], tags)
        assert check_result(run_check(b, "수동", session=s), "용해번호대조")["result_name"] == "통과"


def test_source_row_without_bundle_is_a_gap(db, monkeypatch):  # 중-1: WPS 둘 중 하나만 파일이 있어도 목차가 수록으로 끝나지 않는다 — 파일 없는 원천 행은 Gap으로 올라 첨부가져오기가 막는다
    from mes.modules.book.collect import gather
    from mes.modules.book.common import secs_of

    with db() as s:
        u, b = make_book(s, "KG")
        g = upload(s, owner="04", table="wd_wps_rev")
        base = Scope.weld_items.fget
        wps = [{"wps_no": "WPS-A", "rev": 0, "wps_rev_seq": None, "bundle": g}, {"wps_no": "WPS-B", "rev": 1, "wps_rev_seq": None, "bundle": None}]
        monkeypatch.setattr(Scope, "weld_items", property(lambda self: {**base(self), "wps": wps}))
        sec = next(x for x in secs_of(s, b.book_seq) if "04WPS" in (code_name(x.src_kind, session=s) or ""))
        es, gaps = gather(Scope(s, b), sec)
        assert [e.key for e in es] == ["04WPS:WPS-AR0"] and [(x.kind, x.ref) for x in gaps] == [("04WPS", "WPS-B Rev.1")]
        r = check_result(run_check(b, "수동", session=s), "첨부가져오기")
        assert r["result_name"] == "막음" and "04WPS WPS-B Rev.1(첨부 묶음 없음)" in r["target_text"]


def test_empty_joints_with_weld_wo_do_not_auto_na(db):  # 중-9: `이음없음` 자동 해당없음도 용접 작업지시가 없을 때만 선다 → 필수 목차(이음이 있어야 하는 것)가 누락으로 막는다
    from mes.modules.book.common import secs_of

    with db() as s:
        u, b = make_book(s, "K5W", wo_status="완료", procs=(("P50", 10),))  # 용접 작업지시가 있고 이음이 없다
        sc = Scope(s, b)
        assert sc.weld_wos and not sc.joints and sc.na_holds("이음없음") is False
        u2, b2 = make_book(s, "K5V", wo_status="완료", procs=(("P20", 10),))
        sc2 = Scope(s, b2)
        assert not sc2.weld_wos and sc2.na_holds("이음없음") is True
