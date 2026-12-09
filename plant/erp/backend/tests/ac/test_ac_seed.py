"""ERP 05 기준 seed: 코드·메뉴·권한·계정과목·전표유형·자동전표 설정."""

from sqlalchemy import func, select

from plant_common.codes import code, code_name

from erp.modules.ac import constants
from erp.modules.ac.models import (
    AcAccount, AcAutoSlipAcct, AcAutoSlipCfg, AcBankAccount, AcEvidence, AcMgmtItem, AcMgmtItemValue, AcSlipType,
)
from erp.modules.ac.services import check_auto_slip_balance
from erp.modules.da.models import DaAccUnit, DaItemAsset
from erp.modules.sy.models import (
    SyAction, SyApprDocCfg, SyApprDocProg, SyEnv, SyExtKeyRule, SyGroupDetailAuth, SyGroupMenuAuth, SyGroupProgExcept, SyMajorCode,
    SyMinorCode, SyProcMenu, SyProcMenuItem, SyProgram, SyUserGroup,
)


def _count(s, model):
    return s.scalar(select(func.count()).select_from(model))


def test_codes_3001_to_3013(db):  # 3.4절 표 + 3009~3013(자체)
    with db() as s:
        majors = {m.major_cd: m for m in s.scalars(select(SyMajorCode).where(SyMajorCode.major_cd.like("3%")))}
        assert sorted(majors) == [f"{n}" for n in range(3001, 3014)]
        assert majors["3001"].major_name == "(회계)_비용 구분" and majors["3007"].major_name == "증빙"
        minors = lambda m: [x.minor_name for x in s.scalars(select(SyMinorCode).where(SyMinorCode.major_cd == m).order_by(SyMinorCode.minor_cd))]  # noqa: E731
        assert minors("3001") == ["제조", "판관"]
        assert minors("3002") == ["일반관리", "결산관리", "인사관리", "구매관리", "영업관리", "프로젝트관리", "원가관리"]
        assert minors("3003") == ["수기분개", "자동분개", "시스템분개"]
        assert minors("3004") == ["프로젝트", "호기", "품목"] and minors("3005") == ["보통예금", "현금", "받을어음"]
        assert minors("3006") == ["세금계산서(일반)", "세금계산서(영세)", "계산서(면세)", "영수증"]
        assert len(minors("3007")) == 7 and minors("3008") == ["프로젝트매출", "일반매출"]
        assert code("3003", "시스템분개") == "3003003"
        # 3005 입금구분 추가 열 `계정과목`, 3006 세금계산서종류 추가 열 `기본 증빙` (01 6.5절 형식)
        assert (majors["3005"].attr1_name, majors["3005"].attr1_type) == ("계정과목", "account")
        assert (majors["3006"].attr1_name, majors["3006"].attr1_type, majors["3006"].attr1_ref) == ("기본 증빙", "code", "3007")
        bank = s.get(SyMinorCode, code("3005", "보통예금"))
        assert s.get(AcAccount, int(bank.attr1)).acct_code == "10300"
        assert s.get(SyMinorCode, code("3005", "받을어음")).attr1 is None  # 3.1절 표에 받을어음 계정이 없다(2차)
        bill = s.get(SyMinorCode, code("3006", "세금계산서(일반)"))
        assert code_name(bill.attr1) == "전자세금계산서(일반과세)"


def test_codes_4001_to_4010(db):
    with db() as s:
        majors = [m.major_cd for m in s.scalars(select(SyMajorCode).where(SyMajorCode.major_cd.like("4%")).order_by(SyMajorCode.major_cd))]
        assert majors == [f"{n}" for n in range(4001, 4011)]
        assert code("4003", "수주") == "4003003" and code("4006", "무상") == "4006002" and code("4010", "취소") == "4010004"


