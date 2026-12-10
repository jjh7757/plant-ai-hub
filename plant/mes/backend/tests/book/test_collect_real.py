"""06 7.9·7.10·7.11절을 **진짜 원천**(04 이음·용접, 05 검사)으로: 자동 모으기가 수록 행을 채우고, 확정되지 않은 검사와 미비 항목은 점검이 막는다.

장면: 검사 기록 시험 장면(`rec_scene`: 생산계획·확정 ITP·이음 2개·RT 요구)에 호기번호를 붙이고, 공정검사와 RT 보고서를 실제 처리로 확정한다.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select

from plant_common.codes import code, code_name

from mes.modules.book import book_services as bs
from mes.modules.book.check_services import run_check
from mes.modules.book.collect import collect_book
from mes.modules.book.common import secs_of, used_items
from mes.modules.book.models import DbBook, DbBookItem
from mes.modules.qi import insp_services as ins
from mes.modules.qi import nde_services as nde
from mes.modules.qi.common import Actor
from mes.modules.qi.models import QiInsp
from mes.modules.sy.attach_services import attach_list
from mes.modules.wd.models import WdJoint
from mes.modules.wo.models import WoWorkorder

from ..qi.helpers import item_seq, make_reader, make_xray, rec_scene
from .book_helpers import check_result, results

UNIT = "T-BKREAL"


def _a(w):
    return Actor(who=None, user_seq=1, worker_seq=w)


@pytest.fixture()
def real(db, d0118):
    """호기 `T-BKREAL`: 이음 2개(용접 완료), 확정된 공정검사 1건·RT 보고서 1건(이음 2개 합격), 확정하지 않은 공정검사 1건."""
    with db() as s:
        sc = rec_scene(s, "BC", n_joints=2)
        sc.plan.unit_no = UNIT
        for w in sc.wos.values():
            w.unit_no = UNIT
        for j in sc.joints:
            j.unit_no = UNIT
        s.flush()
        w = make_reader(s, "TBCRD1")
        pl = sc.wos["P50"].plant_seq
        r = ins.self_check_save({"wo_seq": sc.wos["P50"].wo_seq, "mode": "자주", "stage": "종물",
                                 "items": [{"insp_item_seq": item_seq(s, "VT"), "item_judge": "합격"}]}, actor=_a(w), session=s)
        ins.insp_confirm(r["insp_seq"], actor=_a(w), session=s)
        draft = ins.self_check_save({"wo_seq": sc.wos["P50"].wo_seq, "mode": "자주", "stage": "종물",
                                     "items": [{"insp_item_seq": item_seq(s, "VT"), "item_judge": "합격"}]}, actor=_a(w), session=s)  # 확정하지 않는다
        b = nde.nde_batch_create({"wo_seq": sc.wos["P70"].wo_seq, "insp_item_seq": item_seq(s, "RT"), "all": True, "gauge_no": make_xray(s, pl, "TG-XR-BC")},
                                 actor=_a(w), session=s)
        nde.nde_shots(b["head"]["insp_seq"], [{"joint_seq": j.joint_seq, "media_no": "1", "files": [{"name": "a.png", "data_b64": "iVBORw0KGgo="}]}
                                              for j in sc.joints], actor=_a(w), session=s)
        nde.nde_reads(b["head"]["insp_seq"], [{"joint_seq": j.joint_seq, "judge": "합격"} for j in sc.joints], actor=_a(w), session=s)
        ins.insp_confirm(b["head"]["insp_seq"], actor=_a(w), session=s)
        book = bs.book_create(UNIT, pl, session=s)
        return {"book": book.book_seq, "proc": r["insp_no"], "draft": draft["insp_no"], "nde": b["head"]["insp_no"], "plan": sc.plan.plan_seq,
                "joints": [j.joint_no for j in sc.joints], "wo50": sc.wos["P50"].erp_wo_no}


def _items(s, seq):
    return {i.collect_key: i for i in s.scalars(select(DbBookItem).where(DbBookItem.book_seq == seq))}


def _fill(s, seq):
    return {x.sec_no: code_name(x.fill_status, session=s) for x in secs_of(s, seq)}


def test_collect_fills_rows_from_real_sources(db, real):  # 7.9 표: 04 weld_book_items·05 insp_book_items → 수록 항목, 7.10 수록 상태
    with db() as s:
        b = s.get(DbBook, real["book"])
        r = collect_book(b, session=s)
        assert r["added"] > 0 and r["updated"] == 0 and r["gaps"] == []
        its = _items(s, b.book_seq)
        # 05: 확정된 것만 — NDE 보고서와 공정검사 성적서. 확정하지 않은 공정검사는 들어오지 않는다
        assert f"05NDE:{real['nde']}" in its and f"05공정검사:{real['proc']}" in its and f"05공정검사:{real['draft']}" not in its
        nde_it = its[f"05NDE:{real['nde']}"]
        assert nde_it.sec_no == "15" and nde_it.src_no == real["nde"] and nde_it.file_cnt == 1 and code_name(nde_it.item_status, session=s) == "사용"
        assert attach_list(nde_it.attach_group_seq, session=s)[0]["file_name"].endswith(".pdf")  # 원본 문서의 묶음을 가리킨다(복사하지 않는다)
        assert its[f"05공정검사:{real['proc']}"].sec_no == "16"
        # 04: WPS·PQR(순번 09), 일람표(순번 11, 이 문서가 PDF를 만들어 둔 묶음)
        keys = set(its)
        assert any(k.startswith("04WPS:WPS-TQ-BC") for k in keys) and any(k.startswith("04PQR:") for k in keys)
        wm = its[f"04weldmap:{real['wo50']}"]
        assert wm.sec_no == "11" and wm.file_cnt == 1 and attach_list(wm.attach_group_seq, session=s)[0]["file_name"] == f"weldmap_{real['wo50']}.pdf"
        assert wm.plan_seq == real["plan"]
        # 05교정: 그 범위의 기록에 쓴 계측기의 그때 유효했던 교정
        assert any(k.startswith("05교정:TG-XR-BC@") for k in keys)
        got = _fill(s, b.book_seq)
        assert got["09"] == got["11"] == got["15"] == got["16"] == got["19"] == "수록"
        assert any(k.startswith("05ITP:") for k in keys) and not any(k.startswith("05이동표:") for k in keys)  # 확정 ITP의 서명본은 들어오고, 확인하지 않은 이동표(출력본 없음)는 안 들어온다
        assert got["06"] == "수록" and got["17"] == "누락"  # 수압시험 기록 없음
        assert got["13"] == "해당없음" and got["14"] == "해당없음" and got["18"] == "해당없음"  # 보수·PWHT·부적합 없음(자동)


def test_recollect_updates_same_items(db, real):  # 7.9 같은 항목: 같은 판정 키면 새 항목을 만들지 않는다. 일람표는 그대로 두고(다시 만들 이유가 없다) 발행 때만 다시 만든다
    with db() as s:
        b = s.get(DbBook, real["book"])
        collect_book(b, session=s)
        first = _items(s, b.book_seq)
        wm_group = first[f"04weldmap:{real['wo50']}"].attach_group_seq
        r = collect_book(b, session=s)
        second = _items(s, b.book_seq)
        assert r["added"] == 0 and r["updated"] >= 1 and set(first) == set(second)
        assert {k: v.bitem_seq for k, v in first.items()} == {k: v.bitem_seq for k, v in second.items()}
        assert second[f"04weldmap:{real['wo50']}"].attach_group_seq == wm_group
        collect_book(b, refresh_generated=True, session=s)  # 발행 때: 만든 파일을 다시 만든다
        assert _items(s, b.book_seq)[f"04weldmap:{real['wo50']}"].attach_group_seq != wm_group
        assert len(used_items(s, b.book_seq)) == len([i for i in _items(s, b.book_seq).values() if code_name(i.item_status, session=s) == "사용"])


def test_cancelled_source_becomes_orphan_and_check_warns(db, real):  # 7.9 사라진 원천(검사 기록 취소)은 지우지 않고 원천없음 → 점검 경고. 필수 15는 누락
    with db() as s:
        b = s.get(DbBook, real["book"])
        collect_book(b, session=s)
        i = s.scalars(select(QiInsp).where(QiInsp.insp_no == real["nde"])).one()
        i.status = code("5509", "취소", session=s)
        s.flush()
        collect_book(b, session=s)
        it = _items(s, b.book_seq)[f"05NDE:{real['nde']}"]
        assert code_name(it.item_status, session=s) == "원천없음"
        assert _fill(s, b.book_seq)["15"] == "누락"
        c = run_check(b, "수동", session=s)
        r = results(c)
        assert r["수록원천없음"] == "경고" and r["필수목차"] == "막음"
        assert real["nde"] not in (check_result(c, "필수목차")["target_text"] or "")  # 목차 15는 항목 이름으로 나온다
        assert any(real["nde"] in (x.title or "") or real["nde"] == x.src_no for x in s.scalars(select(DbBookItem).where(DbBookItem.book_seq == b.book_seq,
                                                                                                                        DbBookItem.item_status == code("6521", "원천없음", session=s))))


def test_check_on_real_sources_blocks(db, real):  # 7.11: 확정되지 않은 것·미비 항목이 점검을 막는다. 이음 판정은 진짜 이음 상태를 본다
    with db() as s:
        b = s.get(DbBook, real["book"])
        collect_book(b, session=s)
        c = run_check(b, "수동", session=s)
        r = results(c)
        assert r["이음판정"] == "통과"  # RT 보고서 확정으로 이음 2개가 합격
        assert r["작업지시완료"] == "막음" and r["이동표확인"] == "막음" and r["H포인트·입회서명본"] == "막음"
        assert r["필수목차"] == "막음" and r["교정유효"] == "통과" and r["용접사WPQ"] == "막음"  # 시험 장면의 패스에는 용접사 WPQ가 없다(WPQ 기록 없음 = 막음)
        assert c["result_name"] == "막음" and c["block_cnt"] >= 4
        assert "이음 2개" in check_result(c, "이음판정")["detail"]
        # 이음 하나를 검사대기로 되돌리면(확정 취소 같은 일) 이음판정이 막는다
        j = s.scalars(select(WdJoint).where(WdJoint.joint_no == real["joints"][0])).one()
        j.status = code("4504", "검사대기", session=s)
        s.flush()
        c2 = run_check(b, "수동", session=s)
        ij = check_result(c2, "이음판정")
        assert ij["result_name"] == "막음" and real["joints"][0] in ij["target_text"]


def test_wo_status_blocks_until_done(db, real):  # 7.11 작업지시완료: 재작업지시 포함 모든 작업지시가 완료·취소
    with db() as s:
        b = s.get(DbBook, real["book"])
        for w in s.scalars(select(WoWorkorder).where(WoWorkorder.plan_seq == real["plan"])):
            w.status = code("2501", "완료", session=s)
        s.flush()
        assert check_result(run_check(b, "수동", session=s), "작업지시완료")["result_name"] == "통과"
