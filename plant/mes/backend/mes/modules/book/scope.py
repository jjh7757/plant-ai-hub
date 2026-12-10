"""데이터북의 범위와 원천 처리 호출 모음 — MES 06 7.9절 "범위"(자동 모으기와 점검이 같은 범위를 쓴다).

**범위**: 그 호기(공장 + 호기번호)의 생산계획(02 `wo_plan`) 모두, 그 계획들의 작업지시(02 `wo_siblings`)와 원작업지시마다의 재작업지시(02 `wo_rework_of`),
그 작업지시들의 이음(04 `joint_list`)과 투입(03 `mt_lineage_input`).

`Scope`는 원천 처리를 **처음 쓸 때 한 번만** 부르고 결과를 쥐고 있다(점검 한 번·모으기 한 번 동안). 읽기만 한다. 계보 색인(`tr_*`)을 쓰지 않는다(4.2절).
05 부적합 `open_ncr`는 구현 전(`NotImplementedError`)일 수 있어 `open_ncrs()` 한 곳에서만 잡는다: 못 읽으면 `(None, 사유)`를 돌려주고 부른 쪽이
**확인 불가(미비)**로 다룬다 — 통과로 보지 않는다.
"""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock

from ..md.models import MdItem
from ..mt import services as _mt
from ..nc import services as _nc
from ..qi import services as _qi
from ..sy import services as _sy
from ..sy.models import SyAttachGroup
from ..wd import services as _wd
from ..wd.models import WdJoint, WdJointNde, WdWeld, WdWeldPass
from ..wo import services as _wo
from ..wo.models import WoPlan
from .models import DbBook

NA_UNAVAILABLE = "확인 불가"