def test_accounts_3_1(db):  # 3.1절 표 41행
    with db() as s:
        assert _count(s, AcAccount) == 41
        a = {x.acct_code: x for x in s.scalars(select(AcAccount))}
        assert a["10800"].acct_name == "외상매출금" and a["10800"].bal_side == "D" and a["10800"].need_cust
        assert a["25900"].bal_side == "C" and a["50300"].acct_name == "(제)급여"
        assert a["50300"].cost_type == code("3001", "제조") and a["50300"].cost_acct_kind == code("3010", "노무비")
        assert a["81100"].cost_type == code("3001", "판관") and a["81100"].cost_acct_kind == code("3010", "판매관리비")
        assert a["40100"].cost_acct_kind == code("3010", "매출액") and a["40100"].cost_type is None
        assert a["50300"].need_cc and not a["10100"].need_cc  # 5.8절 규칙 ②: 비용구분이 있으면 코스트센터필수
        assert not a["59100"].is_postable and a["59400"].is_postable  # 7.1절 집합계정은 결산전표 유형만
        assert all(x.use_yn for x in a.values())
        # 3.2절 관리항목
        names = {m.mgmt_item_seq: m.mgmt_name for m in s.scalars(select(AcMgmtItem))}
        assert sorted(names.values()) == sorted(["거래처", "금융기관지점", "계좌번호", "복리후생비세목", "여비교통비세목", "세금계산서번호", "만기일"])
        assert [names[a["10300"].mgmt1_seq], names[a["10300"].mgmt2_seq]] == ["금융기관지점", "계좌번호"]
        assert names[a["10800"].mgmt1_seq] == "거래처" and names[a["51100"].mgmt1_seq] == "복리후생비세목"
        vals = {v.value_name for v in s.scalars(select(AcMgmtItemValue))}
        assert vals == {"간식대", "경조사비", "국내출장", "해외출장"}
        assert _count(s, AcBankAccount) == 0  # 회사 계좌는 시연 seed(다음 단계)가 넣는다


def test_evidence_3_3(db):  # 3.3절 표
    with db() as s:
        rows = {code_name(e.evidence_cd): e for e in s.scalars(select(AcEvidence))}
        assert len(rows) == 7
        e = rows["전자세금계산서(일반과세)"]
        assert code_name(e.vat_kind) == "과세" and e.is_electronic and s.get(AcAccount, e.vat_acct_seq).acct_code == "13500"
        assert code_name(e.default_for_bill_kind) == "세금계산서(일반)"
        assert code_name(rows["신용카드"].vat_kind) == "과세" and not rows["신용카드"].is_electronic
        assert code_name(rows["영수증(불공제)"].vat_kind) == "불공제" and code_name(rows["증빙없음"].vat_kind) == "없음"
        assert rows["전자계산서(면세)"].vat_acct_seq is None


def test_slip_types_3_5(db):  # 3.5절 표: 20개(1차 9, 2차 11)
    with db() as s:
        t = {x.slip_type_name: x for x in s.scalars(select(AcSlipType))}
        assert len(t) == 20
        assert sum(1 for x in t.values() if x.use_yn) == 9  # 2차 유형은 사용여부를 끈다
        g = t["일반전표"]
        assert code_name(g.type_kind) == "일반관리" and code_name(g.journal_method) == "수기분개" and g.need_appr and not g.auto_approve
        assert not g.ctl_no_delete and not g.is_system
        assert t["프로젝트비용입력"].need_appr and t["프로젝트비용입력"].ctl_no_delete  # 결재연동은 일반전표와 프로젝트비용입력
        assert {n for n, x in t.items() if x.need_appr} == {"일반전표", "프로젝트비용입력"}
        m = t["구매매입정산처리"]
        assert code_name(m.type_kind) == "구매관리" and m.auto_approve and not m.ctl_no_delete  # 삭제 가능(통지)
        assert not t["외주정산처리"].ctl_no_delete
        assert t["세금계산서매출"].auto_approve and t["세금계산서매출"].ctl_no_delete and code_name(t["입금"].type_kind) == "영업관리"
        for name in ("기타입출고전표_자재", "프로젝트재료비대체", "프로젝트원가전표", "프로젝트매출원가전표"):
            x = t[name]
            assert code_name(x.journal_method) == "시스템분개" and x.is_close_slip and x.ctl_no_delete and not x.auto_approve
        assert {n for n, x in t.items() if x.is_close_slip} == {"기타입출고전표_자재", "프로젝트재료비대체", "프로젝트원가전표", "프로젝트매출원가전표",
                                                                  "재공대체전표", "제조원가재료비대체", "제조원가대체전표", "제품상품매출원가전표"}
        assert t["일반전표"].origin_program == "FrmWACSlip"
        # 02의 분개 표(7.9절)가 쓰는 유형 6종이 모두 있다
        assert {"프로젝트비용입력", "출고매출", "세금계산서청구", "세금계산서매출", "진행률매출", "입금"} <= set(t)


