# 05 영업회계(ac·sl)가 다른 모듈에 바라는 처리

주 세션이 제공 모듈의 `services.py`와 이 표를 대조한다. "설계서 절"은 `docs/설계/10-ERP/05-영업회계.md`의 절이다.
`ac/`와 `sl/`는 한 설계서를 나눠 가진 두 폴더라 이 표 하나로 둘을 적었다(표의 "부르는 곳"에 어느 쪽인지 적었다).
05 안에서 `sl`이 `ac`를 부르는 것은 맨 아래 표에 따로 적었다.

## 1. 05가 부르는 다른 모듈의 처리

| # | 부르는 곳 (설계서 절, 폴더) | 제공 모듈 | 처리 이름 | 넘기는 것 | 받는 것 | 차수 |
|---|---|---|---|---|---|---|
| 1 | 5.19 ② [마감]·[마감취소] 물류(수불)마감 행 (ac) | 04 `lg/` | 수불마감 처리 (04 7.10절) | 회계단위, 마감연월, 동작(마감·취소) | 성공·실패, 점검결과 건수와 내역(MES 수신 오류·보류, 입고대기 실적, 미확정 재고실사, 미검사 검사의뢰, 출고요청 미출고). 이미 마감된 달이면 통과 | 1차 |
| 2 | 5.19 ② 물류(수불)마감 행의 상태 보기, 7.5 (ac) | 04 `lg/` | `lg_close`(사업단위 × 연월 × 자재·제상품) **읽기** | 회계단위 → 그 회계단위의 모든 사업단위 | 마감 여부. **끝** — `ac.services.get_close_status`의 `biz["LOGISTICS"]`가 `lg_close`를 읽는다("연결 상태" 2번) | 1차 |
| 3 | 5.19 ⑤ 생산실적마감 취소 (ac) | 01 `ifm`(공용 `plant_common.integration.outbox`) | `release_hold(사유)` | 사유 `생산실적마감 YYYYMM` | 풀린 건수. 01 7.10절이 이미 제공 | 1차 |
| 4 | 5.19 ④ 업무마감 취소, 5.20 ③ 회계SuperUser 월마감, 5.20 시트 `원가마감여부` (ac) | 06 `co/` | 원가 마감 상태 조회 (06 4절 표) | 회계단위 또는 사업단위, 연월 | 결산 실행 상태(`co_close_run.status`)와 프로젝트 제조원가마감 여부(`co_close`) | 1차 |
| 5 | 7.1 "원가항목", 7.3 원가항목이 프로젝트·호기일 때 코스트센터를 프로젝트 활동센터로 맞춤, 자동전표계정설정 `cc_source = PJTCC` (ac) | 06 `co/` | 코스트센터 찾기 처리 (06 4절) | 원천 종류 `프로젝트`, `pjt_seq` | `cc_seq`와 사용 여부(없으면 빈 값) | 1차 |
| 6 | 자동전표계정설정 `cc_source = USEDEPT` (기타입출고전표_자재의 사용부서) (ac) | 06 `co/` | 코스트센터 찾기 처리 | 원천 종류 `부서`, `dept_seq` | `cc_seq` | 1차 |
| 7 | 7.1 "원가항목: 호기가 확정된 프로젝트의 호기인가", 7.3 `pjt_seq` 채우기 (ac) | 02 `pj/` | 프로젝트·호기 유효성 검사 (02 9절 표) | `pjt_seq`, `unit_seq` | 확정 상태·호기 소속·프로젝트마감 여부. 호기 → 프로젝트 `pjt_seq`도 필요(`pj_unit.pjt_seq` 읽기) | 1차 |
| 8 | 4.4절 2번, 삭제 가능 유형(구매매입정산처리·외주정산처리)을 전표입력에서 지울 때 (ac) | 03 `pu/`·`os/` | 전표 삭제 통지 (03 4.3절 "전표 삭제 통지 → slip_seq 비움") | 원천 키(`pu_settle`/`os_settle` 키), 전표 키 | 원천이 `slip_seq`·`slip_no`를 비웠는지(참·거짓). **형식**: 03이 `ac.services.register_slip_origin("PUSETTLE", on_deleted=fn)`(외주는 `"OSSETTLE"`)로 등록한다. `fn(s, origin_seq, slip_seq) -> bool`. **등록됨**(아래 "연결 상태" 8번) | 1차(구매), 2차(외주) |
| 9 | 7.4 결재 본문 `pjt_pm_emp_no` (ac, 다음 단계) | 02 `pj/` | `pj_project.pm_emp_seq` **읽기** | 행의 `pjt_seq` | PM 사원 → 사번 | 1차 |
| 10 | 5.4 규칙 ① ② 납품일·하자보증종료일 (sl) | 02 `pj/` | `sl_pjt_invoice`(출고일), `pj_project.warranty_months`, `pj_unit` **읽기** | `pjt_seq`, `unit_seq` | 출고일, 보증기간(개월) | 2차 |
| 11 | 5.6 규칙 ① 무상 부품 → [기타출고입력] Jump, 출고번호 회신 (sl) | 04 `lg/` | 기타출고(`lg_etc_inout`)의 화면 Jump 입구와 출고번호 | 접수번호(원천번호), 프로젝트·호기, 부품 행, 기타출고구분 `A/S무상출고`·`A/S유상출고` | `out_no`, `out_seq`, `out_serl`. 04 문서에 호출 처리 이름이 없다(아래 "어긋난 곳" 3) | 2차 |
| 12 | 5.1 규칙 ② 유사프로젝트원가가져오기, 7.7 (sl) | 06 `co/` | `co_pjt_budget_actual`의 원가 단계 누계 **읽기** | 참조 프로젝트 `pjt_seq`들, 예산과목 | 예산과목별 누계 | 2차 |
| 13 | 5.1 규칙 ④ 견적품목 → 계약품목, 호기표시 → 호기 (sl) | 02 `pj/` | 프로젝트입력 Jump의 `init` 받는 쪽 | 견적 키 | 02 화면이 견적을 읽는다. 05는 `sl_estimate`·`sl_estimate_row`를 읽기 쪽으로 열어 둔다 | 2차 |
| 14 | 5.19 점검 (ac, 다음 단계) | 02·03·04 | 아래 "읽는 테이블" | — | 건수와 내역 | 1차 |
| 15 | 7.4 승인 검사 (ac, 다음 단계) | 01 `da/` | `da_cust.trade_status`(1104) **읽기** | `cust_seq` | 거래중 여부 | 1차 |
| 16 | 4.3·7.4 결재 연동 (ac, 다음 단계) | 01 `sy/` | `appr.assert_editable`, `appr.submit`, `@appr_*` 장식자 | 문서 종류 `Slip`, `slip_seq` | 01이 이미 제공 | 1차 |

