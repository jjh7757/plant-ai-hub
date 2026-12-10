"""06 7.1~7.3절: 계보 색인 만들기 — 원천 대응 표의 행마다 마디·간선이 생기고, 증분은 멱등이고, 재색인·대조가 어긋남을 찾아 고친다."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import func, select

from plant_common import clock
from plant_common.codes import code, code_name

from mes.modules.tr import index_services as ix
from mes.modules.tr.models import TrDiff, TrEdge, TrIndexRun, TrNode, TrSyncState

from .helpers import NOW, add_ncr, build_index, make_input, make_prod_lot, scene


def node(s, kind: str, key: str) -> TrNode | None:
    return s.scalars(select(TrNode).where(TrNode.node_kind == code("6501", kind, session=s), TrNode.node_key == key)).first()


def edges(s, kind: str, *, frm: TrNode | None = None, to: TrNode | None = None, void: bool | None = None) -> list[TrEdge]:
    q = select(TrEdge).where(TrEdge.edge_kind == code("6502", kind, session=s))
    if frm is not None:
        q = q.where(TrEdge.from_node == frm.node_seq)
    if to is not None:
        q = q.where(TrEdge.to_node == to.node_seq)
    if void is not None:
        q = q.where(TrEdge.is_void == void)
    return list(s.scalars(q))


def test_all_rows_become_nodes_and_edges(db):  # 06 7.1: 원천 대응 표의 행마다
    with db() as s:
        sc = scene(s, "A")
        add_ncr(s, sc)
        r = build_index(s)
        assert r["errors"] == 0 and r["nodes"] > 10 and r["edges"] > 10
        # 02: 소속 — 생산계획 → 호기 → 프로젝트, 작업지시 → 생산계획
        plan, unit, pjt, wo = node(s, "생산계획", "T-TRP-A"), node(s, "호기", sc.unit_no), node(s, "프로젝트", sc.pjt_no), node(s, "작업지시", "TTRA0001")
        assert plan.label.startswith("[2호기]") and unit.label == "시험호기 A" and wo.state_text == "진행"
        assert len(edges(s, "소속", frm=plan, to=unit)) == 1 and len(edges(s, "소속", frm=unit, to=pjt)) == 1
        assert len(edges(s, "소속", frm=wo, to=plan)) == 1
        # 03: 출처 — 용해번호 → 자재Lot → 식별표, 절단 — 식별표 → 피스, 투입 — 피스 → 작업지시(속성 = 투입구분)
        heat, lot = node(s, "용해번호", sc.heat), node(s, "자재Lot", f"{sc.lot}@RM-TB-213T22-3840")
        tag = node(s, "식별표", sc.tag.tag_no)
        assert heat is not None and lot is not None and tag.state_text == "대조완료"
        assert len(edges(s, "출처", frm=heat, to=lot)) == 1 and len(edges(s, "출처", frm=lot, to=tag)) == 1
        p1, p2, p3 = (node(s, "피스", p.piece_no) for p in sc.pieces)
        assert [len(edges(s, "절단", frm=tag, to=p)) for p in (p1, p2, p3)] == [1, 1, 1]
        inp = edges(s, "투입", frm=p1, to=wo)
        assert len(inp) == 1 and inp[0].attr == "피스" and inp[0].edge_class == code("6503", "계보", session=s)
        # 04: 이음 — 모재 A·B, 소속, 적용WPS, 용접(용접사, 프로세스), 용접재료
        j = node(s, "이음", sc.joints[0].joint_no)
        base = {e.attr: e.from_node for e in edges(s, "모재", to=j)}
        assert base == {"A": p2.node_seq, "B": p1.node_seq}
        assert len(edges(s, "소속", frm=j, to=wo)) == 1
        wps = node(s, "WPS", f"{sc.wps.wps.wps_no}R2")
        assert len(edges(s, "적용WPS", frm=j, to=wps)) == 1
        w = edges(s, "용접", frm=j)
        assert len(w) == 1 and w[0].attr == "GTAW" and w[0].repair_rev == 0 and w[0].edge_class == code("6503", "기록", session=s)  # 패스 둘이 간선 하나
        assert node(s, "용접사", sc.welder.stamp_no).node_seq == w[0].to_node
        ctag = node(s, "식별표", sc.cons_tag.tag_no)
        assert len(edges(s, "용접재료", frm=j, to=ctag)) == 1
        assert node(s, "용해번호", sc.mfr) is not None  # 용접재료 식별표의 용해번호 칸 = 제조 Lot
        # 05: 검사 — 이음 → 검사, 작업지시 → 검사. 부적합 — 대상 → 부적합, 작업지시 → 부적합
        insp = node(s, "검사", sc.insp.insp_no)
        assert insp.state_text == "합격" and len(edges(s, "검사", frm=j, to=insp)) == 1 and len(edges(s, "검사", frm=wo, to=insp)) == 1
        ncr = node(s, "부적합", "T-NCR-TR-1")
        assert ncr.state_text == "발행" and len(edges(s, "부적합", frm=j, to=ncr)) == 1 and len(edges(s, "부적합", frm=wo, to=ncr)) == 1


def test_draft_ncr_is_not_indexed(db):  # 06 7.1 부적합 행: 초안은 만들지 않는다
    with db() as s:
        sc = scene(s, "B")
        from ..rp.helpers import ncr

        ncr(s, sc.plan, sc.wo, None, status=None)
        build_index(s)
        assert s.scalar(select(func.count()).select_from(TrNode).where(TrNode.node_kind == code("6501", "부적합", session=s))) == 0


def test_internal_made_items_have_no_heat_node(db):  # 06 7.1 출고 통지 행: 용해번호가 없으면(사내제작품) 만들지 않는다
    with db() as s:
        sc = scene(s, "C")
        from .helpers import make_issue

        make_issue(s, sc.plant, "TTRO-IN", "T-LOT-IN", None)
        build_index(s)
        assert node(s, "자재Lot", "T-LOT-IN@RM-TB-213T22-3840") is None


def test_incremental_is_idempotent(db):  # 06 7.2 2·6: 같은 행을 다시 반영해도 결과가 같고 바뀐 것이 없으면 줄을 남기지 않는다
    with db() as s:
        scene(s, "A")
        build_index(s)
        n_nodes, n_edges = s.scalar(select(func.count()).select_from(TrNode)), s.scalar(select(func.count()).select_from(TrEdge))
        runs = s.scalar(select(func.count()).select_from(TrIndexRun))
        r = ix.sync_once(s)  # 워터마크에서 2분을 빼고 겹쳐 읽으므로 같은 행을 다시 읽는다
        assert r["rows"] > 0 and r["nodes"] == 0 and r["edges"] == 0 and r["run_seq"] is None
        assert s.scalar(select(func.count()).select_from(TrNode)) == n_nodes and s.scalar(select(func.count()).select_from(TrEdge)) == n_edges
        assert s.scalar(select(func.count()).select_from(TrIndexRun)) == runs  # 빈 줄 없음
        st = s.get(TrSyncState, "wd_joint")
        assert st.last_run_at == NOW and st.lag_min == 0 and st.owner_doc == "04"


def test_incremental_picks_new_and_changed_rows(db):  # 06 7.2: 워터마크 뒤에 바뀐 행만 반영한다(새 이음, 상태 변경, 취소)
    with db() as s:
        sc = scene(s, "A")
        build_index(s)
        clock.set_frozen(NOW + timedelta(minutes=5))
        sc.joints[0].status = code("4504", "합격", session=s)
        sc.wo.status = code("2501", "취소", session=s)
        s.flush()
        r = ix.sync_once(s)
        assert r["nodes"] >= 2
        assert node(s, "이음", sc.joints[0].joint_no).state_text == "합격"
        wo = node(s, "작업지시", sc.wo.erp_wo_no)
        assert wo.state_text == "취소" and wo.is_void
        assert all(e.is_void for e in edges(s, "소속", frm=wo))  # 취소는 무효
        # 새 투입(취소)
        inp = make_input(s, sc.wo, piece=sc.pieces[2], status="취소")
        clock.set_frozen(NOW + timedelta(minutes=10))
        ix.sync_once(s)
        e = s.scalars(select(TrEdge).where(TrEdge.src_table == "mt_input", TrEdge.src_seq == inp.input_seq)).one()
        assert e.is_void and e.attr == "피스"


def test_pass_cancel_voids_edge_and_regroups(db):  # 06 7.1 용접 패스: 패스 취소는 무효, 같은 이음·차수·용접사는 하나로 모은다
    with db() as s:
        sc = scene(s, "A", n_joints=1)
        build_index(s)
        j = node(s, "이음", sc.joints[0].joint_no)
        assert len(edges(s, "용접", frm=j, void=False)) == 1
        from mes.modules.wd.models import WdWeldPass

        clock.set_frozen(NOW + timedelta(minutes=5))
        for p in s.scalars(select(WdWeldPass)):
            p.status = code("4523", "취소", session=s)
        s.flush()
        ix.sync_once(s)
        assert edges(s, "용접", frm=j, void=False) == [] and len(edges(s, "용접", frm=j, void=True)) == 1
        assert edges(s, "용접재료", frm=j, void=False) == []


def test_void_joint_voids_its_edges(db):  # 06 7.1 이음 행: 무효 이음은 무효
    with db() as s:
        sc = scene(s, "A", n_joints=1)
        build_index(s)
        clock.set_frozen(NOW + timedelta(minutes=5))
        sc.joints[0].is_void = True
        s.flush()
        ix.sync_once(s)
        j = node(s, "이음", sc.joints[0].joint_no)
        mine = [e for e in s.scalars(select(TrEdge).where(TrEdge.from_node == j.node_seq)) if e.src_table != "qi_nde_joint"]  # 검사 간선은 검사 기록의 것
        assert j.is_void and mine and all(e.is_void for e in mine)
        assert all(e.is_void for e in edges(s, "모재", to=j))


def test_sync_failure_of_one_source_does_not_stop_others(db, monkeypatch):  # 06 7.2 5: 한 원천이 실패하면 그 원천만 실패로 남기고 다음 원천으로 간다
    with db() as s:
        scene(s, "A")
        spec = ix.SPEC_BY["mt_idtag"]
        monkeypatch.setattr(spec, "handle", lambda ixr, r: (_ for _ in ()).throw(RuntimeError("시험 오류")))
        r = ix.sync_once(s)
        assert r["errors"] == 1 and "mt_idtag" in r["warnings"][0]
        st = s.get(TrSyncState, "mt_idtag")  # 실패한 원천의 워터마크는 옮기지 않고(처음부터), 지연은 "한 번도 성공 못 함"으로 남긴다(M4)
        assert st.last_updated_at == ix.EPOCH and st.last_run_at is None and st.lag_min == ix.LAG_NEVER
        assert s.get(TrSyncState, "wd_joint") is not None and node(s, "이음", "T-TRA-CW-001") is not None
        run = s.get(TrIndexRun, r["run_seq"])
        assert code_name(run.result, session=s) == "경고" and "시험 오류" in run.message


def test_batch_limit_continues_next_run(db):  # 06 3.2 `tr.sync_batch_rows`: 넘으면 다음 실행에서 이어 한다
    from mes.modules.sy.models import SyEnv

    with db() as s:
        scene(s, "A")
        s.scalars(select(SyEnv).where(SyEnv.env_key == "tr.sync_batch_rows")).one().env_value = "3"
        s.flush()
        r1 = ix.sync_once(s)
        assert "mt_input" in r1["truncated"] or r1["truncated"]
        tot = ix.sync_drain(s)
        assert tot["loops"] >= 1
        assert node(s, "이음", "T-TRA-CW-002") is not None and node(s, "검사", "T-QI-TR-A") is not None
        assert s.get(TrSyncState, "wd_joint").lag_min == 0


def test_unresolved_upper_node_is_filled_later(db):  # 06 7.2 4: 먼저 도착한 아래 행의 위 마디는 "원본 대기"로 만들고 그 원천을 처리할 때 채운다
    with db() as s:
        sc = scene(s, "A")
        build_index(s)
        # 작업지시 마디를 지워 두고 이음만 다시 반영하면 번호만 가진 마디가 생기는 경우는 stub 만들기가 맡는다
        ixr = ix.Indexer(s, 0)
        stub = ixr.node("작업지시", "T-NEW-WO", sc.plant, stub=True)
        n = s.get(TrNode, stub.seq)
        assert n.state_text == "원본 대기"
        again = ixr.node("작업지시", "T-NEW-WO", sc.plant, ref_table="wo_workorder", ref_seq=1, state="진행")
        assert s.get(TrNode, again.seq).state_text == "진행" and again.seq == stub.seq


def test_prod_lot_chain(db):  # 06 7.1 생산 Lot 행: 생산계획 → 생산 Lot, 상위 투입은 투입 간선(생산 Lot → 상위 작업지시)
    with db() as s:
        sc = scene(s, "A")
        from ..wo.helpers import make_plan, make_wo

        low = make_plan(s, "T-TRP-A-LOW", plant_seq=sc.plant, pjt_no=sc.pjt_no, unit_no=sc.unit_no)
        make_wo(s, low, "TTRALOW01", "P50", "완료")
        lot = make_prod_lot(s, low)
        make_input(s, sc.wo, prod_lot=lot)
        build_index(s)
        ln = node(s, "생산Lot", lot.lot_no)
        assert ln.state_text == "생산중"
        assert len(edges(s, "소속", frm=node(s, "생산계획", "T-TRA-LOW".replace("T-TRA", "T-TRP"))
                         if False else node(s, "생산계획", "T-TRP-A-LOW"), to=ln)) == 1
        inp = edges(s, "투입", frm=ln, to=node(s, "작업지시", "TTRA0001"))
        assert len(inp) == 1 and inp[0].attr == "생산Lot"


def test_reindex_unit_rebuilds_and_removes_stale(db):  # 06 7.3, 5.6: 재색인은 호기의 마디·간선을 원본에서 다시 만들고 원본에 없는 것을 지운다
    with db() as s:
        sc = scene(s, "A")
        build_index(s)
        # 색인을 손상한다: 가짜 간선 하나, 간선 하나 삭제, 상태 글 변조
        j = node(s, "이음", sc.joints[0].joint_no)
        wo = node(s, "작업지시", sc.wo.erp_wo_no)
        fake = TrEdge(from_node=j.node_seq, to_node=wo.node_seq, edge_kind=code("6502", "보수", session=s), edge_class=code("6503", "기록", session=s),
                      src_table="wd_repair", src_seq=987654, src_sub="-", synced_at=NOW, run_seq=0)
        s.add(fake)
        victim = edges(s, "모재", to=j)[0]
        s.delete(victim)
        j.state_text = "엉뚱"
        s.flush()
        r = ix.reindex(s, "호기", sc.unit_no, run_by=None)
        assert r["units"] == 1 and not r["warnings"]
        assert s.get(TrEdge, fake.edge_seq) is None  # 원본에 없는 간선은 지운다(fake는 src_seq가 범위 밖이라 남을 수 있어 아래에서 다시 본다)
        assert len(edges(s, "모재", to=j)) == 2 and node(s, "이음", sc.joints[0].joint_no).state_text == "검사대기"


def test_reindex_all_clears_and_drains(db):  # 06 7.3: 전체는 워터마크를 처음으로 돌리고 증분을 처음부터 돈다
    with db() as s:
        scene(s, "A")
        build_index(s)
        n = s.scalar(select(func.count()).select_from(TrEdge))
        r = ix.reindex(s, "전체")
        assert s.scalar(select(func.count()).select_from(TrEdge)) == n and r["edges"] == n
        run = s.get(TrIndexRun, r["run_seq"])
        assert code_name(run.run_kind, session=s) == "재색인" and run.scope_kind == "전체"


def test_daily_check_finds_and_fixes_drift(db):  # 06 7.3 표: 어긋난 호기를 찾아 tr_diff에 남기고 재색인해 해소한다. 지워진 원본은 '원본없음'
    with db() as s:
        sc = scene(s, "A")
        build_index(s)
        r0 = ix.daily_check(s, NOW.date(), extra_units=[(sc.plant, sc.unit_no)])
        assert r0["found"] == 0 and r0["open"] == 0  # 맞는 색인은 차이 0(시연 7.20 "차이 0")
        # 원본이 바뀌었는데 색인이 못 따라간 경우(워터마크 뒤 늦은 커밋을 흉내): 이음 상태를 색인 모르게 바꾼다
        j = node(s, "이음", sc.joints[0].joint_no)
        j.state_text = "엉뚱"
        victim = edges(s, "모재", to=j)[0]
        s.delete(victim)
        s.flush()
        r = ix.daily_check(s, NOW.date(), extra_units=[(sc.plant, sc.unit_no)])
        assert r["found"] == 2 and r["reindexed"] == 1 and r["resolved"] == 2 and r["open"] == 0
        diffs = list(s.scalars(select(TrDiff).order_by(TrDiff.diff_seq)))
        assert {code_name(d.diff_kind, session=s) for d in diffs} == {"색인없음", "값다름"}
        assert all(code_name(d.status, session=s) == "해소" and d.resolved_run_seq == r["run_seq"] and d.unit_no == sc.unit_no for d in diffs)
        assert len(edges(s, "모재", to=node(s, "이음", sc.joints[0].joint_no))) == 2


def test_daily_check_detects_deleted_source(db):  # 06 7.3 3: 행 삭제는 updated_at으로 잡히지 않는다 — 원본 행이 사라진 마디를 찾는다
    with db() as s:
        sc = scene(s, "A", n_joints=2)
        build_index(s)
        gone = sc.joints[1]
        from mes.modules.wd.models import WdJointNde, WdWeld, WdWeldPass

        for w in list(s.scalars(select(WdWeld).where(WdWeld.joint_seq == gone.joint_seq))):
            for p in list(s.scalars(select(WdWeldPass).where(WdWeldPass.weld_seq == w.weld_seq))):
                s.delete(p)
            s.delete(w)
        for n in list(s.scalars(select(WdJointNde).where(WdJointNde.joint_seq == gone.joint_seq))):
            s.delete(n)
        for r in list(s.scalars(select(__import__("mes.modules.qi.models", fromlist=["QiNdeJoint"]).QiNdeJoint).where(
                __import__("mes.modules.qi.models", fromlist=["QiNdeJoint"]).QiNdeJoint.joint_seq == gone.joint_seq))):
            s.delete(r)
        s.delete(gone)
        s.flush()
        r = ix.daily_check(s, NOW.date() + timedelta(days=30))  # 기준일에 바뀐 호기는 없다: 원본없음 마디가 호기를 끌어온다
        assert r["orphans"] >= 1 and r["found"] >= 1 and r["reindexed"] == 1 and r["open"] == 0
        n = node(s, "이음", gone.joint_no)
        assert n is None  # 간선이 없어진 마디는 지운다
        assert any(code_name(d.diff_kind, session=s) == "원본없음" and code_name(d.status, session=s) == "해소" for d in s.scalars(select(TrDiff)))


def test_changed_units_uses_base_date(db):  # 06 7.3 1: 대상 호기 = 전날 원천 행이 바뀐 호기
    with db() as s:
        sc = scene(s, "A")
        assert (sc.plant, sc.unit_no) in ix.changed_units(s, NOW.date())
        assert (sc.plant, sc.unit_no) not in ix.changed_units(s, NOW.date() - timedelta(days=1))


def test_index_as_of_and_behind_sources(db):  # 06 5.1 머리: 색인 기준 시각 = 마지막 증분 끝 시각, 뒤처진 원천을 알린다
    with db() as s:
        sc = scene(s, "A")
        assert ix.index_as_of(s) is None and "wd_joint" in ix.behind_sources(s)
        build_index(s)
        assert ix.index_as_of(s) == NOW and ix.behind_sources(s) == []
        clock.set_frozen(NOW + timedelta(minutes=30))
        sc.joints[0].status = code("4504", "합격", session=s)
        sc.joints[0].updated_at = NOW + timedelta(minutes=30)
        s.flush()
        assert "wd_joint" in ix.behind_sources(s)