class Scope:
    def __init__(self, s: Session, book: DbBook):
        self.s = s
        self.book = book
        self.unit_no = book.unit_no
        self.plans: list[WoPlan] = list(s.scalars(select(WoPlan).where(WoPlan.plant_seq == book.plant_seq, WoPlan.unit_no == book.unit_no)
                                                  .order_by(WoPlan.plan_seq)))
        self.plan_seqs = [p.plan_seq for p in self.plans]
        self._cache: dict = {}

    # ---------------------------------------------------------------- 작업지시·이음·투입

    def _memo(self, key, fn):
        if key not in self._cache:
            self._cache[key] = fn()
        return self._cache[key]

    @property
    def wos(self) -> list[dict]:
        """생산계획마다 `wo_siblings`(재작업지시 포함, 취소 포함) + 원작업지시마다 `wo_rework_of`에만 있는 것. 공정 순서."""
        def build():
            out, seen = [], set()
            for p in self.plans:
                for w in _wo.wo_siblings(p.plan_seq, session=self.s):
                    if w["wo_seq"] not in seen:
                        seen.add(w["wo_seq"])
                        out.append({**w, "plan_seq": p.plan_seq})
            for w in list(out):
                if w["orig_wo_seq"] is None:
                    for r in _wo.wo_rework_of(w["wo_seq"], session=self.s):
                        if r["wo_seq"] not in seen:
                            seen.add(r["wo_seq"])
                            got = _wo.wo_get(r["wo_seq"], session=self.s) or {}
                            out.append({"wo_seq": r["wo_seq"], "erp_wo_no": r["erp_wo_no"], "status_name": r["status_name"], "status": r["status"],
                                        "work_kind_name": "재작업", "proc_cd": got.get("proc_cd"), "orig_wo_seq": w["wo_seq"], "plan_seq": w["plan_seq"],
                                        "proc_seq": got.get("proc_seq")})
            return out

        return self._memo("wos", build)

    @property
    def joints(self) -> list[dict]:
        """무효가 아닌 이음(`joint_list`, 작업지시마다). 같은 이음이 원작업지시와 재작업지시에서 겹치면 한 번만(원작업지시 쪽)."""
        def build():
            seen, out = set(), []
            for w in self.wos:
                for j in _wd.joint_list(w["wo_seq"], session=self.s):
                    if j["joint_seq"] not in seen:
                        seen.add(j["joint_seq"])
                        out.append({**j, "wo_seq": w["wo_seq"], "plan_seq": w["plan_seq"]})
            return out

        return self._memo("joints", build)

    @property
    def weld_wos(self) -> list[dict]:
        """취소가 아닌 용접 공정(`wo.weld_proc_cds`) 작업지시. 이음이 있어야 하는 호기를 가려낸다(7.10·7.11절 "대상 없음"과 "아직 기록되지 않음"의 구별)."""
        procs = _wo.weld_proc_cds(session=self.s)
        return [w for w in self.wos if w.get("proc_cd") in procs and w.get("status_name") != "취소"]

    @property
    def joint_rows(self) -> dict[int, WdJoint]:
        return self._memo("joint_rows", lambda: {j["joint_seq"]: self.s.get(WdJoint, j["joint_seq"]) for j in self.joints})

    def nde_required(self, joint_seq: int) -> bool:
        """이음에 (무효 아닌) 검사 요구가 하나라도 있는가(04 7.10절 "검사 요구가 없음")."""
        def build():
            seqs = [j["joint_seq"] for j in self.joints]
            if not seqs:
                return set()
            return set(self.s.scalars(select(WdJointNde.joint_seq).where(WdJointNde.joint_seq.in_(seqs)).distinct()))

        return joint_seq in self._memo("nde_req", build)

    @property
    def inputs(self) -> list[dict]:
        """투입(취소 제외). 행마다 `wo_seq`·`tag_no_resolved`(피스 투입은 그 피스의 식별표 번호)를 더한다."""
        def build():
            out = []
            for w in self.wos:
                for r in _mt.mt_lineage_input(w["wo_seq"], session=self.s):
                    if r.get("status_name") == "취소":
                        continue
                    tag_no = r.get("tag_no")
                    if not tag_no and r.get("piece_no"):
                        p = _mt.mt_piece_get(r["piece_no"], session=self.s)
                        tag_no = p.get("tag_no") if p else None
                    out.append({**r, "wo_seq": w["wo_seq"], "tag_no_resolved": tag_no})
            return out

        return self._memo("inputs", build)

    @property
    def material_inputs(self) -> list[dict]:
        """피스·식별표 투입(생산 Lot 투입은 뺀다). 원자재 투입이다."""
        return [r for r in self.inputs if r.get("piece_no") or r.get("tag_no")]

    def tag(self, tag_no: str) -> dict | None:
        return self._memo(("tag", tag_no), lambda: _mt.mt_tag_get(tag_no, session=self.s))

    @property
    def pass_tag_nos(self) -> list[str]:
        """패스에 쓴 용접재료 식별표 번호(취소 아닌 용접·패스, 04 `wd_weld_pass.tag_seq`)."""
        def build():
            seqs = [j["joint_seq"] for j in self.joints]
            if not seqs:
                return []
            wc, pc = _sy.code("4522", "취소", session=self.s), _sy.code("4523", "취소", session=self.s)
            tags = set(self.s.scalars(select(WdWeldPass.tag_seq).join(WdWeld, WdWeld.weld_seq == WdWeldPass.weld_seq)
                                      .where(WdWeld.joint_seq.in_(seqs), WdWeld.status != wc, WdWeldPass.status != pc,
                                             WdWeldPass.tag_seq.is_not(None))))
            out = []
            for t in sorted(tags):
                tg = _mt.mt_tag_get(t, session=self.s)
                if tg:
                    out.append(tg["tag_no"])
            return out

        return self._memo("pass_tags", build)

    # ---------------------------------------------------------------- 04·05 묶음 처리

    @property
    def weld_items(self) -> dict:
        """04 `weld_book_items(unit_no)`."""
        return self._memo("weld", lambda: _wd.weld_book_items(self.unit_no, session=self.s))

    @property
    def insp_items(self) -> dict:
        """05 `insp_book_items({unit_no})`(출력 묶음이 없으면 05가 만든다)."""
        return self._memo("insp", lambda: _qi.insp_book_items({"unit_no": self.unit_no}, session=self.s))

    def open_ncrs(self) -> tuple[list[dict] | None, str | None]:
        """05 `open_ncr({unit_no})`. 구현 전이면 `(None, 사유)` — 부른 쪽이 확인 불가(미비)로 다룬다."""
        def build():
            try:
                return list(_nc.open_ncr({"unit_no": self.unit_no}, session=self.s)), None
            except NotImplementedError:
                return None, "05 open_ncr 미구현"

        return self._memo("open_ncr", build)

    def trv(self, plan_seq: int) -> dict | None:
        return self._memo(("trv", plan_seq), lambda: _qi.trv_get(plan_seq, session=self.s))

    # ---------------------------------------------------------------- 해당없음 자동 판정(7.10절)

    def na_holds(self, rule: str, src_filter: str | None = None) -> bool:
        """해당없음 자동 판정 조건(7.10절 표). 규칙 이름은 6.4절의 값(`이음없음`·`보수없음`·`PWHT없음`·`부적합없음`·`원자재없음`·`재료패스없음`·`공정없음`)."""
        if rule == "이음없음":
            return not self.joints and not self.weld_wos  # 용접 작업지시가 있는데 이음이 없으면 "대상 없음"이 아니라 "아직 기록되지 않음"이다
        if rule == "보수없음":
            return not self.weld_items.get("repairs")
        if rule == "PWHT없음":
            return not any(r.pwht_req for r in self.joint_rows.values() if r is not None)
        if rule == "부적합없음":
            return not self.insp_items.get("ncr_reports")
        if rule == "원자재없음":
            return not self.material_inputs
        if rule == "재료패스없음":
            return not self.pass_tag_nos
        if rule == "공정없음":
            procs = filter_procs(src_filter)[0]
            return not any(w.get("proc_cd") in procs for w in self.wos if w.get("status_name") != "취소")
        return False  # `없음`·모르는 값

    def has_material(self) -> bool:
        """자재 목록(03자재목록)의 재료: 범위에 피스·식별표 투입이 있다."""
        return bool(self.material_inputs)

    def grade_of_plans(self) -> str | None:
        g = None
        for p in self.plans:
            g = _sy.grade_max(g, p.sec_grade, session=self.s)
        return g

    def latest_plan(self) -> WoPlan | None:
        """가장 최근에 받은 생산계획(7.8절 머리 값)."""
        return max(self.plans, key=lambda p: (p.last_recv_at or clock.now(), p.plan_seq), default=None) if self.plans else None

    def item_seqs(self) -> list[int]:
        return sorted({p.item_seq for p in self.plans})

    def item_no(self, item_seq: int) -> str | None:
        it = self.s.get(MdItem, item_seq)
        return it.item_no if it else None

    def group_grade(self, group_seq: int | None) -> str | None:
        g = self.s.get(SyAttachGroup, group_seq) if group_seq else None
        return g.sec_grade if g else None


def filter_procs(src_filter: str | None) -> tuple[set[str], bool]:
    """수집 조건 글에서 공정코드와 `제외` 여부를 읽는다. `함께: …` 꼬리는 뗀다. 예 `P90` → ({P90}, False), `P90 제외` → ({P90}, True)."""
    text = (src_filter or "").split("함께:")[0].strip()
    if not text:
        return set(), False
    exclude = "제외" in text
    toks = {t for t in text.replace(",", " ").split() if t and t != "제외"}
    return toks, exclude


def extra_kinds(src_filter: str | None) -> list[str]:
    """수집 조건 글의 `함께: 05이동표, 04PQR` → 함께 모을 수집원천 이름들(seed 정함, 12절)."""
    t = src_filter or ""
    if "함께:" not in t:
        return []
    tail = t.split("함께:", 1)[1]
    return [x.strip() for x in tail.replace("、", ",").split(",") if x.strip()]