### 읽는 테이블 (업무마감 점검 5.19, 조회 화면; 읽기만)

| 업무 | 읽는 곳 | 보는 것 |
|---|---|---|
| 구매/외주마감 | 03 `pu_in`·`pu_in_row`(정산 여부), 03 `pu_settle`(전표 여부), 03 `os_settle`(2차) | 입고됐는데 정산 전표가 없는 입고·외주정산 대상 |
| 영업매출마감 | 02 `sl_pjt_invoice`(출고), `sl_pjt_tax_bill`, `sl_pjt_receipt`, `sl_pjt_progress_sales`(`slip_seq`) | 출고됐는데 매출 전표가 없는 거래명세서, 전표 없는 세금계산서·입금 |
| 생산실적마감 | 04 `pd_*` 작업실적·생산입고 대기, 01 `if_inbox`(MES 수신 오류) | MES에서 받았는데 반영 오류인 실적, 생산입고 대기 |
| 물류(수불)마감 | 04 `lg_close`, `lg_*` 미확정 수불 | 마감연월의 미확정 수불 |
| 회계비용전표마감 | 05 자기 `ac_slip`·`ac_slip_row` | 마감연월 회계일의 미승인 비용 전표 |
| 조회 화면 | 02 `pj_project`, `pj_unit`, 06 `co_cost_center`, 01 `da_*`, `hr_emp` | 이름·번호 표시 |