def test_auto_slip_acct_7_2(db):  # 7.2절 분개 표를 옮긴 행. 차변 금액원천 합 = 대변 금액원천 합(5.13절 규칙)
    with db() as s:
        types = {x.slip_type_seq: x.slip_type_name for x in s.scalars(select(AcSlipType))}
        by_type: dict[str, list] = {}
        for r in s.scalars(select(AcAutoSlipAcct).order_by(AcAutoSlipAcct.slip_type_seq, AcAutoSlipAcct.serl)):
            by_type.setdefault(types[r.slip_type_seq], []).append(r)
        assert set(by_type) == set(types.values()) - {"일반전표", "기초잔액"}  # 수기분개 둘만 없다
        for name, rows in by_type.items():
            assert check_auto_slip_balance(rows) == [], name
            for r in rows:
                assert r.amt_source in constants.AMT_SOURCES and r.acct_rule in constants.ACCT_RULES
                assert r.dr_cr in ("D", "C") and r.group_rule in constants.GROUP_RULES
                if r.acct_rule == "FIXED":
                    assert r.acct_seq is not None
                if r.acct_rule == "CONFIG":
                    assert r.cfg_kind in constants.CFG_KINDS
                if r.acct_rule == "ITEMASSET":
                    assert r.cfg_kind in constants.ITEM_ASSET_ACCTS
        acct = lambda r: s.get(AcAccount, r.acct_seq).acct_name if r.acct_seq else None  # noqa: E731
        tax = by_type["세금계산서매출"]  # 7.2 3번: 외상매출금 / 제품매출 + 부가세예수금
        assert [(r.dr_cr, r.amt_source) for r in tax] == [("D", "TOTAL"), ("C", "SUPPLY"), ("C", "VAT")]
        assert tax[0].cfg_kind == "RECV_ACCT" and tax[1].cfg_kind == "sales_acc" and acct(tax[2]) == "부가세예수금"
        assert tax[1].cost_item_source == "UNIT"  # 원가항목 = 행의 호기(없으면 프로젝트)
        pur = by_type["구매매입정산처리"]  # 2번
        assert pur[0].cfg_kind == "inv_acc" and acct(pur[1]) == "부가세대급금" and pur[2].cfg_kind == "PAY_ACCT"
        assert (by_type["입금"][0].acct_rule, by_type["입금"][1].cfg_kind) == ("RECVKIND", "RECV_ACCT")  # 4번
        cost = by_type["프로젝트원가전표"]  # 7번: 재공품 / 집합계정
        assert acct(cost[0]) == "재공품" and cost[1].acct_rule == "COSTITEM"
        ccost = by_type["프로젝트매출원가전표"]  # 8번
        assert acct(ccost[0]) == "제품매출원가" and acct(ccost[1]) == "재공품" and ccost[0].cost_item_source == "UNIT"
        assert by_type["프로젝트재료비대체"][0].cc_source == "PJTCC"  # 6번: CC = 프로젝트 활동센터
        svc = by_type["서비스매출"]  # 15번
        assert [acct(r) for r in svc] == [None, "용역매출", "부가세예수금"]


def test_balance_checker_rejects_unbalanced():  # 5.13절 규칙: 맞지 않는 구조는 저장되지 않는다
    ok = [{"dr_cr": "D", "amt_source": "TOTAL"}, {"dr_cr": "C", "amt_source": "SUPPLY"}, {"dr_cr": "C", "amt_source": "VAT"}]
    assert check_auto_slip_balance(ok) == []
    bad = [{"dr_cr": "D", "amt_source": "SUPPLY"}, {"dr_cr": "C", "amt_source": "TOTAL"}]
    assert check_auto_slip_balance(bad)  # 공급가액 ≠ 합계


