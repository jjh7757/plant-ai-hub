# 구매·외주(03)가 다른 모듈에서 부르는 처리

구매(`pu`)와 외주(`os`) 두 폴더가 같이 쓰는 목록이다. "제공 모듈"의 `services.py`와 대조한다. 02·04·05·06의 열은 2026-12-09 현재 그 모듈의 `services.py`를 **읽어서** 적었다.

**2026-12-09 연결 단계**: 등록형 연결(02의 재료자원 진행수량, 05의 전표 삭제 통지)을 `pu/codehelps/links.py`·`os/codehelps/links.py`에서 이었고 전표유형의
원천 화면 두 칸을 `pu/seed/s633_…`·`os/seed/s645_…`가 채웠다. 아래 표의 "부르기"(`pu/services.py`·`screens/`가 다른 모듈의 처리를 부르는 자리)는
화면 단계에서 건다. 단위 칸(`pu_unit`·`unit_code`·`price_unit`)은 01 `da_unit.unit_seq`(int)다(2026-12-09 통일, 아래 3절 1번).

범례: 절 = ERP 03 설계서의 절. 대조 = 제공 모듈의 현재 상태와 맞는지.

## 1. 다른 모듈의 처리 (부르기)

| 부르는 곳(절) | 제공 모듈 | 처리 이름 | 넘기는 것 | 받는 것 | 대조 |
|---|---|---|---|---|---|
| 5.3·5.4·5.21·7.1 구매요청·외주계약요청 저장·삭제·수량 변경·중단 | 02 `pj/services.py` | 재료자원 진행수량 갱신 `refresh_bom_progress` | `pjt_seq`, `serl`(= `pj_bom.serl`). 같은 트랜잭션, 부르기 전에 flush | `PjBom` | 02에 있음. 02는 03이 등록한 조회(아래 2절)로 다시 센다 |
| 1.6·7.2 프로젝트를 고르는 칸과 프로젝트 행 저장(요청·품의·발주·납품·입고·정산) | 02 `pj/services.py` | 프로젝트·호기 유효성 검사 `validate_project_ref` | `pjt_seq`, `unit_seq`, `user`, `new_input`(새 문서면 참, 진행 중 건의 다음 단계면 거짓), `check_close`·`ref_date`(입고·입고정산·외주정산만 켠다) | 현재 차수 `PjProject`. 오류 `NotFound`·`Conflict`·`Invalid`·`Forbidden` | 02에 있음 |
| 5.13·5.15·5.27·7.4 프로젝트마감 확인(입고·입고정산·외주정산) | 02 `pj/services.py` | `is_period_closed` (또는 위 검사의 `check_close`) | `biz_unit_seq`, 날짜 | 참/거짓 | 02에 있음. 프로젝트 행이 없는 문서는 부르지 않는다 |
| 7.8 예산 통제(옵션) | 02 `pj/services.py` | 실행예산 확정 금액 조회 `confirmed_budget_amounts` | `pjt_seq` | `{rows: {budget_acct_seq: 예산신청금액}, …}` 또는 `None`(확정 없음) | 02에 있음. 설계서는 "프로젝트 × 예산과목"으로 적었고 02는 프로젝트 한 번에 예산과목 전체를 준다 — 모양만 다르다 |
| 5.8 진행조회, 5.4·5.3 재료자원변경 열 | 02 | 읽기: `pj_bom`(행, `progress_qty`, 확인필요·변경내역), `pj_unit`, `pj_project`, `pj_mat_out_req_row`, `pj_mat_out_row` | — | — | 테이블 읽기만 |
| 5.5 결재 본문의 프로젝트 책임자 사번 | 02 | 읽기: `pj_project.pm_emp_seq` → 사번 | — | — | 테이블 읽기만 |
| 5.11 미검사 납품 저장 | 04 `qc` | 검사의뢰 생성 처리(04 6.5절) | 검사종류 `수입검사`, `src_kind = 'PUDELV'`, `src_seq`·`src_serl`(납품 행), 품목, 수량, `lot_seq`, 프로젝트·호기 | `insp_req_seq`. 같은 원천 키가 있으면 고쳐서 돌려주고 검사가 시작됐으면 막는다 | 04 `qc.services.create_insp_req`에 있음(서명 일치, 본문은 `PENDING`). 부르는 자리는 화면 단계 |
| 5.11 Lot 관리 품목 납품 저장 | 04 `lg` | Lot 등록 처리(04 6.6절) | 품목, LotNo, 용해번호, 자재성적서번호, 제조사, 공급처(= 구매거래처), `src_kind = 'PUDELV'`, `src_seq`, `src_serl` | `lot_seq` | 04 `lg.services.register_lot`에 있음(서명 일치, `PENDING`) |
| 5.13 입고 저장·수정 | 04 `lg` | 수불 기록 처리(04 6.6절) | 원천 `PUIN`(`in_seq`, `serl`), 입출고종류 구매입고, 일자, 창고, 품목, `lot_seq`, 프로젝트·호기·WBS, 수량, 입고 원화단가, 거래처, 부서 | 없음. 마감된 달 등은 오류 | 04 `lg.services.record_ledger`에 있음(서명 일치, `PENDING`) |
| 5.13 입고 삭제, 7.6 | 04 `lg` | 수불 취소 처리 | 원천 `PUIN`(`in_seq`, `serl`) | 없음 | 04 `lg.services.cancel_ledger`에 있음(서명 일치, `PENDING`) |
| 5.13·7.4 입고 저장·수정·삭제 전 | 04 `lg` | 수불마감 여부 | 사업단위, 연월, 마감구분(자재) | 마감 여부 | 04 `lg.services.is_ledger_closed`에 있음(구현) |
| 5.15 분개전표처리 | 05 `ac` | 자동전표 만들기 | 전표유형 `구매매입정산처리`, 회계단위, 회계일, 원천 `PUSETTLE`·`settle_seq`, 금액원천(행별 공급가액·부가세, 품목자산분류별 재고자산 계정 근거, 거래처, 프로젝트·호기), 세금계산서일·증빙 | 전표 키·번호(자동분개면 팝업 후 저장 때) | 05 `ac.services.create_auto_slip`에 있음(서명 일치, `PENDING`). 전표 유형의 원천 화면은 `pu/seed/s633_pu_slip_origin.py`가 채움 |
| 5.15 회계일 월마감 검사 | 05 `ac` | 마감 상태 조회 | 회계단위 또는 사업단위, 날짜, 업무구분 | 업무마감·전표입력·전표승인·SuperUser 마감 여부 | 05 `ac.services.get_close_status`·`assert_open`에 있음(구현) |
| 5.15 [정산취소]의 "전표가 삭제됐는가" | 05 `ac` | 읽기: `ac_slip`(`slip_seq`가 있는지) — 05가 삭제 통지를 03에 거는 쪽이므로 통지(`receive_slip_deleted`)가 오면 `slip_seq`가 이미 비어 있다 | — | — | 03이 제공하는 쪽이다(`pu/services.py`) |
| 5.27 외주정산 행의 코스트센터, 7.11 | 06 `co/services.py` | 코스트센터 찾기 `find_cost_center` | `source_kind = '프로젝트'`, `source_key = pjt_seq` | `{cc_seq, use_yn}` 또는 `None` | 06에 있음. 설계서는 "원천 종류 프로젝트"라고만 적었고 06 코드의 값은 한글 `프로젝트` |
| 5.5·6.4 번호, 3.3·7.3 환경설정, 확정권한, 결재 연동, 첨부, 변경 기록 | 01 `sy`·공용 패키지 | `next_no`, `env_value`·`env_bool`·`env_int`, `is_confirm_used`·`check_confirm`, `assert_editable`·`@appr_body`·`@appr_confirm`, `attach.claim`, `log_change` | — | — | 이미 있음 |
| 5.5 품목의 수입검사여부, 단위 환산 | 01 `da` | 읽기: `da_item.in_insp_yn`·`is_lot`·`is_valued`, `convert_to_base` | — | — | 이미 있음 |