테이블·칸 이름은 02~06 `models.py`가 생겨 맞출 수 있다. 읽는 화면(업무마감 점검·조회)은 화면 단계에서 만든다. 지금 읽는 것은 물류(수불)마감(`lg_close`)뿐이다.

### 연결 상태 (2026-12-09, 제공 모듈의 `services.py`를 읽은 결과)

| # | 제공 처리 | 상태 |
|---|---|---|
| 1 | 04 `lg.services.close_ledger`·`reopen_ledger`·`ledger_close_check` | 있음. 서명만, 본문은 04의 `PENDING`. 05 업무마감 화면 단계에서 부른다 |
| 2 | 04 `lg_close` 읽기 | **끝** — `ac.services.get_close_status`의 `biz["LOGISTICS"]`는 04 `lg.services.is_ledger_closed`로 채운다. 회계단위의 **사용 중인 사업단위 전부**가 그 달에 **자재·제상품 둘 다** 마감돼야 `True`, 행이 없으면 `False`(`None`은 더 이상 돌려주지 않는다) |
| 3 | 01 `release_hold` | 있음(구현) |
| 4 | 06 `co.services.cost_close_status`·`is_cost_closed` | 있음(구현) |
| 5·6 | 06 `co.services.find_cost_center` | 있음(구현). 반환은 `{cc_seq, use_yn}` 또는 `None` |
| 7 | 02 `pj.services.validate_project_ref`·`current_project`(+`pj_unit.pjt_seq` 읽기) | 있음(구현) |
| 8 | 03 `register_slip_origin("PUSETTLE"·"OSSETTLE", on_deleted=…)` | **등록됨** — `pu/codehelps/links.py`·`os/codehelps/links.py`. 03 함수(`receive_slip_deleted(s, src_kind, src_seq, slip_seq)`)를 원천 종류를 고정한 얇은 겹으로 감싸 05의 `fn(s, origin_seq, slip_seq) -> bool` 모양에 맞췄다 |
| 9~13 | 02 `pj_project`·`pj_unit` 읽기, 04 기타출고 Jump, 06 `co_pjt_budget_actual`, 02 프로젝트입력 Jump `init` | 읽기·Jump는 화면 단계. 11(기타출고 Jump의 출고번호 회신)·13은 아래 4절 3번처럼 정해지지 않았다 |
| 14~16 | 02·03·04 읽기, 01 `da_cust.trade_status`, 01 결재 연동 | 읽기는 화면 단계. 결재 연동 본문은 05 `approvals/` 단계 |

## 2. 05 안에서 sl이 ac를 부르는 것

| 부르는 곳 | 처리 | 넘기는 것 | 받는 것 |
|---|---|---|---|
| sl 5.6 [매출전표처리] | `ac.services.create_auto_slip`(전표유형 `서비스매출`, 원천 `SLSERVICE`) | 회계단위·회계일·행(공급가액=`sales_amt`, 부가세=`sales_vat`, 거래처, 프로젝트) | `slip_seq`·`slip_no`. 자동분개라 `preview=True`로 창을 띄운다 |
| sl 5.6 [전표취소] | `ac.services.delete_auto_slip` | `slip_seq`, 원천 `SLSERVICE`·`service_seq` | 성공·실패와 사유 |
| 자동분개 창에서 저장 | `register_slip_origin("SLSERVICE", on_posted)` — **지금 등록해 두었다**(`sl/codehelps/register.py`) | — | 접수의 `slip_seq`·`slip_no`가 채워진다 |

## 3. 05가 내주는 처리 — 부르는 쪽이 기대한 것 (`ac/services.py`)