def test_auto_slip_cfg_5_14(db):  # 회계단위마다 공통 설정 행
    with db() as s:
        units = s.scalars(select(DaAccUnit)).all()
        assert units
        for u in units:
            rows = s.scalars(select(AcAutoSlipCfg).where(AcAutoSlipCfg.acc_unit_seq == u.acc_unit_seq)).all()
            kinds = {}
            for r in rows:
                assert r.slip_type_seq is None
                kinds.setdefault(r.cfg_kind, []).append(r)
            assert set(kinds) == set(constants.CFG_KINDS)
            assert kinds["VAT_RATE"][0].cfg_value == "10" and kinds["SLIP_NO_GEN"][0].cfg_value == "예"
            name = lambda c: s.get(AcAccount, kinds[c][0].acct_seq).acct_name  # noqa: E731
            assert (name("RECV_ACCT"), name("PAY_ACCT"), name("ADVANCE_ACCT"), name("PROG_RECV_ACCT")) == ("외상매출금", "외상매입금", "선수금", "미수금")
            assert [s.get(AcAccount, r.acct_seq).acct_name for r in sorted(kinds["DEFAULT_COUNTER"], key=lambda r: r.cfg_seq)] == ["현금", "미지급금"]
            assert {s.get(AcAccount, r.acct_seq).acct_code for r in kinds["VAT_ACCT_RANGE"]} == {"13500", "25500"}
            exp = {s.get(AcAccount, r.acct_seq).acct_code for r in kinds["EXP_ACCT_RANGE"]}
            assert "51200" in exp and "82300" in exp and "59100" not in exp and "10100" not in exp


def test_item_asset_accounts_filled(db):  # 01 s200이 05 seed가 채운다고 비워 둔 처리계정
    with db() as s:
        a = {x.asset_name: x for x in s.scalars(select(DaItemAsset))}
        code_of = lambda seq: s.get(AcAccount, seq).acct_code if seq else None  # noqa: E731
        assert code_of(a["원자재"].inv_acc_seq) == "15300" and code_of(a["원자재"].material_acc_seq) == "50100"
        assert code_of(a["부자재"].inv_acc_seq) == "16200" and code_of(a["부자재"].material_acc_seq) == "50200"
        assert code_of(a["제품"].sales_acc_seq) == "40100" and code_of(a["제품"].cogs_acc_seq) == "45500"
        assert code_of(a["프로젝트제품"].sales_acc_seq) == "40100" and code_of(a["프로젝트제품"].inv_acc_seq) == "16900"


def test_menus_and_programs(db):  # 2절: 화면 23개(팝업 1개 포함) 중 회계 16개, 모두 1차
    with db() as s:
        progs = s.scalars(select(SyProgram).where(SyProgram.program_id.like("FrmWAC%"))).all()
        assert len(progs) == 16 and all(p.phase == 1 for p in progs)
        assert {p.program_name for p in progs} == {
            "계정과목등록", "관리항목등록", "증빙등록", "금융기관계좌등록", "전표유형등록", "자동전표계정설정", "자동전표환경설정",
            "전표입력", "전표입력(자동전표)", "전표조회", "전표승인", "업무마감", "회계월마감", "시산표조회",
            "거래처별채권채무잔액조회", "계정별원장조회"}
        kinds = {p.program_name: code_name(p.screen_kind) for p in progs}
        assert kinds["전표입력(자동전표)"] == "팝업" and kinds["전표승인"] == "처리" and kinds["시산표조회"] == "조회"
        assert kinds["업무마감"] == "처리" and kinds["회계월마감"] == "처리" and kinds["계정과목등록"] == "입력"
        assert all(p.route == f"/ac/{p.program_id}" and p.api_prefix == f"/api/v1/ac/{p.program_id}" for p in progs)
        menus = {m.proc_menu_name: m for m in s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_id.in_(["ACB-001", "ACS-001", "ACR-001", "ACC-001"])))}
        assert set(menus) == {"[회계] 기본정보", "[회계] 전표", "[회계] 채권채무결제", "[결산] 회계결산"}  # 2절 프로세스 메뉴 이름
        assert {code_name(m.main_menu) for m in menus.values()} == {"회계"}
        items = {n: s.scalars(select(SyProcMenuItem).where(SyProcMenuItem.proc_menu_seq == m.proc_menu_seq).order_by(SyProcMenuItem.serl)).all()
                 for n, m in menus.items()}
        assert [i.disp_name for i in items["[회계] 기본정보"]][:2] == ["계정과목등록", "관리항목등록"] and len(items["[회계] 기본정보"]) == 7
        assert len(items["[회계] 전표"]) == 4 and [i.show_in_menu for i in items["[회계] 전표"]] == [True, False, True, True]  # 팝업은 메뉴에 안 보인다
        assert len(items["[결산] 회계결산"]) == 3 and len(items["[회계] 채권채무결제"]) == 2