## 2. 03이 제공하고 다른 모듈이 부르는 것 (참고, `pu/services.py`·`os/services.py`)

| 처리 | 부르는 모듈 | 함수 |
|---|---|---|
| 재료자원 진행수량 조회 | 02 | `pu.services.bom_progress_qty` / 합계 하나 `bom_progress_total(s, pjt_seq, serl) -> Decimal`(구매요청 + 외주계약요청). **등록됨** — `pu/codehelps/links.py`가 `register_bom_progress_source(bom_progress_total)`을 건다. 외주는 이 합계에 들어 있어 따로 등록하지 않는다(두 번 세지 않는다) |
| 구매단가 조회 | 02 재료자원 단가 기본값 | `pu.services.lookup_purchase_price` |
| 구매입고 생성 | 04 수입검사입력 | `pu.services.create_purchase_in` (반환 `InRowKey.ref` 문자열을 `qc_incoming_insp.pu_in_ref`에) |
| 전표 삭제 통지 받기 | 05 | `pu.services.receive_slip_deleted(s, "PUSETTLE", settle_seq, slip_seq)`, `os.services.receive_slip_deleted(s, "OSSETTLE", …)`. **등록됨** — 05의 `register_slip_origin(kind, on_deleted=fn(s, origin_seq, slip_seq) -> bool)` 모양에 맞춰 두 `codehelps/links.py`가 원천 종류를 고정한 얇은 겹(`_on_settle_slip_deleted`)을 `"PUSETTLE"`·`"OSSETTLE"`로 등록한다(함수 서명은 그대로). `on_posted`는 아직 등록하지 않았다(정산 화면 단계) |
| 미입고 발주·미검사 납품 | 04 가용재고(2차) | `pu.services.open_po_and_uninspected_qty` |
| 읽기 | 06 | `pu_appro_row`, `os_contract_item`, `pu_in_row`, `pu_settle`, `os_settle_row`, `pu_po_row.due_date` |