| 처리 | 함수 | 부르는 쪽 | 비고 |
|---|---|---|---|
| 자동전표 만들기 | `create_auto_slip(s, AutoSlipRequest, draft=None, preview=False, user_seq=None) -> AutoSlipResult` | 02 S31·S43·S45·S47·S48·S50, 03 정산·외주정산, 04 용역비, 06 결산 | `origin_kind`는 `constants.ORIGIN_KINDS`(02 `SLINV`·`SLTAXBILL`·`SLRECEIPT`·`SLPROGSAL`·`PJCOST`, 03 `PUSETTLE`·`OSSETTLE`, 04 `PDOSWORK`, 06 `COCLOSE`). 다른 값을 쓰려면 알려 주면 된다 |
| 자동전표 지우기 | `delete_auto_slip(s, slip_seq, origin_kind=, origin_seq=, notify_origin=False, user_seq=) -> SlipDeleteResult` | 02·04 [전표취소], 06 결산처리취소 | 업무 규칙 거절은 예외가 아니라 `ok=False` + `reason` |
| 전표 승인 / 승인취소 | `approve_slip`, `cancel_slip_approval` | 06 결산처리(자동승인 끈 결산 전표) | 9절 표에 없으나 3.5절이 06에 요구 |
| 마감 상태 조회 | `get_close_status(s, on_date=, acc_unit_seq= 또는 biz_unit_seq=)`, `assert_open(s, on_date, kind, ...)` | 02·03·04·06 저장 전 검사 | `kind` = `PURCHASE`·`SALES`·`PRODUCTION`·`ACCEXP`·`SLIP_INPUT`·`SLIP_APPROVE`·`SUPER`. 물류는 04 자기 `lg_close` |
| 거래처 잔액 조회 | `get_cust_balance(s, cust_seq=, as_of=, ...)` | 02 [여신조회] | 승인 전표만. 계정별 잔액 |
| 계정 찾기 도우미 | `find_account(s, "93000")`, `get_cfg_acct(s, acc_unit_seq, "RECV_ACCT")` | 06(대체계정 기본 잡손실) | |
| 원천 등록 | `register_slip_origin(origin_kind, on_posted=, on_deleted=)` | 02·03·04·06 | 자동분개 창 저장 뒤 원천 문서에 `slip_seq`·`slip_no`를 남기게 한다 |
| 견적 수주 처리 | `sl.services.mark_estimate_ordered(s, estimate_seq, pjt_seq)` | 02 프로젝트입력 처음 저장 | 02 설계서에 이 호출이 없다(아래 2) |

## 4. 설계서끼리 어긋나거나 빠진 곳