def test_numbering_and_env(db):
    with db() as s:
        # 전표번호·회계전표번호 규칙은 01이 이미 가졌다(4.6절). 05가 더하는 규칙은 영업의 둘뿐이다
        assert {r.rule_cd for r in s.scalars(select(SyExtKeyRule).where(SyExtKeyRule.rule_cd.in_(["AC_SLIP", "AC_SLIP_APPR"])))} == {"AC_SLIP", "AC_SLIP_APPR"}
        env = s.scalars(select(SyEnv).where(SyEnv.env_key == "AC_SUPER_EDIT")).one()
        assert env.env_value == "1" and env.value_type == "check" and env.owner_doc == "05"


def test_actions_linked_and_appr_programs(db):  # 3.7절 `AC.` Action을 화면에 잇는다, 9절 문서 종류 Slip의 화면
    with db() as s:
        link = {a.action_cd: s.get(SyProgram, a.program_seq).program_id for a in s.scalars(select(SyAction).where(SyAction.action_cd.like("AC.%")))}
        assert link == {"AC.SLIP.APPROVE": "FrmWACSlipApprove", "AC.BIZCLOSE": "FrmWACBizClose", "AC.MONTHCLOSE": "FrmWACMonthClose",
                        "AC.SUPERCLOSE": "FrmWACMonthClose", "AC.SUPERUSER": "FrmWACSlip"}
        cfg = s.scalars(select(SyApprDocCfg).where(SyApprDocCfg.doc_kind_cd == "Slip")).one()
        assert cfg.confirm_name == "전표승인" and cfg.doc_kind_name == "회계전표"
        progs = s.scalars(select(SyApprDocProg).where(SyApprDocProg.doc_kind_seq == cfg.doc_kind_seq).order_by(SyApprDocProg.serl)).all()
        assert [(s.get(SyProgram, p.program_seq).program_id, p.seq_ctrl_name, p.no_ctrl_name, p.head_table) for p in progs] == [
            ("FrmWACSlip", "slip_seq", "slip_no", "ac_slip"), ("FrmWACSlipAuto", "slip_seq", "slip_no", "ac_slip")]


def _perm(s, group, menu_id):
    g = s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == group)).one()
    m = s.scalars(select(SyProcMenu).where(SyProcMenu.proc_menu_id == menu_id)).one()
    if s.get(SyGroupMenuAuth, (g.group_seq, m.proc_menu_seq)) is None:
        return None
    d = s.get(SyGroupDetailAuth, (g.group_seq, m.proc_menu_seq))
    return "RW" if d.can_rw else ("R" if d.can_read else None)


def test_group_permissions_8(db):  # 8절 표 (그룹 이름은 01의 이름으로: 영업 → 영업/수출, 구매 → 구매/수입)
    with db() as s:
        expect = {
            "ACB-001": {"회계": "RW", "원가": "R", "구매/수입": None, "영업/수출": None},
            "ACS-001": {"회계": "RW", "원가": "R", "구매/수입": "R", "영업/수출": "R", "생산": None},
            "ACC-001": {"회계": "RW", "원가": "R", "영업/수출": None},
            "ACR-001": {"회계": "R", "영업/수출": "R", "구매/수입": "R", "원가": None},
        }
        for menu, groups in expect.items():
            for g, lv in groups.items():
                assert _perm(s, g, menu) == lv, (menu, g)
        # 업무마감만 원가 읽고쓰기(예외 권한)
        ex = s.scalars(select(SyGroupProgExcept)).all()
        biz = s.scalars(select(SyProgram).where(SyProgram.program_id == "FrmWACBizClose")).one()
        cost = s.scalars(select(SyUserGroup).where(SyUserGroup.group_name == "원가")).one()
        e = s.get(SyGroupProgExcept, (cost.group_seq, biz.program_seq))
        assert e.can_rw and e.can_read and len(ex) >= 1
        # 월마감·시산표에는 읽기만 (예외 없음)
        month = s.scalars(select(SyProgram).where(SyProgram.program_id == "FrmWACMonthClose")).one()
        assert s.get(SyGroupProgExcept, (cost.group_seq, month.program_seq)) is None