## 3. 설계서끼리 어긋난 곳과 정한 것

| # | 어긋남 | 정한 것 |
|---|---|---|
| 1 | 03 6절은 단위 칸(`pu_unit`·`unit_code`·`price_unit`)을 `char(7)`로 적었으나 01·02는 단위를 `da_unit.unit_seq`(int)로 쓴다(02 6절 첫머리가 "단위 칸은 사용자정의코드가 아니라 `da_unit.unit_seq`"라고 명시) | 이름은 그대로 두고 `int`로 만들었다. 04 `pd`도 같은 방식으로 맞췄다(2026-12-09). 03 설계서의 `char(7)`은 설계서 쪽에서 고친다 |
| 2 | 03 3.2절은 대분류 `5003 내외자구분`(내수·로컬·직수입)을 새로 만들지만 01에는 `1106 내외자구분`(내자·외자)이 이미 있다 | 03 설계서대로 5003을 만들고 칸(`in_out_kind`)은 5003을 쓴다. 1106은 품목의 칸이 쓴다. 두 이름이 같은 대분류 이름 `내외자구분`이라 코드관리 화면에서 헷갈릴 수 있다 |
| 3 | 03 6.13 `pu_settle.settle_unit`(정산단위: 건별·구매처별)은 코드값 칸이라 했는데 3.2절 대분류 표에 값 묶음이 없다 | 칸은 `char(7)`로 두었다. 대분류는 만들지 않았다(설계서가 정하지 않음). 다음 단계에서 `5014 정산단위`(건별, 구매처별)를 더할지 정해야 한다 |
| 4 | 5.15 정산단위 외에 `pu_settle.evid_code`·`pu_delv_row.evid_code`의 `증빙` 대분류는 05 소유라고 3.2절이 적었으나 05의 seed가 아직 없다 | 칸은 `char(7)`로만 두고 값은 05 seed가 정한다 |
| 5 | 8.1절 그룹 이름(구매팀·자재팀·회계팀·설계·PM)은 01의 그룹(`구매/수입`·`회계`·`프로젝트` …)과 다르다 | 구매팀·자재팀 = `구매/수입`, 회계팀 = `회계`, 설계·PM = `프로젝트`로 옮겼다(04 문서 1737행이 자재 = `구매/수입`으로 맞춘 것과 같다) |
| 6 | IF-PMS-08은 03(자재)과 04(품질)가 함께 쓰는 인터페이스인데 예약 작업 이름이 한 칸(`sy_job.task_name` 유일)이다 | 03은 `IF-PMS-08.PROCURE`(조달 현황, 매일 02:30)로 넣었다. 04가 같은 이름을 쓰면 충돌하니 04는 다른 이름(`IF-PMS-08.QUALITY` 등)을 써야 한다 |
| 7 | 05의 전표 삭제 통지는 "원천 종류·키, 전표 키"만 정했다 | 원천 종류를 `PUSETTLE`(입고정산)·`OSSETTLE`(외주정산)로 했다. 05가 다른 값을 쓰면 `SRC_SETTLE` 상수를 맞춘다 |
| 8 | 04의 `qc_incoming_insp.pu_in_ref`는 `varchar(40)`에 "입고 행 키"를 남긴다고만 했다 | `"{in_seq}:{serl}"` 문자열(`InRowKey.ref`)로 정했다 |
| 9 | 04가 구매입고 생성 처리에 넘기는 입력에 입고일이 없다(04 5.5.2: 납품 행 키, 원천, 합격·불합격수량, Lot) | `in_date`를 선택 인자로 두었다. 없으면 오늘. 04가 검사일을 넘기는 편이 낫다 |
| 10 | 01 결재 엔진에는 확정취소(`@appr_cancel`)가 있으나 03 7.9절에는 구매품의 확정취소의 내용이 없다 | 이번 단계에 처리를 만들지 않았다. 다음 단계에서 설계서에 규칙을 더하거나 "막는다"로 둘지 정해야 한다 |