1. **전표 삭제 통지**: 05 9절 "05가 내주는 처리" 표에 "전표 삭제 통지 받기"가 들어 있으나 실제로는 05가 원천 모듈을 **부르는** 처리다. 03 설계서는 이름만 적고(`4.3절`, 개요 `전표 삭제 통지 → slip_seq 비움`) 인자를 적지 않았다. 등록형(`register_slip_origin(..., on_deleted)`)으로 정했다. 03이 정산 키로 이 등록을 해야 한다.
2. **견적 수주 갱신**: 05 5.1 규칙 ④ "프로젝트가 처음 저장되면 견적의 `pjt_seq`와 상태 수주가 채워진다"를 누가 하는지 02 설계서(`estimate_seq` 칸 설명뿐)가 적지 않았다. 05가 `mark_estimate_ordered`를 내주고 02가 프로젝트 첫 저장에서 부르는 것으로 정했다(2차).
3. **서비스처리 ↔ 04 기타출고**: 05 5.6은 Jump [기타출고입력]으로 04 기타출고를 만들고 "출고번호를 돌려받는다"고 하고, 04는 "05 서비스처리의 Jump 포함", "서비스처리 → 기타출고와 출고번호 회신"만 적었다. 출고번호를 어떻게 돌려주는지(저장 때 04가 05 쪽을 부르는지, 05가 04를 조회하는지)와 처리 이름이 없다(2차).
4. **업무마감 점검 분류**: 04 7.10은 수불마감 점검에 "MES 수신 오류·`보류` 건, 입고대기 실적"(마감을 막음)과 "미확정 재고실사, 미검사 검사의뢰, 출고요청 미출고"(경고)를 넣었다. 05 5.19 점검은 생산실적마감에 "MES 수신 오류, 생산입고 대기", 물류(수불)마감에 "미확정 수불(이동 중, 출고요청 중)"을 두고 "점검결과가 0건이어야 마감"이라 했다. 어느 마감 행에 어떤 점검이 속하고 어떤 것이 경고인지 맞추어야 한다.
5. **관리항목 `거래처`**: 05 3.2절 표는 거래처를 관리항목(값의 원천 `da_cust`)으로 올렸으나 같은 절 아래 문단은 "거래처·프로젝트·호기·코스트센터는 관리항목으로 두지 않고 전표 행의 고정 열"이라 한다. seed는 둘 다 따랐다(거래처 관리항목을 만들어 외상매출금 등에 관리항목1로 달고 필수는 끔, 필수 여부는 `need_cust`가 맡음).
6. **대분류 번호가 빠진 코드값 칸**: 6절이 `varchar(7)` 코드값으로 적은 `acct_class`(계정대분류), `cost_acct_kind`(원가관리계정유형), `vat_kind`(부가세구분), `deposit_kind`(예금종류), `io_use`(입출금용도), `row_kind`·`item_kind`(견적), `hist_kind`·서비스 `status`는 3.4절 표에 대분류가 없다. 01이 05에 배정한 3001~3008(회계)·4001~4006(영업) 뒤에 3009~3013, 4007~4010을 더했다. 내외구분(`local_kind`)은 새로 만들지 않고 01의 `1103` 국내외구분(국내·해외)을 쓴다(02 프로젝트의 내외구분 칸이 무슨 코드인지 02 설계서도 정하지 않았다). 02·03·06이 같은 칸을 쓰려면 이 번호를 따라야 한다.
7. **그룹 이름**: 05 8절은 `영업`·`구매`·`원가`, 01 3.3절은 `영업/수출`·`구매/수입`이고 `원가` 그룹은 01이 만들지 않았다(06 8절은 `원가`, `경영진`도 쓴다). 05 seed는 `영업/수출`·`구매/수입`을 쓰고 `원가`가 없으면 만든다(`s690_ac_groups.py`). 06 seed가 `원가`를 만든다면 있는지 보고 만들어야 한다.
8. **자동승인 유형의 [전표취소]**: 4.4절은 "승인된 전표는 먼저 승인취소해야 지울 수 있다"이고 3.5절은 02의 전표 대부분(세금계산서매출·입금·출고매출 등)을 자동승인으로 두었다. 그대로면 [전표취소] 전에 회계가 승인취소를 해야 한다. 설계서대로 `delete_auto_slip`은 승인된 전표를 `ok=False("승인됨")`으로 돌려준다. 업무 화면에서 한 번에 취소하게 하려면 설계서를 고쳐야 한다.
9. **화면 이름 `[영업] 서비스관리`**: 개요 2.2절은 폴더를 `[영업] 서비스관리`, 05 2절은 `[영업] 서비스관리(B2B)`로 적었다. 05의 이름을 썼다.
10. **전표유형 통제 체크 세 개**: 5.12절 시트에 `계정금액 변경불가`·`회계일 변경불가`·`전표에서 변경불가`가 있으나 3.5절 표는 값을 주지 않았다. 분개방법으로 정했다(수기분개: 모두 끔 / 자동분개: 계정금액·회계일 변경불가 / 시스템분개: 거기에 전표에서 변경불가).
11. **기타입출고전표_자재의 기타입고**: 7.2절 5번 분개는 출고(처리계정 차변 / 원재료·부재료 대변)만 적었다. 같은 유형이 기타입고도 만들면 차대가 반대인데 설계서에 없다. seed는 출고 쪽만 넣었다.

## 5. 02·03·04·06이 05 seed 뒤에 채울 것 (2026-12-09 모두 채움)

- 전표유형의 `origin_program`(원천 화면 ID): 05는 `일반전표`·`기초잔액`(`FrmWACSlip`)과 `서비스매출`(`FrmWSLServiceProc`)만 채웠다. 나머지 전표유형은 그 화면을 만드는 모듈이 자기 seed(ORDER 620보다 뒤)에서 `ac_slip_type.origin_program`을 채운다. **채움**: 공용 도우미 `ac/origin.py`의 `set_origin_programs`(전표유형·프로그램이 없으면 `RuntimeError`)를 각 모듈 파일이 부른다 — 02 `pj/seed/s625_pj_slip_origin.py`, 03 `pu/seed/s633_…`(구매매입정산처리 → `FrmWPUPjtSettle`)·`os/seed/s645_…`(외주정산처리 → `FrmWOSSettle`), 04 `pd/seed/s655_…`(외주용역비전표처리 → `FrmWPDOsSlip`), 06 `co/seed/s635_…`. 06의 여덟 칸은 05 표의 "결산 단계" 표현을 06 화면에 이렇게 맞췄다: 기타입출고전표_자재 → `FrmWCOPjtClose`(프로젝트제조결산처리 5.10절), 프로젝트재료비대체·프로젝트원가전표·프로젝트매출원가전표 → `FrmWCOCloseSlip`(5.14절), 재공대체전표 → `FrmWCOWipTransfer`, 제조원가재료비대체·제조원가대체전표·제품상품매출원가전표 → `FrmWCOMfgClose`(2차 화면).
  - 02: 프로젝트비용입력, 출고매출, 세금계산서청구, 세금계산서매출, 진행률매출, 입금
  - 03: 구매매입정산처리, 외주정산처리
  - 04: 외주용역비전표처리
  - 06: 기타입출고전표_자재, 프로젝트재료비대체, 프로젝트원가전표, 프로젝트매출원가전표, 재공대체전표, 제조원가재료비대체, 제조원가대체전표, 제품상품매출원가전표
- 2차 전표유형 11개는 `use_yn = 0`으로 넣었다. 그 화면을 만들 때 켠다.
- 입금구분(`3005`) `받을어음`의 계정과목: 3.1절 표에 받을어음 계정이 없어 비워 두었다(2차).
- 기본 증빙(3006 추가 열), 입금구분 계정(3005 추가 열)은 `account`·`code` 형식으로 채웠다.

## 6. 회계 기본정보 화면 7개에서 정한 것 (2026-12-09, `screens/FrmWACAccount` 등, `master_services.py`)

- 계정과목등록의 조회조건 `회계단위`는 설계서 그대로 두었으나 `ac_account`에 회계단위 칸이 없어 거르지 않는다.
- 핵심 속성 잠금: 전표·06 원가계정(`co_cost_acct`·`co_profit_struct_row`·`co_acct_scope`)·02 예산구조·02 비용항목이 가리키는 계정은 계정대분류·잔액방향·비용구분·원가관리계정유형을 바꿀 수 없고, 전표가 쓴 계정은 관리항목1도 바꿀 수 없다. 이 잠금은 06·02가 계정을 가리키는 칸을 늘리면 `master_services.account_core_lock`에 더해야 한다.
- 06 `명칭이 변경된 원가계정과목`(`name_changed`)은 05가 켜지 않는다. 06이 `ac_account.acct_name`과 `co_cost_acct.cost_acct_name`을 비교해 정한다.
- 증빙등록은 `3007` 소분류와 `ac_evidence`를 한 행으로 저장한다(새 증빙 = `3007NNN` 소분류 + 속성). 증빙 이름을 바꾸면 `code("3007", 이름)`으로 찾는 코드가 있으면 깨진다(지금은 seed·테스트뿐).
- 자동전표계정설정에 `설정구분(cfg_kind)` 열을 두었다(6.12절의 칸, 5.13절 표에는 없음). 계정결정방식이 환경설정 계정이면 `CFG_RULE_KINDS`, 품목자산분류 처리계정이면 `ITEM_ASSET_ACCTS`의 키.
- 전표유형: 시스템 유형(`is_system`)은 이름만 바꿀 수 있다. 사용 중지로 둔 2차 시스템 유형을 켜는 일은 이 화면이 아니라 그 유형의 원천 모듈 seed가 한다.