## 4. 발주·납기·진행조회 묶음에서 정한 것과 바라는 것 (2026-12-09)

| # | 대상 | 내용 |
|---|---|---|
| 1 | 02 자재출고요청 화면(`FrmWPJMatOutReq`) | 프로젝트자재구매진행조회의 Jump [프로젝트자재출고요청]이 `init`을 `{"head": {biz_unit_seq, req_date, req_kind: "출고요청", req_emp_seq·req_dept_seq(+`_no`·`_nm`)}, "sheets": {"items": [{pjt_seq, unit_seq, item_seq, qty_unit_seq, req_qty, from_kind: "PJBOM", from_seq: pjt_seq, from_serl: 재료자원 행, …표시 칸}]}}`으로 준다(`pu/po_services.init_out_req_from_status`). 시트 id `items`와 칸 이름은 `pj_mat_out_req(_row)`의 테이블 칸 이름을 따랐다. 02 화면의 시트 id·칸 이름이 다르면 02 쪽에서 맞추거나 이 함수를 고친다. 02가 출고요청·출고를 재료자원 행이 아니라 (프로젝트, 호기, 품목)으로 가리키므로 진행조회는 그 축으로 출고요청수량·출고수량을 읽는다 |
| 2 | 다음 묶음(납품입력) | 발주품목조회·발주입력의 Jump는 `pu/po_services.init_delv_from_po`가 `init`(head: biz_unit_seq, delv_date, dept·emp, cust_seq, in_out_kind, cur_code, ex_rate, 금액정보 / 시트 `items`: pjt_seq, unit_seq, wbs_key, item_seq, unit_code, maker, delv_qty(= 미납수량), price, is_vat_incl, vat_rate, wh_seq, 금액 칸, from_kind `PUPO`, from_seq, from_serl, po_no)를 만든다. 납품 화면의 칸 이름이 다르면 그 함수를 맞춘다 |
| 3 | 다음 묶음(납품·입고) | 납품·입고를 저장·삭제하면 같은 트랜잭션에서 `po_services.sync_po_progress(s, {(po_seq, serl)})`를 부른다(발주 행의 `delv_qty`·`in_qty`·두 진행상태를 `pu_delv_row`·`pu_in_row`에서 다시 합산). 이 함수가 진행조회·발주품목조회·납기정보등록이 읽는 값의 근거다 |
| 4 | 04 (IF-PMS-08 품질) | 같은 인터페이스(`IF-PMS-08`)의 송신 경로를 04도 `outbound("IF-PMS-08", path="/if/v1/pms/procurement-quality")`로 등록한다. 경로가 같으면 겹쳐 등록해도 된다. 대기열 연동 키는 03이 `MAT:{프로젝트번호}`를 쓰므로 04는 다른 앞붙임(예: `QC:`)을 써서 서로의 대기 건을 취소하지 않게 한다. 예약 작업 이름은 03 `IF-PMS-08.PROCURE`, 04 `IF-PMS-08.QC.DAILY`로 이미 갈라져 있다 |
| 5 | `pu/models.py` | 변경 없음. 단 `pu_po`·`pu_po_row`에 `__change_log__`가 없어 발주 화면의 변경내역 버튼은 기록이 쌓이지 않는다(품의·요청 화면도 같다). 켜려면 모델 쪽에서 표식을 단다 |

## 5. 납품·입고·입고정산 묶음에서 정한 것과 바라는 것 (2026-12-09)