## 7. 마감·조회 화면 5개에서 정한 것 (2026-12-09, `close_services.py`·`report_services.py`, `screens/FrmWACBizClose` 등)

- **업무마감 점검 분류**(4절 4번의 선택): 05 5.19절 표를 따른다. 생산실적마감 = 실적·공수·입고대상·자재투입(IF-MES-03~06) 수신 오류 + 생산입고 대기 실적, 물류(수불)마감 = 04 `ledger_close_check`가 돌려주는 여섯 항목을 이름·차단/경고·건수·내역 그대로(자재·제상품 두 구분의 결과를 이름별로 합쳐 큰 쪽). 그래서 IF-MES-03~06의 수신 오류는 두 행에 함께 보일 수 있다. 점검결과(`check_cnt`)는 차단 항목 건수의 합이고 경고는 마감을 막지 않는다.
- 구매/외주마감 점검의 읽는 테이블: `pu_in`·`pu_in_row.settle_status`(미정산), `pu_settle.slip_seq`(취소된 정산 제외), `os_settle.slip_seq`. 영업매출마감: `sl_pjt_invoice`(`is_shipped`=참, `slip_seq` 없음), `sl_pjt_tax_bill`, `sl_pjt_receipt`, `sl_pjt_progress_sales`(`is_processed`, `slip_seq` 없음). 날짜는 문서일(입고일·정산 회계일·거래명세서일·세금계산서일·입금일·매출계상월)이 마감연월에 드는 것.
- 05 5.19절 ④의 "원가 결산이 시작됨"은 06 `cost_close_status`의 실행 상태가 `미실행`이 아니거나 제조원가마감이 끝난 것으로 읽는다. 06이 "원가계산시작처리"의 상태를 따로 내주면 그것으로 바꾼다.
- 점검내역 Jump의 정의상 target은 `FrmWACSlipList`(권한 판정용)이고 실제로 여는 화면은 응답의 `program_id`다. 열린 화면이 자기 권한을 다시 본다.
- **회계월마감 [마감처리]·[마감취소]**는 Action 파라미터 `마감단계`(전표입력·전표승인·회계SuperUser)를 받는다. 회계SuperUser 단계는 `AC.SUPERCLOSE`를 서버가 따로 본다(버튼의 `action_cd`는 `AC.MONTHCLOSE`). 회계연도는 1~12월이다.
- 거래처별채권채무잔액조회의 조회조건은 `as_of`(기준일)·`cust_seq`·`acc_unit_seq`(필수 아님: 02 [여신조회]가 `cust_seq`만 보낸다)·`bal_kind`(채권 `AR`·채무 `AP`·전체)·`acct_seq`·`only_open`·`pjt_seq`. **02가 기준일(거래명세서일)을 `as_of`로 같이 보내려면** 02 `FrmWPJInvoice`의 [여신조회] Jump 응답 cond에 `as_of`를 더하면 된다(지금은 `cust_seq`만 보내고 기준일은 오늘).
- 시산표조회·계정별원장조회의 승인구분 값은 `Y`(승인만, 기본)·`ALL`(전체). 시산표 Jump의 조회조건은 `ym_from`·`ym_to`(연월)이고 원장은 `acct_date_from`·`acct_date_to`다.