| # | 대상 | 내용 |
|---|---|---|
| 1 | 04 수입검사입력 | `pu.services.create_purchase_in(s, delv_seq=, delv_serl=, insp_seq=, insp_serl=, pass_qty=, fail_qty=, lot_seq=None, in_date=None)`가 구현됐다(본문은 `in_services.create_purchase_in_impl`). 수입검사 저장과 **같은 트랜잭션**에서 부르고 반환(`InRowKey`)의 `.ref`(`"{in_seq}:{serl}"`)를 `qc_incoming_insp.pu_in_ref`에 남긴다. 입고를 만들지 않았으면(`PU_AUTO_IN_PASS` 꺼짐, 합격 0) `None`이다. `in_date`에는 **검사일**을 넘긴다(비면 오늘). 그 달이 수불마감이면 `Conflict`로 막히고 같은 트랜잭션이라 검사 저장도 되돌려진다. 합격·불합격수량은 납품 행에 **쌓이고**(나눠 검사하면 합산, 납품수량 초과는 `Conflict`) 같은 검사 키(`insp_seq`, `insp_serl`)로 만든 입고가 있으면 `Conflict`다. 04는 `pu_delv_row`에 직접 쓰지 않는다 |
| 2 | 04 수입검사 확정 취소(2차) | 검사자동 입고(`from_kind = 'QCINSP'`)는 입고입력 화면에서 수량을 바꾸거나 지울 수 없다(단가·창고만). 지우는 길은 `cancel_purchase_in`(2차, `PENDING`)이다. 정산된 입고는 그 처리도 막아야 한다 |
| 3 | 납품 저장의 04 연결 | 미검사 행은 저장 때 `qc.create_insp_req`(수입검사, 원천 `PUDELV`)를 부른다. 검사의뢰가 있는 납품 행은 고치거나 지울 수 없다(5.11절 "검사의뢰가 만들어진 행"을 그대로 따랐다 — 의뢰를 지우는 처리가 04에 없다). Lot 관리 품목은 `lg.register_lot`(원천 `PUDELV`) |
| 4 | 04 수불 | 입고 저장·수정은 `lg.record_ledger(src_kind="PUIN", io_kind="구매입고")`, 삭제는 `cancel_ledger`. 입고 원화단가 = `krw_amt ÷ 입고수량`(소수 4자리, 수불 금액이 정산 금액과 같아지도록). 입고 문서의 모든 행을 저장마다 같은 원천 키로 다시 쓴다 |
| 5 | 05 자동전표 | `register_slip_origin("PUSETTLE", build_request, on_posted, on_deleted)`를 `pu/codehelps/links.py` **한 곳**에서 등록한다(05의 등록은 원천 종류마다 통째로 바꿔 쓰므로 나눠 등록하면 앞의 것이 지워진다). 다른 곳에서 `PUSETTLE`을 다시 등록하지 않는다 |
| 6 | 05 설계서 | 정산취소를 한 뒤에는 `pu_settle`이 `is_canceled`로 남고 그 `slip_seq`는 이미 비어 있다. 전표를 한 번도 저장하지 않은 처리 중 정산은 정산취소·재처리 때 지운다 |

## 검사의뢰 취소 잇기·변경 이력 켜기 (2026-12-09)

1. 납품 행·문서 삭제(`delv_services.cancel_row_insp`)가 `qc.services.cancel_insp_req(PUDELV, delv_seq, serl)`를 부르고 `insp_req_seq`를 비운다. 검사가 시작됐으면 04의 사유로 막는다(`Conflict`). 입고가 만들어진 행은 그대로 삭제 불가.
2. **수정은 그대로 막았다.** 설계서 03 5.11절이 "입고나 검사의뢰가 만들어진 행은 수정·삭제할 수 없다"로 수정까지 무조건 막으라고 적어 `row_lock_reason`의 수정 잠금을 두고, 삭제만 풀었다. 설계서가 "검사 전 의뢰가 있는 행은 수정할 수 있고 `create_insp_req`로 의뢰를 고친다"로 바뀌면 `row_lock_reason`의 검사의뢰 조건을 빼고 저장 때 `request_inspection`을 다시 부르면 된다. 설계서 5.11절 문구도 삭제 부분이 어긋나 있다(구현은 지시에 따라 삭제를 풂).
3. 요청·품의·발주의 머리·명세 모델 6개에 `__change_log__ = True`를 켰다(변경내역 버튼이 채워짐).
