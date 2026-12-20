# ERP·MES·PMS 업무 온톨로지

발전 설비 제작사의 ERP·MES·PMS 업무 개념(클래스), 개념이 들어 있는 테이블·컬럼, 개념 사이의 조인 길, 코드 값의 뜻, 업무 정의입니다.

읽는 법

- 테이블은 `시스템.테이블`(예: `mes.wd_joint`)로 적습니다. 질의 도구에서도 같은 이름을 씁니다.
- 한 개념이 여러 시스템에 있으면 대응을 모두 적고, 같은 개체는 '같은 개체' 줄의 업무 번호로 잇습니다. `*_seq`는 시스템마다 다른 번호이므로 시스템을 넘을 때는 업무 번호를 씁니다.
- 관계의 길은 `A(칸) → B(칸)`이고 여러 칸이면 차례로 t0, t1, t2 … 별칭이 붙습니다. 조건은 그 별칭으로 적었습니다. MES는 외래 키를 선언하지 않았고 ERP·PMS도 일부만 선언해서, 선언되지 않은 길은 설계서와 코드에서 찾아 적었습니다.
- `[코드 NNNN]`이 붙은 컬럼은 7자리 코드(대분류 4자리 + 순번 3자리)이고 값의 이름과 뜻은 '코드' 절에 있습니다. 대분류 번호는 시스템마다 뜻이 다릅니다.
- 업무 정의(예: 불합격 용접부, 미결 부적합)는 마지막 절에 있습니다. 화면·서비스가 판정하는 방법을 그대로 옮긴 것입니다.

## 사업

### 프로젝트 (`Project`)

수주 한 건입니다. 계약·예산·원가의 단위이고 원천은 ERP입니다. ERP는 차수(rev)마다 행이 있어 지금 차수(is_current = 1)만 보아야 한 프로젝트가 한 행이 됩니다. PMS는 ERP 프로젝트번호(erp_pjt_no)로 같은 프로젝트를 가리킵니다.

- 대응: `erp.pj_project` 키 pjt_seq, rev, 업무 번호 `pjt_no`, 조건 `is_current = 1` / `pms.pj_project` 키 pjt_seq, 업무 번호 `erp_pjt_no`
- 같은 개체: erp.pj_project(pjt_no) -> pms.pj_project(erp_pjt_no), 조건 `t0.is_current = 1`
- 속성:
  - 프로젝트번호 (`projectNo`, string): `erp.pj_project.pjt_no`, `pms.pj_project.erp_pjt_no` — 시스템 사이에서 프로젝트를 가리키는 번호입니다. MES는 `pjt_no` 칸에 싣습니다.
  - 프로젝트명 (`projectName`, string): `erp.pj_project.pjt_name`, `pms.pj_project.pjt_name` — 화면 항목명 '프로젝트명'. 현재 차수 안에서 유일
  - 프로젝트 차수 (`projectRev`, string): `erp.pj_project.rev` — 화면 항목명 '차수'. `00`부터
  - 지금 차수 여부 (`isCurrentRev`, boolean): `erp.pj_project.is_current` — ERP 프로젝트는 차수마다 행이 있습니다. 1인 행이 지금 차수입니다.
  - 프로젝트 진행구분(ERP) (`projectErpStatus`, string): `erp.pj_project.status_cd` [코드 7003] — 화면 항목명 '상태'. (7003)
  - 프로젝트 상태(PMS 판정) (`projectPmsStatus`, string): `pms.pj_project.status_cd` [코드 2001] — 화면 항목명 '상태'. (2001) 판정 상태. 7.10절 판정 결과
  - 관리 상태(PMS) (`projectMgmtStatus`, string): `pms.pj_project.mgmt_status_cd` [코드 2002] — 화면 항목명 '(관리 상태)'. (2002)
  - 계약 시작일 (`contractFrom`, date): `erp.pj_project.contract_from`, `pms.pj_project.contract_from` — 화면 항목명 '계약기간'
  - 계약 종료일 (`contractTo`, date): `erp.pj_project.contract_to`, `pms.pj_project.contract_to` — 화면 항목명 '계약기간'
  - 계획 시작일 (`planFrom`, date): `erp.pj_project.plan_from`, `pms.pj_project.erp_plan_from` — 화면 항목명 '계획기간'
  - 계획 종료일 (`planTo`, date): `erp.pj_project.plan_to`, `pms.pj_project.erp_plan_to` — 화면 항목명 '계획기간'
  - 프로젝트 금액 (`projectAmount`, decimal): `erp.pj_project.pjt_amt` — 화면 항목명 '프로젝트금액'. 계약품목 계약금액 합계
  - 예측 완료일(PMS) (`forecastFinish`, date): `pms.pj_project.fc_finish` — 화면 항목명 '(예상 완료일)'. 마지막 `recalc_forecast`의 PROJECT 행 예상완료
- 관계:
  - 매출처 (`projectCustomer`) → 거래처: erp.pj_project(cust_seq) -> erp.da_cust(cust_seq) — 프로젝트를 발주한 매출처입니다.
  - PM (`projectPM`) → 직원: erp.pj_project(pm_emp_seq) -> erp.hr_emp(emp_seq) / pms.pj_project(pm_user_seq) -> pms.sy_user(user_seq) — 프로젝트 관리자(PM)입니다.
  - 책임부서 (`projectRespDept`) → 부서: erp.pj_project(resp_dept_seq) -> erp.da_dept(dept_seq) / pms.pj_project(resp_dept_seq) -> pms.sy_dept(dept_seq)

### 호기 (`Unit`)

같은 프로젝트 안에서 따로 납품되는 설비 한 기입니다. 호기번호는 `프로젝트번호-2자리`이고 호기 품목의 품번과 같습니다. 납기(납품예정일)와 PMS의 납기 판정이 호기에 붙습니다.

- 대응: `erp.pj_unit` 키 unit_seq, 업무 번호 `unit_no` / `pms.mf_unit` 키 unit_seq, 업무 번호 `erp_unit_no`
- 같은 개체: erp.pj_unit(unit_no) -> pms.mf_unit(erp_unit_no)
- 속성:
  - 호기번호 (`unitNo`, string): `erp.pj_unit.unit_no`, `pms.mf_unit.erp_unit_no` — MES는 `unit_no` 칸에 싣습니다.
  - 호기명 (`unitName`, string): `erp.pj_unit.unit_name`, `pms.mf_unit.unit_name` — 화면 항목명 '호기품명'. "프로젝트명 N호기"
  - 호기 순번 (`unitOrder`, integer): `erp.pj_unit.unit_order`, `pms.mf_unit.unit_order` — 화면 항목명 '순번'. 1부터
  - 납품예정일(납기) (`delivPlanDate`, date): `erp.pj_unit.deliv_plan_date`, `pms.mf_unit.deliv_plan_date` — 호기의 지금 납기입니다.
  - 최초 납품예정일 (`origDelivDate`, date): `pms.mf_unit.orig_deliv_date` — 화면 항목명 '최초 납품예정일'. 처음 받은 납품예정일. 다시 바뀌지 않는다
  - 기준 납기 (`baseDueDate`, date): `pms.mf_unit.base_due_date` — 화면 항목명 '기준 납기'. 준수율 계산 기준. 설정 `MF_OTD_BASE`에 따라 현재/최초 중 하나. 납품 때 고정(7.7절)
  - 납품 여부 (`isDelivered`, boolean): `erp.pj_unit.is_delivered` — 화면 항목명 '납품여부'
  - 납품일 (`delivDate`, date): `erp.pj_unit.deliv_date`, `pms.mf_unit.deliv_date` — 화면 항목명 '납품일'
  - 납기 판정 (`dueJudge`, string): `pms.mf_unit.due_judge_cd` [코드 5008] — 화면 항목명 '납기 판정'. 5008
  - 출하 여유일 (`shipFloatDays`, integer): `pms.mf_unit.judge_float_days` — 화면 항목명 '판정 때 출하 여유'. 판정한 때 읽은 `unit_forecast`의 납기 여유(현재 납품예정일 − 예상 출하일). 음수면 늦음
- 관계:
  - 호기의 프로젝트 (`unitOfProject`) → 프로젝트: erp.pj_unit(pjt_seq) -> erp.pj_project(pjt_seq) (조건 `t1.is_current = 1`) / pms.mf_unit(pjt_seq) -> pms.pj_project(pjt_seq) — 호기가 속한 프로젝트입니다. ERP는 프로젝트 차수마다 행이 있으므로 지금 차수만 잇습니다.
  - 호기 품목 (`unitItem`) → 품목: erp.pj_unit(item_seq) -> erp.da_item(item_seq) — 호기를 표현하는 품목입니다(품번 = 호기번호).

### WBS 작업 (`WbsTask`)

PMS가 만드는 작업 계층(과제 > 단계 > 모듈 > 작업)의 한 줄입니다. 시스템 사이에서는 작업 키(GUID, PMS `task_key` = ERP `wbs_key` = MES `wbs_key`)로 가리킵니다. 작업 상태·지연 판정은 PMS가 매일 계산해 `wk_task_state`에 둡니다.

- 대응: `pms.wb_task` 키 task_seq, 업무 번호 `task_key` / `pms.wk_task_state` 키 task_seq, 업무 번호 `task_key` / `erp.pj_wbs` 키 wbs_seq, 업무 번호 `wbs_key`, 조건 `is_deleted = 0`
- 같은 개체: pms.wb_task(task_key) -> erp.pj_wbs(wbs_key)
- 속성:
  - 작업 키 (`taskKey`, string): `pms.wb_task.task_key`, `pms.wk_task_state.task_key`, `erp.pj_wbs.wbs_key` — 다른 시스템과 주고받는 키(개요 5.2절). 만들 때 한 번 정하고 바꾸지 않는다. 유일
  - WBS 번호 (`wbsNo`, string): `pms.wb_task.wbs_no`, `erp.pj_wbs.wbs_order` — 화면에 보이는 작업순서(예: 4.5.3)입니다.
  - 작업명 (`taskName`, string): `pms.wb_task.task_name`, `erp.pj_wbs.wbs_name` — 화면 항목명 '작업명'. STAGE 행은 비우고 `wb_stage.stage_name`을 보인다
  - 작업유형 (`taskType`, string): `pms.wb_task.task_type_cd` [코드 2004] — 화면 항목명 '작업유형'. (2004)
  - 공정 구분 (`taskProcKind`, string): `pms.wb_task.proc_cd` [코드 2006] — 화면 항목명 '종류'. (2006)
  - 말단 작업 여부 (`isLeafTask`, boolean): `pms.wb_task.is_leaf`, `erp.pj_wbs.is_leaf` — 하위가 없음
  - 계획 시작일 (`taskPlanFrom`, date): `pms.wb_task.plan_from`, `erp.pj_wbs.plan_from` — 화면 항목명 '계획시작, 계획완료'
  - 계획 종료일 (`taskPlanTo`, date): `pms.wb_task.plan_to`, `erp.pj_wbs.plan_to` — 화면 항목명 '계획시작, 계획완료'
  - 실적 시작일 (`taskActFrom`, date): `pms.wb_task.act_from` — 화면 항목명 '실적시작, 실적완료'. 말단은 03이 준 승인된 값. 요약은 7.3절로 02가 계산
  - 실적 종료일 (`taskActTo`, date): `pms.wb_task.act_to` — 화면 항목명 '실적시작, 실적완료'. 말단은 03이 준 승인된 값. 요약은 7.3절로 02가 계산
  - 진척률(%) (`doneRate`, decimal): `pms.wb_task.done_rate` — 화면 항목명 '완료율'. 같다. 말단은 정수 값만 들어온다
  - 주공정 여부 (`isCritical`, boolean): `pms.wb_task.is_critical` — 화면 항목명 '(크리티컬)'
  - 작업 상태 (`taskStatus`, string): `pms.wk_task_state.status_cd` [코드 3010], `pms.wb_task.status_cd` [코드 3010] — 화면 항목명 '상태'. 3010
  - 작업 진행 (`taskWorkStatus`, string): `pms.wk_task_state.work_status_cd` [코드 3020], `pms.wb_task.prog_status_cd` [코드 3020] — 화면 항목명 '작업상태'. 3020
  - 지연 구분 (`delayType`, string): `pms.wk_task_state.delay_type_cd` [코드 3050] — 화면 항목명 '지연 구분'. 3050. 지연이 아니면 비움
  - 지연일수 (`delayDays`, integer): `pms.wk_task_state.delay_days` — 화면 항목명 '지연일수'. 지연이 아니면 0
  - 판정 기준일 (`judgedOn`, date): `pms.wk_task_state.judged_on` — 판정 기준일
- 관계:
  - 작업의 프로젝트 (`taskOfProject`) → 프로젝트: pms.wb_task(pjt_seq) -> pms.pj_project(pjt_seq) / erp.pj_wbs(pjt_seq) -> erp.pj_project(pjt_seq) (조건 `t1.is_current = 1`)
  - 상위 작업 (`parentTask`) → WBS 작업: pms.wb_task(parent_seq) -> pms.wb_task(task_seq) / erp.pj_wbs(pjt_seq, parent_key) -> erp.pj_wbs(pjt_seq, wbs_key) — 작업 계층(과제 > 단계 > 모듈 > 작업)의 바로 위 작업입니다.
  - 작업의 호기 (`taskUnit`) → 호기: pms.wb_task(unit_seq) -> pms.mf_unit(unit_seq) / erp.pj_wbs(unit_seq) -> erp.pj_unit(unit_seq)
  - 작업 판정 행 (`taskState`) → WBS 작업: pms.wb_task(task_seq) -> pms.wk_task_state(task_seq) — PMS 작업 행과 그 작업의 판정 결과 행(같은 작업)을 잇습니다.

## 사람

### 부서 (`Department`)

회사 조직의 부서입니다. 원천은 ERP이고 MES·PMS는 부서코드(dept_cd)로 같은 부서를 받습니다.

- 대응: `erp.da_dept` 키 dept_seq, 업무 번호 `dept_cd` / `mes.md_dept` 키 dept_seq, 업무 번호 `dept_cd` / `pms.sy_dept` 키 dept_seq, 업무 번호 `dept_cd`
- 같은 개체: erp.da_dept(dept_cd) -> mes.md_dept(dept_cd)
- 같은 개체: erp.da_dept(dept_cd) -> pms.sy_dept(dept_cd)
- 속성:
  - 부서코드 (`deptCode`, string): `erp.da_dept.dept_cd`, `mes.md_dept.dept_cd`, `pms.sy_dept.dept_cd`
  - 부서명 (`deptName`, string): `erp.da_dept.dept_name`, `mes.md_dept.dept_name`, `pms.sy_dept.dept_name`
- 관계:
  - 상위부서 (`parentDept`) → 부서: erp.da_dept(up_dept_seq) -> erp.da_dept(dept_seq) / mes.md_dept(up_dept_cd) -> mes.md_dept(dept_cd) / pms.sy_dept(up_dept_seq) -> pms.sy_dept(dept_seq)

### 직원 (`Employee`)

사원과 외부직원(사번 머리 `X`)입니다. 원천은 ERP 인사(hr_emp)이고, MES는 작업자(md_worker), PMS는 사용자(sy_user)로 같은 사람을 사번(emp_no)으로 받습니다. 용접사·검사자·PM이 모두 직원입니다.

- 대응: `erp.hr_emp` 키 emp_seq, 업무 번호 `emp_no` / `mes.md_worker` 키 worker_seq, 업무 번호 `emp_no` / `pms.sy_user` 키 user_seq, 업무 번호 `emp_no`, 조건 `emp_no IS NOT NULL`
- 같은 개체: erp.hr_emp(emp_no) -> mes.md_worker(emp_no)
- 같은 개체: erp.hr_emp(emp_no) -> pms.sy_user(emp_no)
- 속성:
  - 사번 (`empNo`, string): `erp.hr_emp.emp_no`, `mes.md_worker.emp_no`, `pms.sy_user.emp_no` — 외부직원은 `X`로 시작합니다.
  - 이름 (`empName`, string): `erp.hr_emp.emp_name`, `mes.md_worker.worker_name`, `pms.sy_user.user_name`
  - 직급 (`empGrade`, string): `erp.hr_emp.grade` [코드 2004], `pms.sy_user.grade_cd` [코드 1003] — 2004
  - 직책 (`empDuty`, string): `erp.hr_emp.duty` [코드 2005], `pms.sy_user.duty_cd` [코드 1004] — 2005
  - 직무 (`empJob`, string): `erp.hr_emp.job` [코드 2006], `mes.md_worker.job` [코드 2006] — 2006
  - 내/외부 사원 구분 (`empKind`, string): `erp.hr_emp.emp_kind` [코드 2001], `mes.md_worker.emp_kind` [코드 2001] — 2001
  - 재직구분 (`workStatus`, string): `erp.hr_emp.work_status` [코드 2003], `mes.md_worker.work_status` [코드 2003] — 2003
  - 입사일 (`joinDate`, date): `erp.hr_emp.join_date`
- 관계:
  - 소속 부서 (`empDept`) → 부서: erp.hr_emp(dept_seq) -> erp.da_dept(dept_seq) / mes.md_worker(dept_cd) -> mes.md_dept(dept_cd) / pms.sy_user(dept_seq) -> pms.sy_dept(dept_seq)
  - 외부직원의 소속 회사 (`empPartner`) → 거래처: erp.hr_emp(cust_seq) -> erp.da_cust(cust_seq) / mes.md_worker(cust_seq) -> mes.md_cust(cust_seq) — 외부직원(소속외근로자)이 소속된 거래처입니다.

## 구매

### 거래처 (`BusinessPartner`)

매출처(발주처)·소재 공급사·가공 외주·검사 용역 같은 거래 상대입니다. 원천은 ERP이고 MES는 거래처코드(cust_cd)로 받습니다. 거래처분류 코드로 종류를 가릅니다.

- 대응: `erp.da_cust` 키 cust_seq, 업무 번호 `cust_cd` / `mes.md_cust` 키 cust_seq, 업무 번호 `cust_cd`
- 같은 개체: erp.da_cust(cust_cd) -> mes.md_cust(cust_cd)
- 속성:
  - 거래처코드 (`custCode`, string): `erp.da_cust.cust_cd`, `mes.md_cust.cust_cd`
  - 거래처명 (`custName`, string): `erp.da_cust.cust_name`, `mes.md_cust.cust_name`
  - 거래처분류 (`custClass`, string): `erp.da_cust.cust_class` [코드 1102], `mes.md_cust.cust_class` [코드 1102] — 1102
  - 사업자등록번호 (`bizRegNo`, string): `erp.da_cust.biz_reg_no`, `mes.md_cust.biz_reg_no`

### 발주(발주 품목) (`PurchaseOrderLine`)

구매발주의 품목 한 줄입니다. 발주번호·발주일·거래처는 머리(pu_po)에, 품목·수량·납품예정일은 명세(pu_po_row)에 있습니다. 한 발주번호에 여러 줄이 있을 수 있습니다.

- 대응: `erp.pu_po_row` 키 po_seq, serl, 머리 `erp.pu_po`(po_seq = po_seq)
- 속성:
  - 발주번호 (`poNo`, string): `erp.pu_po.po_no` — 화면 항목명 '발주번호'. `PUPO…`
  - 발주일 (`poDate`, date): `erp.pu_po.po_date` — 화면 항목명 '발주일'
  - 발주 행번호 (`poLineNo`, integer): `erp.pu_po_row.serl`
  - 발주수량 (`poQty`, decimal): `erp.pu_po_row.po_qty` — 화면 항목명 '발주수량'
  - 납품예정일(현재) (`poDueDate`, date): `erp.pu_po_row.due_date` — 화면 항목명 '납품예정일'. 현재 값. 06의 구매납기준수율이 입고일과 비교한다
  - 최초 납품예정일 (`poOrigDueDate`, date): `erp.pu_po_row.orig_due_date` — 화면 항목명 '최초납품예정일'. 첫 저장 값. 바뀌지 않는다
  - 납품수량 (`poDelvQty`, decimal): `erp.pu_po_row.delv_qty` — 화면 항목명 '납품수량, 입고수량'
  - 입고수량 (`poInQty`, decimal): `erp.pu_po_row.in_qty` — 화면 항목명 '납품수량, 입고수량'
  - 납품 진행 (`poDelvProgress`, string): `erp.pu_po_row.delv_progress` [코드 5006] — 화면 항목명 '납품진행상태, 입고진행상태'. 미완료 / 완료
  - 입고 진행 (`poInProgress`, string): `erp.pu_po_row.in_progress` [코드 5006] — 화면 항목명 '납품진행상태, 입고진행상태'. 미완료 / 완료
  - 단가 (`poPrice`, decimal): `erp.pu_po_row.price` — 화면 항목명 '단가 … 금액계'
  - 금액 (`poAmount`, decimal): `erp.pu_po_row.amt` — 화면 항목명 '단가 … 금액계'
  - 중단 여부 (`poIsStopped`, boolean): `erp.pu_po_row.is_stopped` — 화면 항목명 '중단'
- 관계:
  - 발주 거래처 (`poVendor`) → 거래처: erp.pu_po(cust_seq) -> erp.da_cust(cust_seq)
  - 발주 품목 (`poItem`) → 품목: erp.pu_po_row(item_seq) -> erp.da_item(item_seq)
  - 발주 프로젝트 (`poProject`) → 프로젝트: erp.pu_po_row(pjt_seq) -> erp.pj_project(pjt_seq) (조건 `t1.is_current = 1`)
  - 발주 호기 (`poUnit`) → 호기: erp.pu_po_row(unit_seq) -> erp.pj_unit(unit_seq)
  - 발주 담당자 (`poBuyer`) → 직원: erp.pu_po(emp_seq) -> erp.hr_emp(emp_seq)

### 납품(구매 납품) (`SupplierDelivery`)

공급사가 발주 품목을 가져온 납품 한 줄입니다. 납품 줄은 발주 줄을 원천(from_kind = 'PUPO', from_seq, from_serl)으로 가리킵니다.

- 대응: `erp.pu_delv_row` 키 delv_seq, serl, 머리 `erp.pu_delv`(delv_seq = delv_seq)
- 속성:
  - 납품번호 (`delvNo`, string): `erp.pu_delv.delv_no` — 화면 항목명 '납품번호'. `PUDelv…`
  - 납품일 (`delvDate`, date): `erp.pu_delv.delv_date` — 화면 항목명 '납품일'
  - 납품수량 (`delvQty`, decimal): `erp.pu_delv_row.delv_qty` — 화면 항목명 '납품수량'
  - 합격수량 (`delvPassQty`, decimal): `erp.pu_delv_row.pass_qty` — 화면 항목명 '검사결과'. 03의 구매입고 생성 처리가 채운다(7.6). 04가 수입검사 확정 때 그 처리를 부른다
  - 불합격수량 (`delvFailQty`, decimal): `erp.pu_delv_row.fail_qty` — 화면 항목명 '검사결과'. 03의 구매입고 생성 처리가 채운다(7.6). 04가 수입검사 확정 때 그 처리를 부른다
  - 검사구분 (`delvInspKind`, string): `erp.pu_delv_row.insp_kind` [코드 6030] — 화면 항목명 '검사구분'. 무검사 / 미검사. 기본값은 품목의 수입검사여부 `da_item.in_insp_yn`
  - 입고 진행 (`delvInProgress`, string): `erp.pu_delv_row.in_progress` [코드 5007] — 화면 항목명 '입고진행상태'. 미입고 / 입고완료
- 관계:
  - 납품의 발주 줄 (`deliveryOfPoLine`) → 발주(발주 품목): erp.pu_delv_row(from_seq, from_serl) -> erp.pu_po_row(po_seq, serl) (조건 `t0.from_kind = 'PUPO'`) — 납품 줄의 원천(from_kind = 'PUPO')이 발주 줄입니다.
  - 납품 Lot (`deliveryLot`) → 로트: erp.pu_delv_row(lot_seq) -> erp.lg_lot(lot_seq)
  - 납품 거래처 (`deliveryVendor`) → 거래처: erp.pu_delv(cust_seq) -> erp.da_cust(cust_seq)

### 입고(구매 입고) (`GoodsReceipt`)

납품을 받아 창고에 넣은 입고 한 줄입니다. 입고 줄은 납품 줄(delv_seq, delv_serl)과 Lot(lot_seq)을 가리킵니다.

- 대응: `erp.pu_in_row` 키 in_seq, serl, 머리 `erp.pu_in`(in_seq = in_seq)
- 속성:
  - 입고번호 (`inNo`, string): `erp.pu_in.in_no` — 화면 항목명 '입고번호'. `PUIn…`
  - 입고일 (`inDate`, date): `erp.pu_in.in_date` — 화면 항목명 '입고일'
  - 입고구분 (`inKind`, string): `erp.pu_in.in_kind` [코드 5012] — 화면 항목명 '입고구분'. 일반 / 납품자동 / 검사자동
  - 입고수량 (`inQty`, decimal): `erp.pu_in_row.in_qty` — 화면 항목명 '입고수량'
  - 입고금액 (`inAmount`, decimal): `erp.pu_in_row.in_amt` — 화면 항목명 '입고단가, 입고금액, 부가세, 금액계'
  - 정산 여부 (`settleStatus`, string): `erp.pu_in_row.settle_status` [코드 5008] — 화면 항목명 '정산여부'. 미정산 / 정산
- 관계:
  - 입고의 납품 줄 (`receiptOfDelivery`) → 납품(구매 납품): erp.pu_in_row(delv_seq, delv_serl) -> erp.pu_delv_row(delv_seq, serl)
  - 입고 Lot (`receiptLot`) → 로트: erp.pu_in_row(lot_seq) -> erp.lg_lot(lot_seq)
  - 입고 품목 (`receiptItem`) → 품목: erp.pu_in_row(item_seq) -> erp.da_item(item_seq)
  - 입고 프로젝트 (`receiptProject`) → 프로젝트: erp.pu_in_row(pjt_seq) -> erp.pj_project(pjt_seq) (조건 `t1.is_current = 1`)

## 자재

### 품목 (`Item`)

품번(item_no)으로 부르는 품목입니다. 제품·반제품(모듈)·원자재(튜브·강판)·용접재료가 모두 품목이고, 호기도 호기 품목으로 표현됩니다. 원천은 ERP이고 MES는 품번으로 같은 품목을 받습니다. `item_seq`는 시스템마다 다르므로 시스템을 넘을 때는 품번으로 잇습니다.

- 대응: `erp.da_item` 키 item_seq, 업무 번호 `item_no` / `mes.md_item` 키 item_seq, 업무 번호 `item_no`
- 같은 개체: erp.da_item(item_no) -> mes.md_item(item_no)
- 속성:
  - 품번 (`itemNo`, string): `erp.da_item.item_no`, `mes.md_item.item_no`
  - 품명 (`itemName`, string): `erp.da_item.item_name`, `mes.md_item.item_name`
  - 규격 (`itemSpec`, string): `erp.da_item.spec`, `mes.md_item.spec`
  - 재질 (`material`, string): `erp.da_item.material`, `mes.md_item.material`
  - 조달구분 (`procType`, string): `erp.da_item.proc_type` [코드 1107], `mes.md_item.proc_type` [코드 1107] — 1107
  - 프로젝트품목구분 (`pjtItemKind`, string): `erp.da_item.pjt_item_kind` [코드 1114], `mes.md_item.pjt_item_kind` [코드 1114] — 1114
  - 도면번호 (`drawingNo`, string): `erp.da_item.drawing_no`, `mes.md_item.drawing_no`
  - Lot 관리 여부 (`isLotItem`, boolean): `erp.da_item.is_lot`, `mes.md_item.is_lot`
- 관계:
  - 품목의 프로젝트 (`itemProject`) → 프로젝트: erp.da_item(pjt_seq) -> erp.pj_project(pjt_seq) (조건 `t1.is_current = 1`) / mes.md_item(erp_pjt_no) -> erp.pj_project(pjt_no) (조건 `t1.is_current = 1`) — 프로젝트 품목·호기 품목·재료자원 품목이 속한 프로젝트입니다.

### 로트 (`Lot`)

입고한 자재의 Lot입니다. 압력부 자재는 Lot마다 용해번호(히트)와 밀시트 번호가 붙습니다. Lot 대장은 ERP에만 있고, MES는 Lot 번호(lot_no) 글자로 출고·식별표·투입에 싣습니다.

- 대응: `erp.lg_lot` 키 lot_seq, 업무 번호 `lot_no`
- 속성:
  - Lot 번호 (`lotNo`, string): `erp.lg_lot.lot_no` — 화면 항목명 'LotNo'
  - 제조사 (`makerName`, string): `erp.lg_lot.maker_name` — 화면 항목명 '제조사'. 구매납품 행의 제조사
  - 최초 입고일 (`firstInDate`, date): `erp.lg_lot.first_in_date` — 화면 항목명 '입고일'
  - 보류 여부 (`isHold`, boolean): `erp.lg_lot.is_hold` — 화면 항목명 '보류'. 미결 부적합이 걸린 Lot. 출고·대체 불가
  - MES 용해번호 대조결과 (`mesVerifyResult`, string): `erp.lg_lot.mes_verify_result` — 화면 항목명 'MES대조결과, 성적서 용해번호'. IF-MES-05의 대조결과와 MES가 본 성적서 용해번호(마지막 값)
- 관계:
  - Lot의 품목 (`lotItem`) → 품목: erp.lg_lot(item_seq) -> erp.da_item(item_seq)
  - Lot 공급 거래처 (`lotSupplier`) → 거래처: erp.lg_lot(cust_seq) -> erp.da_cust(cust_seq)
  - Lot의 용해번호 (`lotHeat`) → 히트(용해번호): 같은 행 — 같은 행의 heat_no 값입니다(히트는 따로 테이블이 없습니다).
  - Lot의 밀시트 (`lotMillCert`) → 밀시트(재료 성적서): 같은 행 — 같은 행의 mill_cert_no 값입니다.

### 히트(용해번호) (`Heat`)

제강 용해 단위 번호(Heat No.)입니다. 따로 대장 테이블이 없고 Lot·출고·식별표·피스·이음 모재 칸의 글자 값으로 나옵니다. 같은 히트는 같은 글자 값입니다.

- 대응: `erp.lg_lot` 키 lot_seq, 업무 번호 `heat_no`, 조건 `heat_no IS NOT NULL` / `mes.mt_issue` 키 issue_seq, 업무 번호 `heat_no`, 조건 `heat_no IS NOT NULL` / `mes.mt_idtag` 키 tag_seq, 업무 번호 `heat_no` / `mes.mt_piece` 키 piece_seq, 업무 번호 `heat_no`
- 속성:
  - 용해번호(Heat No.) (`heatNo`, string): `erp.lg_lot.heat_no`, `mes.mt_issue.heat_no`, `mes.mt_idtag.heat_no`, `mes.mt_piece.heat_no` — 식별표·피스의 heat_no는 실물에 각인된 값입니다. 이음 모재의 용해번호는 `wd_joint.base_a_heat`·`base_b_heat`에 있습니다.

### 밀시트(재료 성적서) (`MillCertificate`)

제강사가 발행한 재료 성적서(MTC)입니다. 성적서 번호(mill_cert_no)가 Lot과 MES 출고·식별표에 실립니다. 성적서에 적힌 용해번호와 실물 각인 용해번호를 대조하는 일이 식별표에서 일어납니다.

- 대응: `erp.lg_lot` 키 lot_seq, 업무 번호 `mill_cert_no`, 조건 `mill_cert_no IS NOT NULL` / `mes.mt_issue` 키 issue_seq, 업무 번호 `mill_cert_no`, 조건 `mill_cert_no IS NOT NULL` / `mes.mt_idtag` 키 tag_seq, 업무 번호 `mill_cert_no`, 조건 `mill_cert_no IS NOT NULL`
- 속성:
  - 밀시트(성적서) 번호 (`millCertNo`, string): `erp.lg_lot.mill_cert_no`, `mes.mt_issue.mill_cert_no`, `mes.mt_idtag.mill_cert_no` — 화면 항목명 '자재성적서번호'. 제조사 시험성적서 번호

### 출고(프로젝트 자재출고) (`MaterialIssue`)

ERP 프로젝트자재출고로 자재를 호기·작업지시에 내준 한 줄입니다. ERP가 출고하면 MES에 출고 통지(mt_issue)가 한 줄씩 갑니다. 같은 출고는 출고번호와 행번호(MES erp_out_no·erp_out_serl = ERP out_no·serl)로 잇습니다.

- 대응: `mes.mt_issue` 키 issue_seq, 업무 번호 `erp_out_no` / `erp.pj_mat_out_row` 키 out_seq, serl, 머리 `erp.pj_mat_out`(out_seq = out_seq)
- 같은 개체: mes.mt_issue(erp_out_no) -> erp.pj_mat_out(out_no) → erp.pj_mat_out(out_seq) -> erp.pj_mat_out_row(out_seq), 조건 `t2.serl = t0.erp_out_serl`
- 속성:
  - 출고번호 (`outNo`, string): `mes.mt_issue.erp_out_no`, `erp.pj_mat_out.out_no` — 화면 항목명 '출고번호'. ERP `pj_mat_out.out_no`
  - 출고 행번호 (`outLineNo`, integer): `mes.mt_issue.erp_out_serl`, `erp.pj_mat_out_row.serl` — 화면 항목명 '행'. ERP `pj_mat_out_row.serl`
  - 출고일 (`outDate`, date): `mes.mt_issue.out_date`, `erp.pj_mat_out.out_date` — 화면 항목명 '출고일'
  - 출고수량 (`outQty`, decimal): `mes.mt_issue.qty`, `erp.pj_mat_out_row.qty` — 화면 항목명 '수량'. 기준단위 수량(개요 C1)
  - Lot 번호 (`outLotNo`, string): `mes.mt_issue.lot_no` — 화면 항목명 'LotNo'. ERP Lot(ERP 04 `lg_lot.lot_no`)
  - MES 수령상태 (`recvStatus`, string): `mes.mt_issue.recv_status` [코드 3509] — 화면 항목명 '수령상태'. `3509`
- 관계:
  - 출고 품목 (`issueItem`) → 품목: mes.mt_issue(item_seq) -> mes.md_item(item_seq) / erp.pj_mat_out_row(item_seq) -> erp.da_item(item_seq)
  - 출고 Lot (`issueLot`) → 로트: erp.pj_mat_out_row(lot_seq) -> erp.lg_lot(lot_seq) / mes.mt_issue(item_seq) -> mes.md_item(item_seq) → mes.md_item(item_no) -> erp.da_item(item_no) → erp.da_item(item_seq) -> erp.lg_lot(item_seq) (조건 `t3.lot_no = t0.lot_no`) — MES는 Lot 번호 글자만 가지므로 ERP Lot 대장과는 품목과 Lot 번호로 잇습니다.
  - 출고 작업지시 (`issueWorkOrder`) → 작업지시: mes.mt_issue(wo_seq) -> mes.wo_workorder(wo_seq) / erp.pj_mat_out_row(wo_seq) -> erp.pd_workorder(wo_seq)
  - 출고 프로젝트 (`issueProject`) → 프로젝트: erp.pj_mat_out_row(pjt_seq) -> erp.pj_project(pjt_seq) (조건 `t1.is_current = 1`) / mes.mt_issue(pjt_no) -> erp.pj_project(pjt_no) (조건 `t1.is_current = 1`)
  - 출고 호기 (`issueUnit`) → 호기: erp.pj_mat_out_row(unit_seq) -> erp.pj_unit(unit_seq) / mes.mt_issue(unit_no) -> erp.pj_unit(unit_no)

### 식별표 (`IdTag`)

MES가 받은 출고 자재마다 붙이는 자재식별표입니다. 실물 각인 용해번호(heat_no)를 성적서 용해번호(cert_heat_no)와 대조한 결과를 남깁니다. 대조가 끝나야 자르거나 투입할 수 있습니다.

- 대응: `mes.mt_idtag` 키 tag_seq, 업무 번호 `tag_no`
- 속성:
  - 식별표 번호 (`tagNo`, string): `mes.mt_idtag.tag_no` — 화면 항목명 '식별표 번호'. `MI` + 발행일 YYYYMMDD + 4(01 `next_no('MT_IDTAG', 발행일)`)
  - Lot 번호 (`tagLotNo`, string): `mes.mt_idtag.lot_no` — 화면 항목명 'LotNo'. 출고 통지의 값
  - 성적서 용해번호 (`certHeatNo`, string): `mes.mt_idtag.cert_heat_no` — 화면 항목명 '성적서의 용해번호'. 사람이 성적서를 보고 넣은 값
  - 용해번호 대조결과 (`verifyResult`, string): `mes.mt_idtag.verify_result` [코드 3512] — 화면 항목명 '대조결과'. `3512`
  - 식별표 상태 (`tagStatus`, string): `mes.mt_idtag.status` [코드 3511] — 화면 항목명 '상태'. `3511`
  - 수량 (`tagQty`, decimal): `mes.mt_idtag.qty` — 화면 항목명 '수량'. 발행 수량(출고 행의 미식별 수량 이하)
  - 남은 수량 (`tagRemainQty`, decimal): `mes.mt_idtag.remain_qty` — 화면 항목명 '남은 수량'. qty − used_qty
  - 대조일시 (`verifiedAt`, dateTime): `mes.mt_idtag.verified_at` — 화면 항목명 '대조한 사람, 대조일시'. `worker_seq`
- 관계:
  - 식별표의 출고 (`tagOfIssue`) → 출고(프로젝트 자재출고): mes.mt_idtag(issue_seq) -> mes.mt_issue(issue_seq)
  - 식별표 품목 (`tagItem`) → 품목: mes.mt_idtag(item_seq) -> mes.md_item(item_seq)
  - 식별표 작업지시 (`tagWorkOrder`) → 작업지시: mes.mt_idtag(wo_seq) -> mes.wo_workorder(wo_seq)

### 피스 (`Piece`)

식별표 자재(튜브 등)를 잘라 만든 조각입니다. 잘라도 용해번호를 옮겨 적어(이기) 추적이 끊기지 않게 합니다. 이음의 모재가 피스를 가리킵니다.

- 대응: `mes.mt_piece` 키 piece_seq, 업무 번호 `piece_no`
- 속성:
  - 피스 번호 (`pieceNo`, string): `mes.mt_piece.piece_no` — 화면 항목명 '피스 번호'. 식별표 번호 + `-` + 2자리(01 `next_no('MT_PIECE', 부모 = 식별표 번호)`)
  - 길이(mm) (`pieceLengthMm`, integer): `mes.mt_piece.length_mm` — 화면 항목명 '길이(mm)'
  - 피스 상태 (`pieceStatus`, string): `mes.mt_piece.status` [코드 3514] — 화면 항목명 '상태'. `3514`
  - 잔재 여부 (`isRemnant`, boolean): `mes.mt_piece.is_remnant` — 화면 항목명 '잔재'. 남은 자재
- 관계:
  - 피스의 식별표 (`pieceFromTag`) → 식별표: mes.mt_piece(tag_seq) -> mes.mt_idtag(tag_seq) — 피스를 잘라 낸 식별표 자재입니다.
  - 원 피스 (`parentPiece`) → 피스: mes.mt_piece(parent_piece_seq) -> mes.mt_piece(piece_seq) — 피스를 다시 잘라 만든 경우의 원래 피스입니다.
  - 피스 품목 (`pieceItem`) → 품목: mes.mt_piece(item_seq) -> mes.md_item(item_seq)

## 생산

### 생산계획 (`ProductionPlan`)

확정된 생산계획 한 행입니다. ERP가 생산계획의 공정마다 작업지시를 만들어 MES에 내려보내므로, 같은 품목의 용접·열처리·검사 작업지시는 같은 생산계획(plan_seq)으로 묶입니다.

- 대응: `mes.wo_plan` 키 plan_seq, 업무 번호 `erp_plan_no` / `erp.pd_plan` 키 plan_seq, 업무 번호 `plan_no`
- 같은 개체: mes.wo_plan(erp_plan_no) -> erp.pd_plan(plan_no)
- 속성:
  - 생산계획번호 (`planNo`, string): `mes.wo_plan.erp_plan_no`, `erp.pd_plan.plan_no` — 화면 항목명 '생산계획번호'. ERP 키(ERP 04 `pd_plan.plan_no`). 개요 C2
  - 계획수량 (`planQty`, decimal): `mes.wo_plan.plan_qty`, `erp.pd_plan.plan_qty` — 화면 항목명 '계획수량'. 그 계획 작업지시의 지시수량(공정마다 같다, ERP 04 7.4절)
  - 계획 시작일 (`planStart`, date): `erp.pd_plan.plan_start` — 화면 항목명 '생산계획시작일'
  - 계획 종료일 (`planEnd`, date): `erp.pd_plan.plan_end` — 화면 항목명 '생산계획완료일'
  - 납기일 (`planDueDate`, date): `erp.pd_plan.due_date` — 화면 항목명 '납기일'
  - 호기 납품예정일 (`planUnitDueDate`, date): `mes.wo_plan.unit_due_date` — 화면 항목명 '호기 납품예정일'. 개요 C2(맞추며 더함). 06 데이터북의 납품예정일 기본값과 `DB-DUE-UNISSUED`가 읽는다. 받을 때마다 바꾼다
  - 도면번호 (`planDrawingNo`, string): `mes.wo_plan.drawing_no` — 화면 항목명 '도면번호'. 개요 C2. 01 `md_drawing`과 잇는 값
- 관계:
  - 생산계획 품목 (`planItem`) → 품목: mes.wo_plan(item_seq) -> mes.md_item(item_seq) / erp.pd_plan(item_seq) -> erp.da_item(item_seq)
  - 생산계획 프로젝트 (`planProject`) → 프로젝트: erp.pd_plan(pjt_seq) -> erp.pj_project(pjt_seq) (조건 `t1.is_current = 1`) / mes.wo_plan(pjt_no) -> erp.pj_project(pjt_no) (조건 `t1.is_current = 1`)
  - 생산계획 호기 (`planUnit`) → 호기: erp.pd_plan(unit_seq) -> erp.pj_unit(unit_seq) / mes.wo_plan(unit_no) -> erp.pj_unit(unit_no)

### 작업지시 (`WorkOrder`)

품목 × 공정 하나에 대한 작업지시입니다. 원천은 ERP이고 MES가 받아 워크센터에 배분하고 진행합니다. 용접과 비파괴검사는 서로 다른 작업지시(공정이 다름)이고, 재작업지시는 작업구분이 `재작업`입니다. 시스템 사이에서는 작업지시번호(MES erp_wo_no = ERP wo_no)로 잇습니다.

- 대응: `mes.wo_workorder` 키 wo_seq, 업무 번호 `erp_wo_no` / `erp.pd_workorder` 키 wo_seq, 업무 번호 `wo_no`
- 같은 개체: mes.wo_workorder(erp_wo_no) -> erp.pd_workorder(wo_no)
- 속성:
  - 작업지시번호 (`woNo`, string): `mes.wo_workorder.erp_wo_no`, `erp.pd_workorder.wo_no` — 화면 항목명 '작업지시번호'. ERP 키. YYYYMMDD + 4
  - 작업지시일 (`woDate`, date): `mes.wo_workorder.wo_date`, `erp.pd_workorder.wo_date` — 화면 항목명 '작업지시일'
  - 지시수량 (`woQty`, decimal): `mes.wo_workorder.wo_qty`, `erp.pd_workorder.wo_qty` — 화면 항목명 '지시수량'
  - 납기일 (`woDueDate`, date): `mes.wo_workorder.due_date`, `erp.pd_workorder.due_date` — 화면 항목명 '납기일'
  - 작업구분 (`woWorkKind`, string): `mes.wo_workorder.work_kind` [코드 6011], `erp.pd_workorder.work_kind` [코드 6011] — 화면 항목명 '작업구분'. ERP 6011 생산계획·재작업
  - 작업지시 상태(MES) (`woStatusMes`, string): `mes.wo_workorder.status` [코드 2501] — 화면 항목명 'MES 상태'. 2501 (4.2절)
  - 작업지시 진행상태(ERP) (`woStatusErp`, string): `erp.pd_workorder.status` [코드 6012], `mes.wo_workorder.erp_status` [코드 6012] — 화면 항목명 '진행상태'. 작성·완료·취소. `취소`는 취소된 실적·공수가 붙어 지우지 못한 작업지시다(7.2절)
  - 공정 순서 (`woStepNo`, integer): `mes.wo_workorder.step_no`, `erp.pd_workorder.step_no` — 화면 항목명 '순서'. 공정흐름의 순서(10, 20 …). 재작업지시는 NULL(ERP 재작업지시의 순서는 이 칸에 넣지 않고 `rework_step`)
  - 최종공정 여부 (`woIsLastProc`, boolean): `mes.wo_workorder.is_last_proc`, `erp.pd_workorder.is_last_proc` — 화면 항목명 '최종공정'. 개요 C2
  - 중단 여부 (`woIsStopped`, boolean): `mes.wo_workorder.is_stopped`, `erp.pd_workorder.is_stopped` — 화면 항목명 '중단'. ERP 중단 여부
  - 예정 시작일(배분) (`woPlanStart`, date): `mes.wo_workorder.plan_start` — 화면 항목명 '예정 시작, 예정 종료'
  - 예정 종료일(배분) (`woPlanEnd`, date): `mes.wo_workorder.plan_end` — 화면 항목명 '예정 시작, 예정 종료'
  - 시작일시 (`woStartedAt`, dateTime): `mes.wo_workorder.started_at` — 화면 항목명 '실제 시작'. 첫 `시작` 전이 시각
  - 완료일시 (`woDoneAt`, dateTime): `mes.wo_workorder.done_at` — 화면 항목명 '완료 수신일시'
  - 양품수량 합계(ERP) (`woGoodQtySum`, decimal): `erp.pd_workorder.good_qty_sum` — 화면 항목명 '실적수량'. 양품 누계(실적 저장 때 갱신)
- 관계:
  - 작업지시의 생산계획 (`woPlan`) → 생산계획: mes.wo_workorder(plan_seq) -> mes.wo_plan(plan_seq) / erp.pd_workorder(plan_seq) -> erp.pd_plan(plan_seq) — 같은 생산계획의 작업지시들은 같은 품목의 공정들입니다(용접 작업지시와 검사 작업지시를 잇는 길).
  - 작업지시 공정 (`woProcess`) → 공정: mes.wo_workorder(proc_seq) -> mes.md_proc(proc_seq) / erp.pd_workorder(proc_seq) -> erp.pd_proc(proc_seq)
  - 작업지시 품목 (`woItem`) → 품목: mes.wo_workorder(item_seq) -> mes.md_item(item_seq) / erp.pd_workorder(item_seq) -> erp.da_item(item_seq)
  - 작업지시 프로젝트 (`woProject`) → 프로젝트: erp.pd_workorder(pjt_seq) -> erp.pj_project(pjt_seq) (조건 `t1.is_current = 1`) / mes.wo_workorder(pjt_no) -> erp.pj_project(pjt_no) (조건 `t1.is_current = 1`)
  - 작업지시 호기 (`woUnit`) → 호기: erp.pd_workorder(unit_seq) -> erp.pj_unit(unit_seq) / mes.wo_workorder(unit_no) -> erp.pj_unit(unit_no)
  - 작업지시 WBS 작업 (`woTask`) → WBS 작업: mes.wo_workorder(wbs_key) -> pms.wb_task(task_key) / erp.pd_workorder(pjt_seq, wbs_key) -> erp.pj_wbs(pjt_seq, wbs_key)
  - 원 작업지시 (`reworkOf`) → 작업지시: mes.wo_workorder(orig_wo_seq) -> mes.wo_workorder(wo_seq) / erp.pd_workorder(orig_wo_seq) -> erp.pd_workorder(wo_seq) — 재작업지시가 가리키는 원래 작업지시입니다.
  - 재작업지시의 부적합 (`woNcr`) → 부적합(NCR): mes.wo_workorder(ncr_seq) -> mes.nc_ncr(ncr_seq) — 부적합 처리로 만든 재작업지시가 가리키는 부적합입니다.

### 공정 (`Process`)

절단·성형·조립·용접·열처리·비파괴검사 같은 공정입니다. 공정코드(proc_cd, P10~P90)로 시스템 사이를 잇습니다.

- 대응: `mes.md_proc` 키 proc_seq, 업무 번호 `proc_cd` / `erp.pd_proc` 키 proc_seq, 업무 번호 `proc_cd`
- 같은 개체: mes.md_proc(proc_cd) -> erp.pd_proc(proc_cd)
- 속성:
  - 공정코드 (`procCode`, string): `mes.md_proc.proc_cd`, `erp.pd_proc.proc_cd` — 화면 항목명 '공정코드'. P10~P90 (ERP 04 3.3절)
  - 공정명 (`procName`, string): `mes.md_proc.proc_name`, `erp.pd_proc.proc_name` — 화면 항목명 '공정명'
  - 공정검사 여부 (`isProcInsp`, boolean): `mes.md_proc.is_proc_insp`, `erp.pd_proc.is_proc_insp` — 화면 항목명 '공정검사여부'

### 생산실적 (`WorkResult`)

POP에서 작업지시 하나를 한 번 시작해 종료한 공정실적입니다. 실적번호(`WR`+작업일+4자리)는 MES가 붙이고 ERP 생산실적에 같은 번호로 갑니다. 양품·불량 수량, 작업시간·공수가 있습니다.

- 대응: `mes.pp_result` 키 result_seq, 업무 번호 `result_no` / `erp.pd_work_result` 키 result_seq, 업무 번호 `result_no`
- 같은 개체: mes.pp_result(result_no) -> erp.pd_work_result(result_no)
- 속성:
  - 실적번호 (`resultNo`, string): `mes.pp_result.result_no`, `erp.pd_work_result.result_no` — 화면 항목명 '실적번호'. `WR` + 작업일 YYYYMMDD + 4(01 `next_no('PP_RESULT', 작업일)`). 시작 때 채번, 바뀌지 않는다
  - 작업일 (`workDate`, date): `mes.pp_result.work_date`, `erp.pd_work_result.work_date` — 화면 항목명 '작업일'. 시작 시각의 근무일(01 `shift_of`). 야간은 시작한 날
  - 생산수량 (`prodQty`, decimal): `mes.pp_result.prod_qty`, `erp.pd_work_result.prod_qty` — 화면 항목명 '생산수량'. 양품 + 불량
  - 양품수량 (`goodQty`, decimal): `mes.pp_result.good_qty`, `erp.pd_work_result.good_qty` — 화면 항목명 '양품수량'
  - 불량수량 (`badQty`, decimal): `mes.pp_result.bad_qty`, `erp.pd_work_result.bad_qty` — 화면 항목명 '불량수량'. 폐기된 단품만(개요 4.3절)
  - 작업시간(분) (`workMin`, integer): `mes.pp_result.work_min`, `erp.pd_work_result.work_min` — 화면 항목명 '작업시간(분)'. 종료 − 시작 − 휴게 − 정지
  - 작업공수(시간) (`laborHr`, decimal): `mes.pp_result.labor_hr`, `erp.pd_work_result.labor_hr` — 화면 항목명 '작업공수'. 사람별 작업시간 합 ÷ 60 (시간)
  - 작업인원 (`workerCnt`, integer): `mes.pp_result.worker_cnt`, `erp.pd_work_result.worker_cnt` — 화면 항목명 '작업인원'. 작업자 행의 서로 다른 사람 수
  - 실적상태 (`resultStatus`, string): `mes.pp_result.status` [코드 3501] — 화면 항목명 '실적상태'. `3501` 작업중·종료·취소
  - 공정완료 여부 (`isProcDone`, boolean): `mes.pp_result.is_proc_done`, `erp.pd_work_result.is_proc_done` — 화면 항목명 '공정완료'. 7.6절
  - 생산 Lot 번호 (`resultLotNo`, string): `mes.pp_result.lot_no`, `erp.pd_work_result.lot_no` — 화면 항목명 'LotNo'. 생산 LotNo(복사, IF-MES-03)
- 관계:
  - 실적의 작업지시 (`resultOfWo`) → 작업지시: mes.pp_result(wo_seq) -> mes.wo_workorder(wo_seq) / erp.pd_work_result(wo_seq) -> erp.pd_workorder(wo_seq)
  - 대표 작업자 (`resultRepWorker`) → 직원: mes.pp_result(rep_worker_seq) -> mes.md_worker(worker_seq)
  - 불량유형 (`resultDefectType`) → 결함 종류(불량유형): mes.pp_result(defect_type_seq) -> mes.md_defect_type(defect_type_seq) / erp.pd_work_result(defect_type_seq) -> erp.qc_defect_type(defect_type_seq)

## 용접·검사·부적합

### 용접부(이음) (`WeldJoint`)

이음 일람표에 등록된 용접 이음 하나입니다. 상태(미착수·취부·용접·검사대기·합격·불합격·보수)는 MES 용접관리가 정합니다. 처음 용접은 차수 R0이고 보수할 때마다 차수(repair_rev)가 늘어납니다. 잘못 등록했거나 잘라 낸 이음은 상태가 아니라 무효 표시(is_void)로 남습니다.

- 대응: `mes.wd_joint` 키 joint_seq, 업무 번호 `joint_no`
- 속성:
  - 이음번호 (`jointNo`, string): `mes.wd_joint.joint_no` — 화면 항목명 '이음번호'. 01 `next_no('WD_JOINT', parent = 품목 약호 + "-" + 이음유형 약호)`
  - 이음 상태 (`jointStatus`, string): `mes.wd_joint.status` [코드 4504] — 화면 항목명 '이음상태'. `4504`
  - 보수 차수(지금 차수) (`repairRev`, integer): `mes.wd_joint.repair_rev` — 0이면 처음 용접(R0)이고 보수할 때마다 1씩 늘어납니다.
  - 무효 여부 (`isVoid`, boolean): `mes.wd_joint.is_void` — 화면 항목명 '무효'
  - 위치 (`jointLocation`, string): `mes.wd_joint.location` — 화면 항목명 '위치'. 도면·weld map의 위치 번호
  - 용접 자세 (`weldPosition`, string): `mes.wd_joint.weld_position` — 화면 항목명 '자세'. 예 `5G`
  - 두께(mm) (`thicknessMm`, decimal): `mes.wd_joint.thk_mm` — 화면 항목명 '외경, 두께'
  - 외경(mm) (`outerDiaMm`, decimal): `mes.wd_joint.od_mm` — 화면 항목명 '외경, 두께'
  - 도면번호 (`jointDrawingNo`, string): `mes.wd_joint.drawing_no` — 화면 항목명 '도면번호, 시트'
  - 취부일시 (`fitupAt`, dateTime): `mes.wd_joint.fitup_at` — 화면 항목명 '취부일시, 용접 완료일시'. 현재 차수
  - 용접 완료일시 (`weldedAt`, dateTime): `mes.wd_joint.welded_at` — 화면 항목명 '취부일시, 용접 완료일시'. 현재 차수
  - PWHT 필요 여부 (`pwhtRequired`, boolean): `mes.wd_joint.pwht_req` — 화면 항목명 'PWHT 요구'. 조합에서, 용접관리가 고칠 수 있음
  - PWHT 완료일시 (`pwhtDoneAt`, dateTime): `mes.wd_joint.pwht_done_at` — 화면 항목명 'PWHT 반영일시'. 보수로 풀리면 NULL
  - 모재 A 용해번호 (`baseAHeat`, string): `mes.wd_joint.base_a_heat` — 화면 항목명 '용해번호 A·B'. 복사
  - 모재 B 용해번호 (`baseBHeat`, string): `mes.wd_joint.base_b_heat` — 화면 항목명 '용해번호 A·B'. 복사
  - 모재 A 구분 (`baseAKind`, string): `mes.wd_joint.base_a_kind` [코드 3515] — 화면 항목명 '모재 A·B 구분'. 03 `3515` 피스·식별표·생산Lot
  - 모재 A 번호 (`baseANo`, string): `mes.wd_joint.base_a_no` — 화면 항목명 '모재 A·B 번호'. 피스 번호 등 복사
  - 모재 B 번호 (`baseBNo`, string): `mes.wd_joint.base_b_no` — 화면 항목명 '모재 A·B 번호'. 피스 번호 등 복사
  - 마지막 검사번호 (`lastInspNo`, string): `mes.wd_joint.last_insp_no` — 화면 항목명 '최근 검사번호'. 05
- 관계:
  - 이음의 용접 작업지시 (`jointWorkOrder`) → 작업지시: mes.wd_joint(wo_seq) -> mes.wo_workorder(wo_seq) — 처음 용접(R0)의 작업지시입니다. 보수 용접의 작업지시는 보수(wd_repair.rework_wo_seq)에 있습니다.
  - 이음의 품목 (`jointItem`) → 품목: mes.wd_joint(item_seq) -> mes.md_item(item_seq) — 이음이 있는 제작 품목(모듈)입니다.
  - 이음의 WPS 개정 (`jointWps`) → WPS(용접절차서) 개정: mes.wd_joint(wps_rev_seq) -> mes.wd_wps_rev(wps_rev_seq)
  - 이음의 프로젝트 (`jointProject`) → 프로젝트: mes.wd_joint(pjt_no) -> erp.pj_project(pjt_no) (조건 `t1.is_current = 1`)
  - 이음의 호기 (`jointUnit`) → 호기: mes.wd_joint(unit_no) -> erp.pj_unit(unit_no) / mes.wd_joint(unit_no) -> pms.mf_unit(erp_unit_no)
  - 모재 피스 (`jointBasePiece`) → 피스: mes.wd_joint(base_a_seq) -> mes.mt_piece(piece_seq) (조건 `t0.base_a_kind = '3515001'`) / mes.wd_joint(base_b_seq) -> mes.mt_piece(piece_seq) (조건 `t0.base_b_kind = '3515001'`) — 모재 A·B 중 구분이 `피스`인 쪽이 가리키는 피스입니다.
  - 모재 식별표 (`jointBaseTag`) → 식별표: mes.wd_joint(base_a_seq) -> mes.mt_idtag(tag_seq) (조건 `t0.base_a_kind = '3515002'`) / mes.wd_joint(base_b_seq) -> mes.mt_idtag(tag_seq) (조건 `t0.base_b_kind = '3515002'`) — 모재 A·B 중 구분이 `식별표`인 쪽이 가리키는 식별표입니다.
  - 열린 보수 (`jointOpenRepair`) → 보수: mes.wd_joint(repair_seq) -> mes.wd_repair(repair_seq) — 지금 열려 있는 보수 차수입니다. 보수 차수의 판정이 닫히면 비워집니다.

### 용접 기록 (`WeldRecord`)

이음 × 차수 하나의 용접 기록입니다. 첫 패스에서 시작하고 용접 완료(육안 자주검사 합격) 때 완료됩니다. 취소된 기록은 상태가 `취소`입니다.

- 대응: `mes.wd_weld` 키 weld_seq
- 속성:
  - 차수 (`weldRepairRev`, integer): `mes.wd_weld.repair_rev` — 화면 항목명 '차수'
  - 용접기록 상태 (`weldStatus`, string): `mes.wd_weld.status` [코드 4522] — 화면 항목명 '용접기록상태'. `4522` 진행·완료·취소
  - 시작일시 (`weldStartedAt`, dateTime): `mes.wd_weld.started_at` — 화면 항목명 '시작'. 첫 패스(가용접 포함)
  - 완료일시 (`weldDoneAt`, dateTime): `mes.wd_weld.done_at` — 화면 항목명 '완료일시, 완료한 사람'. P04-04
  - 육안 판정 (`vtJudge`, string): `mes.wd_weld.vt_judge` [코드 6034] — 화면 항목명 '육안 판정'. ERP `6034`
- 관계:
  - 용접 기록의 이음 (`weldOfJoint`) → 용접부(이음): mes.wd_weld(joint_seq) -> mes.wd_joint(joint_seq)
  - 용접 기록의 작업지시 (`weldWorkOrder`) → 작업지시: mes.wd_weld(wo_seq) -> mes.wo_workorder(wo_seq)

### 용접 패스 (`WeldPass`)

용접 기록의 패스(가용접·루트·필러·캡) 한 줄입니다. 패스마다 용접한 용접사, 프로세스, WPS 개정, 예열·층간 온도가 남습니다. 어느 용접사가 어느 이음을 용접했는지는 패스로 압니다.

- 대응: `mes.wd_weld_pass` 키 pass_seq
- 속성:
  - 패스 번호 (`passNo`, integer): `mes.wd_weld_pass.pass_no` — 화면 항목명 '패스 번호'. 이음·차수 안에서 0(가용접)부터
  - 층구분 (`layerKind`, string): `mes.wd_weld_pass.layer_kind` [코드 4505] — 화면 항목명 '층'. `4505`
  - 용접 프로세스 (`weldProcess`, string): `mes.wd_weld_pass.process` [코드 4501] — 화면 항목명 '프로세스'. WPS 층의 값
  - 예열 온도(°C) (`preheatC`, integer): `mes.wd_weld_pass.preheat_c` — 화면 항목명 '예열, 층간'. 측정값
  - 층간 온도(°C) (`interpassC`, integer): `mes.wd_weld_pass.interpass_c` — 화면 항목명 '예열, 층간'. 측정값
  - 시작일시 (`passStartAt`, dateTime): `mes.wd_weld_pass.start_at` — 화면 항목명 '시작, 끝'
  - 종료일시 (`passEndAt`, dateTime): `mes.wd_weld_pass.end_at` — 화면 항목명 '시작, 끝'
  - 패스 상태 (`passStatus`, string): `mes.wd_weld_pass.status` [코드 4523] — 화면 항목명 '패스상태'. `4523`
- 관계:
  - 패스의 용접 기록 (`passOfWeld`) → 용접 기록: mes.wd_weld_pass(weld_seq) -> mes.wd_weld(weld_seq)
  - 패스 용접사 (`passWelder`) → 용접사: mes.wd_weld_pass(welder_seq) -> mes.wd_welder(welder_seq)
  - 패스의 WPS 개정 (`passWps`) → WPS(용접절차서) 개정: mes.wd_weld_pass(wps_rev_seq) -> mes.wd_wps_rev(wps_rev_seq)
  - 패스의 생산실적 (`passResult`) → 생산실적: mes.wd_weld_pass(result_seq) -> mes.pp_result(result_seq)

### 용접사 (`Welder`)

스탬프 번호를 받은 용접사입니다. 사람 정보는 MES 작업자(worker_seq)에 있습니다.

- 대응: `mes.wd_welder` 키 welder_seq, 업무 번호 `stamp_no`
- 속성:
  - 스탬프 번호 (`stampNo`, string): `mes.wd_welder.stamp_no` — 화면 항목명 '스탬프'. 예 `W-07`. 이음 옆 각인·표시(B-2-3)
  - 용접사 상태 (`welderStatus`, string): `mes.wd_welder.status` [코드 4517] — 화면 항목명 '용접사상태'. `4517` 사용·정지
  - 등록일 (`welderRegisteredAt`, date): `mes.wd_welder.registered_at` — 화면 항목명 '등록일'
- 관계:
  - 용접사인 직원 (`welderPerson`) → 직원: mes.wd_welder(worker_seq) -> mes.md_worker(worker_seq)

### WPS(용접절차서) 개정 (`WPS`)

용접절차서의 개정 하나입니다. WPS 번호는 머리(wd_wps)에, 개정 번호·상태·유효일은 개정(wd_wps_rev)에 있습니다. 이음과 패스는 개정을 가리킵니다.

- 대응: `mes.wd_wps_rev` 키 wps_rev_seq, 머리 `mes.wd_wps`(wps_seq = wps_seq)
- 속성:
  - WPS 번호 (`wpsNo`, string): `mes.wd_wps.wps_no`
  - WPS 제목 (`wpsTitle`, string): `mes.wd_wps.title`
  - 개정 번호 (`wpsRevNo`, string): `mes.wd_wps_rev.rev_no` — 화면 항목명 'Rev'. 예 `2`
  - 개정 상태 (`wpsRevStatus`, string): `mes.wd_wps_rev.status` [코드 1510] — 화면 항목명 '상태'. 01 `1510`
  - 유효일 (`wpsEffectiveDate`, date): `mes.wd_wps_rev.effective_date` — 화면 항목명 '시행일'
  - 용접 프로세스 (`wpsProcesses`, string): `mes.wd_wps_rev.processes` — 화면 항목명 '프로세스'. 층에서 모음

### 검사항목 (`InspectionItem`)

RT·UT·PT·MT 같은 비파괴검사와 치수·외관 같은 검사의 항목입니다. 검사항목코드(insp_item_cd)로 ERP와 MES를 잇습니다.

- 대응: `mes.md_insp_item` 키 insp_item_seq, 업무 번호 `insp_item_cd` / `erp.qc_insp_item` 키 insp_item_seq, 업무 번호 `insp_item_cd`
- 같은 개체: mes.md_insp_item(insp_item_cd) -> erp.qc_insp_item(insp_item_cd)
- 속성:
  - 검사항목코드 (`inspItemCode`, string): `mes.md_insp_item.insp_item_cd`, `erp.qc_insp_item.insp_item_cd` — RT·UT·PT·MT 같은 값입니다.
  - 검사항목명 (`inspItemName`, string): `mes.md_insp_item.insp_item_name`, `erp.qc_insp_item.insp_item_name` — 화면 항목명 '검사항목명'
  - 검사방법 (`inspMethod`, string): `mes.md_insp_item.method` — 화면 항목명 '검사방법'. VT, PT, MT, RT, UT, 치수 등

### 검사 요구 (`InspectionRequirement`)

이음 × 차수 × 검사항목 × 검사시점마다 해야 할 검사 한 줄입니다. 이음유형의 비파괴검사 요구에서 생기고, 검사가 확정되면 그 판정(합격·불합격·보류·면제)이 여기에 반영됩니다. `대기`·`보류`가 남아 있으면 아직 그 검사를 마치지 않은 것입니다.

- 대응: `mes.wd_joint_nde` 키 nde_seq
- 속성:
  - 차수 (`reqRepairRev`, integer): `mes.wd_joint_nde.repair_rev` — 화면 항목명 '차수'. 차수마다 따로
  - 검사 범위(%) (`extentPct`, decimal): `mes.wd_joint_nde.extent_pct` — 화면 항목명 '범위(%)'. 100 = 전수
  - 검사시점 (`reqStage`, string): `mes.wd_joint_nde.stage` [코드 4508] — 화면 항목명 '시점'. `4508` 용접뒤·PWHT뒤
  - 검사 요구 상태 (`reqStatus`, string): `mes.wd_joint_nde.req_status` [코드 4509] — 화면 항목명 '상태'. `4509`
  - 판정 반영일시 (`reqJudgedAt`, dateTime): `mes.wd_joint_nde.judged_at` — 화면 항목명 '반영일시'
  - 반영한 검사번호 (`reqInspNo`, string): `mes.wd_joint_nde.insp_no` — 화면 항목명 '검사번호'. 예 `QI-2026-00118`
  - 추가 요구 여부 (`isExtra`, boolean): `mes.wd_joint_nde.is_extra` — 화면 항목명 '추가 검사'. 요구에 없던 방법을 05가 검사해 생긴 행
  - 생긴 곳 (`reqSrcNote`, string): `mes.wd_joint_nde.src_note` — 화면 항목명 '생긴 곳'. 일람표, 보수 복사, 추가
- 관계:
  - 검사 요구의 이음 (`reqOfJoint`) → 용접부(이음): mes.wd_joint_nde(joint_seq) -> mes.wd_joint(joint_seq)
  - 검사 요구의 검사항목 (`reqInspItem`) → 검사항목: mes.wd_joint_nde(insp_item_seq) -> mes.md_insp_item(insp_item_seq)
  - 판정을 반영한 검사 (`reqInspection`) → 검사: mes.wd_joint_nde(insp_seq) -> mes.qi_insp(insp_seq)
  - 검사 요구 상태 값 (`reqJudgement`) → 판정: mes.wd_joint_nde(req_status) -> mes.sy_code(code_cd)

### 검사 (`Inspection`)

검사 기록 하나(검사주체 하나)입니다. 공정검사·비파괴검사·서류검토 같은 검사형태가 있고, 작성 → 확정 순서로 갑니다. 판정은 확정된 기록만 다른 시스템(ERP·PMS)으로 갑니다. 같은 검사는 검사번호(insp_no)로 잇습니다.

- 대응: `mes.qi_insp` 키 insp_seq, 업무 번호 `insp_no` / `erp.qc_proc_insp` 키 proc_insp_seq, 업무 번호 `mes_insp_no` / `pms.mf_insp` 키 insp_seq, 업무 번호 `insp_no`
- 같은 개체: mes.qi_insp(insp_no) -> erp.qc_proc_insp(mes_insp_no)
- 같은 개체: mes.qi_insp(insp_no) -> pms.mf_insp(insp_no)
- 속성:
  - 검사번호 (`inspNo`, string): `mes.qi_insp.insp_no`, `erp.qc_proc_insp.mes_insp_no`, `pms.mf_insp.insp_no` — 화면 항목명 '검사번호'. `QI-2026-00118`
  - 검사일 (`inspDate`, date): `mes.qi_insp.insp_date`, `erp.qc_proc_insp.insp_date`, `pms.mf_insp.insp_date` — 화면 항목명 '검사일'
  - 검사형태 (`inspForm`, string): `mes.qi_insp.insp_form` [코드 5512] — 화면 항목명 '검사형태'. `5512`
  - 검사방식 (`inspMode`, string): `mes.qi_insp.mode` [코드 5511] — 화면 항목명 '검사방식'. `5511`
  - 검사시점(초물·중물·종물) (`inspStage`, string): `mes.qi_insp.stage` [코드 5510] — 화면 항목명 '검사시점'. `5510`
  - 검사 판정 (`inspJudge`, string): `mes.qi_insp.judge` [코드 6034], `erp.qc_proc_insp.insp_judge` [코드 6034], `pms.mf_insp.judge_cd` [코드 5002] — 화면 항목명 '판정'. ERP `6034`. 항목 판정에서 계산(하나라도 불합격 → 불합격, 아니고 보류 → 보류, 모두 합격 → 합격)
  - 검사기록 상태 (`inspStatus`, string): `mes.qi_insp.status` [코드 5509] — 화면 항목명 '상태'. `5509`
  - 확정일시 (`inspConfirmedAt`, dateTime): `mes.qi_insp.confirmed_at` — 화면 항목명 '확정자, 확정일시'
  - 성적서번호 (`inspReportNo`, string): `mes.qi_insp.report_no`, `erp.qc_proc_insp.report_no`, `pms.mf_insp.report_no` — 화면 항목명 '성적서번호'. 기본 검사번호
  - 보수 차수 (`inspRepairRev`, integer): `mes.qi_insp.repair_rev`, `erp.qc_proc_insp.repair_rev`, `pms.mf_insp.repair_rev` — 화면 항목명 '보수 차수'. 대상 이음 차수의 최댓값. 이음이 없으면 0
  - 검사주체 (`inspParty`, string): `mes.qi_insp.insp_party` [코드 6032], `erp.qc_proc_insp.insp_party` [코드 6032] — 화면 항목명 '검사주체'. ERP `6032`. 기록 하나에 주체 하나(C4)
  - 입회구분 (`witnessKind`, string): `mes.qi_insp.witness_kind` [코드 6033], `erp.qc_proc_insp.witness_kind` [코드 6033] — 화면 항목명 '입회구분'. ERP `6033`(포인트구분의 추가 열에서)
  - 검사종류(ERP) (`erpInspKind`, string): `erp.qc_proc_insp.insp_kind` [코드 6031] — 화면 항목명 '검사종류'. IF-MES-07의 검사종류(6031). MES는 `공정검사`로 보낸다
  - 항목 판정(ERP) (`erpItemJudge`, string): `erp.qc_proc_insp.item_judge` [코드 6034] — 화면 항목명 '항목판정'. 합격·불합격·보류
- 관계:
  - 검사한 작업지시 (`inspWorkOrder`) → 작업지시: mes.qi_insp(wo_seq) -> mes.wo_workorder(wo_seq) / erp.qc_proc_insp(wo_seq) -> erp.pd_workorder(wo_seq)
  - 검사의 생산계획 (`inspPlan`) → 생산계획: mes.qi_insp(plan_seq) -> mes.wo_plan(plan_seq)
  - 검사 공정 (`inspProcess`) → 공정: mes.qi_insp(proc_seq) -> mes.md_proc(proc_seq) / erp.qc_proc_insp(proc_seq) -> erp.pd_proc(proc_seq)
  - 검사자 (`inspInspector`) → 직원: mes.qi_insp(inspector_seq) -> mes.md_worker(worker_seq) (조건 `t0.insp_party = '6032001'`) — 검사주체가 `자체`일 때의 검사자(MES 작업자)입니다.
  - 검사에서 발행한 첫 부적합 (`inspFirstNcr`) → 부적합(NCR): mes.qi_insp(ncr_seq) -> mes.nc_ncr(ncr_seq)
  - 검사 판정 값 (`inspJudgement`) → 판정: mes.qi_insp(judge) -> mes.sy_code(code_cd) / erp.qc_proc_insp(insp_judge) -> erp.sy_minor_code(minor_cd) / pms.mf_insp(judge_cd) -> pms.sy_code(code_cd)
  - 검사항목(ERP 검사 줄) (`inspInspItem`) → 검사항목: erp.qc_proc_insp(insp_item_seq) -> erp.qc_insp_item(insp_item_seq) — ERP 공정검사는 검사항목마다 한 줄입니다.
  - 검사 프로젝트 (`inspProject`) → 프로젝트: mes.qi_insp(pjt_no) -> erp.pj_project(pjt_no) (조건 `t1.is_current = 1`) / pms.mf_insp(pjt_seq) -> pms.pj_project(pjt_seq)
  - 검사 호기 (`inspUnit`) → 호기: mes.qi_insp(unit_no) -> erp.pj_unit(unit_no) / pms.mf_insp(unit_seq) -> pms.mf_unit(unit_seq)
  - 비파괴검사의 검사항목 (`ndeInspItem`) → 검사항목: mes.qi_insp(insp_seq) -> mes.qi_nde(insp_seq) → mes.qi_nde(insp_item_seq) -> mes.md_insp_item(insp_item_seq) — 비파괴검사 기록의 검사항목(RT·UT 등)입니다. 비파괴검사 머리(qi_nde)를 거칩니다.

### 검사 이음(이음별 판독) (`NdeJointResult`)

비파괴검사 기록 하나 안의 이음별 결과입니다. 필름·디지털 매체 번호, 판독 결과(미판독·합격·불합격), 결함 종류와 위치·크기가 있습니다.

- 대응: `mes.qi_nde_joint` 키 insp_seq, joint_seq, repair_rev, 업무 번호 `joint_no`
- 속성:
  - 이음번호 (`ndeJointNo`, string): `mes.qi_nde_joint.joint_no` — 화면 항목명 '이음번호'. 그때의 값(글)
  - 차수 (`ndeRepairRev`, integer): `mes.qi_nde_joint.repair_rev` — 화면 항목명 '차수'
  - 검사시점 (`ndeStage`, string): `mes.qi_nde_joint.stage` [코드 4508] — 화면 항목명 '시점'. 04 `4508`
  - 판독결과 (`ndeJudge`, string): `mes.qi_nde_joint.judge` [코드 5514] — 화면 항목명 '판독결과'. `5514`
  - 필름·매체 번호 (`mediaNo`, string): `mes.qi_nde_joint.media_no` — 화면 항목명 '필름·영상 번호'. 예 `017-1,017-2`
  - 촬영일시 (`shotAt`, dateTime): `mes.qi_nde_joint.shot_at` — 화면 항목명 '촬영 일시'
  - 판독일시 (`readAt`, dateTime): `mes.qi_nde_joint.read_at` — 화면 항목명 '판독일시'
  - 지시 위치 (`indLocation`, string): `mes.qi_nde_joint.ind_location` — 화면 항목명 '지시 위치'
  - 지시 크기(mm) (`indSizeMm`, decimal): `mes.qi_nde_joint.ind_size_mm` — 화면 항목명 '크기(mm)'
- 관계:
  - 판독 결과의 검사 (`ndeOfInspection`) → 검사: mes.qi_nde_joint(insp_seq) -> mes.qi_insp(insp_seq)
  - 판독한 이음 (`ndeJoint`) → 용접부(이음): mes.qi_nde_joint(joint_seq) -> mes.wd_joint(joint_seq)
  - 판독 결함 종류 (`ndeDefectType`) → 결함 종류(불량유형): mes.qi_nde_joint(defect_type_seq) -> mes.md_defect_type(defect_type_seq)
  - 판독결과 값 (`ndeJudgement`) → 판정: mes.qi_nde_joint(judge) -> mes.sy_code(code_cd)

### 판정 (`Judgement`)

검사·판독의 결과 값입니다. 따로 테이블이 없고 코드표의 값입니다(검사 판정 6034, 이음별 판독결과 5514, 검사 요구 상태 4509, PMS 검사 판정 5002). 값은 codes.toml에 있습니다.

- 대응: `mes.sy_code` 키 code_cd, 업무 번호 `code_name`, 조건 `major_cd IN ('6034','5514','4509')` / `erp.sy_minor_code` 키 minor_cd, 업무 번호 `minor_name`, 조건 `major_cd = '6034'` / `pms.sy_code` 키 code_cd, 업무 번호 `code_name`, 조건 `major_cd = '5002'`
- 속성:
  - 판정 이름 (`judgementName`, string): `mes.sy_code.code_name`, `erp.sy_minor_code.minor_name`, `pms.sy_code.code_name` — 화면 항목명 '소분류명'. 코드가 이름으로 찾는다(`code(major, name)`)

### 결함 종류(불량유형) (`DefectType`)

균열·기공·융합불량 같은 결함(불량) 유형입니다. 원천은 ERP이고 MES는 같은 불량유형코드로 받습니다. 판독 결과·부적합·불량 실적이 가리킵니다.

- 대응: `mes.md_defect_type` 키 defect_type_seq, 업무 번호 `defect_type_cd` / `erp.qc_defect_type` 키 defect_type_seq, 업무 번호 `defect_type_cd`
- 같은 개체: mes.md_defect_type(defect_type_cd) -> erp.qc_defect_type(defect_type_cd)
- 속성:
  - 불량유형코드 (`defectTypeCode`, string): `mes.md_defect_type.defect_type_cd`, `erp.qc_defect_type.defect_type_cd`
  - 불량유형명 (`defectTypeName`, string): `mes.md_defect_type.defect_type_name`, `erp.qc_defect_type.defect_type_name`
- 관계:
  - 불량유형의 검사항목 (`defectInspItem`) → 검사항목: mes.md_defect_type(insp_item_seq) -> mes.md_insp_item(insp_item_seq) / erp.qc_defect_type(insp_item_seq) -> erp.qc_insp_item(insp_item_seq)

### 부적합(NCR) (`NonConformance`)

검사 불합격 등으로 발행하는 부적합 보고서입니다. 주인은 MES이고 ERP·PMS는 부적합번호(ncr_no)로 받습니다. 처리유형(재작업·보수·특채·폐기)을 정하고 처리 뒤 종결합니다. MES 초안은 번호와 상태가 아직 없습니다.

- 대응: `mes.nc_ncr` 키 ncr_seq, 업무 번호 `ncr_no` / `erp.qc_ncr` 키 ncr_seq, 업무 번호 `ncr_no` / `pms.mf_ncr` 키 ncr_seq, 업무 번호 `ncr_no`
- 같은 개체: mes.nc_ncr(ncr_no) -> erp.qc_ncr(ncr_no)
- 같은 개체: mes.nc_ncr(ncr_no) -> pms.mf_ncr(ncr_no)
- 속성:
  - 부적합번호 (`ncrNo`, string): `mes.nc_ncr.ncr_no`, `erp.qc_ncr.ncr_no`, `pms.mf_ncr.ncr_no` — 화면 항목명 '부적합번호'. 초안은 NULL
  - 발행일 (`ncrIssueDate`, date): `mes.nc_ncr.issue_date`, `erp.qc_ncr.issue_date`, `pms.mf_ncr.issue_date` — 화면 항목명 '발행일'
  - 부적합 상태 (`ncrStatus`, string): `mes.nc_ncr.status` [코드 6036], `erp.qc_ncr.status` [코드 6036], `pms.mf_ncr.status_cd` [코드 5004] — 화면 항목명 '상태'. ERP `6036`. 초안은 NULL
  - 세부 진행 (`ncrDetailStep`, string): `mes.nc_ncr.detail_step` [코드 5515] — 화면 항목명 '세부 진행'. `5515`
  - 처리유형 (`ncrDispKind`, string): `mes.nc_ncr.disp_kind` [코드 6035], `erp.qc_ncr.disp_kind` [코드 6035], `pms.mf_ncr.disp_kind_cd` [코드 5003] — 화면 항목명 '처리유형'. ERP `6035`. 품질책임자 결정
  - 발견경로 (`ncrFoundVia`, string): `mes.nc_ncr.found_via` [코드 5517] — 화면 항목명 '발견경로'. `5517`
  - 부적합 내용 (`ncrContent`, string): `mes.nc_ncr.content`, `erp.qc_ncr.content`, `pms.mf_ncr.content` — 화면 항목명 '부적합 내용'
  - 대상 (`ncrTargetText`, string): `mes.nc_ncr.target_text`, `erp.qc_ncr.target_desc`, `pms.mf_ncr.target_desc` — 화면 항목명 '대상'. 대상 행에서 만든 글(예 "원주 용접부 HPEV-CW-017"). ERP `qc_ncr.target_desc`
  - 수량 (`ncrQty`, decimal): `mes.nc_ncr.qty`, `erp.qc_ncr.qty`, `pms.mf_ncr.qty` — 화면 항목명 '대상수량'
  - 결함 차수 (`ncrRepairRev`, integer): `mes.nc_ncr.repair_rev`, `erp.qc_ncr.repair_rev`, `pms.mf_ncr.repair_rev` — 화면 항목명 '보수 차수'. 보수·재작업일 때
  - 종결일 (`ncrClosedDate`, date): `mes.nc_ncr.closed_date`, `erp.qc_ncr.closed_date`, `pms.mf_ncr.closed_date` — 화면 항목명 '종결일'
  - 미결 여부(PMS) (`ncrIsOpen`, boolean): `pms.mf_ncr.is_open` — 미결 여부. 5004 플래그로 채운다. 모르는 상태값이면 미결로 둔다
- 관계:
  - 발견 검사 (`ncrFoundInspection`) → 검사: mes.nc_ncr(found_insp_seq) -> mes.qi_insp(insp_seq) / erp.qc_ncr(found_insp_no) -> erp.qc_proc_insp(mes_insp_no) / pms.mf_ncr(pjt_seq, found_insp_no) -> pms.mf_insp(pjt_seq, insp_no) — 부적합을 발견한 검사입니다.
  - 부적합 불량유형 (`ncrDefectType`) → 결함 종류(불량유형): mes.nc_ncr(defect_type_seq) -> mes.md_defect_type(defect_type_seq) / erp.qc_ncr(defect_type_seq) -> erp.qc_defect_type(defect_type_seq)
  - 결함 작업지시 (`ncrWorkOrder`) → 작업지시: mes.nc_ncr(wo_seq) -> mes.wo_workorder(wo_seq) / erp.qc_ncr(wo_seq) -> erp.pd_workorder(wo_seq)
  - 재작업지시 (`ncrReworkWo`) → 작업지시: mes.nc_ncr(rework_wo_seq) -> mes.wo_workorder(wo_seq) / erp.qc_ncr(rework_wo_seq) -> erp.pd_workorder(wo_seq)
  - 부적합 대상 이음 (`ncrTargetJoint`) → 용접부(이음): mes.nc_ncr(ncr_seq) -> mes.nc_ncr_target(ncr_seq) → mes.nc_ncr_target(joint_seq) -> mes.wd_joint(joint_seq) — 부적합 대상(nc_ncr_target) 중 구분이 `이음`인 줄의 이음입니다.
  - 부적합 프로젝트 (`ncrProject`) → 프로젝트: mes.nc_ncr(pjt_no) -> erp.pj_project(pjt_no) (조건 `t1.is_current = 1`) / erp.qc_ncr(pjt_seq) -> erp.pj_project(pjt_seq) (조건 `t1.is_current = 1`) / pms.mf_ncr(pjt_seq) -> pms.pj_project(pjt_seq)
  - 부적합 호기 (`ncrUnit`) → 호기: mes.nc_ncr(unit_no) -> erp.pj_unit(unit_no) / pms.mf_ncr(unit_seq) -> pms.mf_unit(unit_seq)

### 보수 (`Repair`)

불합격 이음을 고치는 보수 한 차수(R1, R2 …)입니다. 부적합과 재작업지시에 이어지고, 보수 용접은 그 차수의 용접 기록이 됩니다.

- 대응: `mes.wd_repair` 키 repair_seq
- 속성:
  - 보수 차수 (`repairRepairRev`, integer): `mes.wd_repair.repair_rev` — 화면 항목명 '차수'. 1, 2, …
  - 보수 상태 (`repairStatus`, string): `mes.wd_repair.status` [코드 4510] — 화면 항목명 '보수상태'. `4510`
  - 보수 시작일시 (`repairOpenedAt`, dateTime): `mes.wd_repair.opened_at` — 화면 항목명 '열린 일시'. `joint_start_repair`
  - 보수 종료일시 (`repairClosedAt`, dateTime): `mes.wd_repair.closed_at` — 화면 항목명 '닫은 일시'. 합격·불합격·취소
  - 보수 한도 초과 여부 (`repairOverLimit`, boolean): `mes.wd_repair.over_limit` — 화면 항목명 '한도 초과'. 차수 > `wd.repair_max`
- 관계:
  - 보수의 이음 (`repairOfJoint`) → 용접부(이음): mes.wd_repair(joint_seq) -> mes.wd_joint(joint_seq)
  - 보수의 부적합 (`repairNcr`) → 부적합(NCR): mes.wd_repair(ncr_seq) -> mes.nc_ncr(ncr_seq)
  - 보수 작업지시 (`repairReworkWo`) → 작업지시: mes.wd_repair(rework_wo_seq) -> mes.wo_workorder(wo_seq) — 보수 용접을 하는 재작업지시입니다.
  - 보수 용접 기록 (`repairWeld`) → 용접 기록: mes.wd_repair(weld_seq) -> mes.wd_weld(weld_seq)

## 코드

코드표: erp `erp.sy_minor_code`(코드 `minor_cd`, 대분류 `major_cd`, 이름 `minor_name`); mes `mes.sy_code`(코드 `code_cd`, 대분류 `major_cd`, 이름 `code_name`); pms `pms.sy_code`(코드 `code_cd`, 대분류 `major_cd`, 이름 `code_name`)

- erp 7003 프로젝트진행구분 — 컬럼 `erp.pj_project.status_cd`. 값: 7003001 작성, 7003002 확정, 7003003 완료, 7003004 중단
- pms 2001 프로젝트 상태 (판정 상태) — 컬럼 `pms.pj_project.status_cd`. 값: 2001001 시작전, 2001002 진행중, 2001003 지연, 2001004 종료, 2001005 홀드
- pms 2002 관리 상태 — 컬럼 `pms.pj_project.mgmt_status_cd`. 값: 2002001 진행, 2002002 홀드, 2002003 종료
- pms 5008 납기 판정 — 컬럼 `pms.mf_unit.due_judge_cd`. 값: 5008001 예정, 5008002 주의, 5008003 위험, 5008004 지연, 5008005 준수, 5008006 지연납품
  - 예정: 그 밖의 미납품 호기입니다.
  - 주의: 출하 여유가 경고 기준보다 작고 납품예정일이 가깝습니다.
  - 위험: 출하 여유가 0보다 작습니다.
  - 지연: 기준일이 현재 납품예정일을 지났고 아직 납품하지 않았습니다.
  - 준수: 납품일이 기준 납기 이내였습니다.
  - 지연납품: 기준 납기를 넘겨 납품했습니다.
- pms 2004 작업유형 — 컬럼 `pms.wb_task.task_type_cd`. 값: 2004001 PROJECT, 2004002 STAGE, 2004003 모듈, 2004004 TASK
- pms 2006 공정 구분 — 컬럼 `pms.wb_task.proc_cd`. 값: 2006001 설계, 2006002 구매, 2006003 조립, 2006004 용접, 2006005 검사, 2006006 출하, 2006007 기타
- pms 3010 작업 상태 — 컬럼 `pms.wk_task_state.status_cd`, `pms.wb_task.status_cd`. 값: 3010001 시작전, 3010002 진행중, 3010003 지연, 3010004 완료
  - 지연: 판정 기준일에 계획 시작일이 지났는데 실적 시작이 없거나(착수지연), 계획 종료일이 지났는데 완료되지 않았습니다(완료지연).
  - 완료: 진척률이 100%입니다.
- pms 3020 작업 진행 — 컬럼 `pms.wk_task_state.work_status_cd`, `pms.wb_task.prog_status_cd`. 값: 3020001 시작전, 3020002 정상진행, 3020003 지연진행, 3020004 완료
  - 지연진행: 시작한 작업의 진척률이 계획 진척률보다 낮거나 계획 종료일이 지났습니다.
- pms 3050 지연 구분 — 컬럼 `pms.wk_task_state.delay_type_cd`. 값: 3050001 착수지연, 3050002 완료지연
- erp 2004 직급 — 컬럼 `erp.hr_emp.grade`. 값: 2004001 사원, 2004002 주임, 2004003 대리, 2004004 과장, 2004005 차장, 2004006 부장, 2004007 이사, 2004008 상무, 2004009 전무, 2004010 대표이사
- pms 1003 직급 — 컬럼 `pms.sy_user.grade_cd`. 값: 1003001 대리, 1003002 부장, 1003003 과장, 1003004 사원, 1003005 주임, 1003006 대표이사, 1003007 상무, 1003008 차장
- erp 2005 직책 — 컬럼 `erp.hr_emp.duty`. 값: 2005001 팀원, 2005002 파트장, 2005003 팀장, 2005004 공장장, 2005005 본부장, 2005006 대표
- pms 1004 직책 — 컬럼 `pms.sy_user.duty_cd`. 값: 1004001 팀원, 1004002 팀장, 1004003 대표, 1004004 본부장, 1004005 파트장
- erp 2006 직무 — 컬럼 `erp.hr_emp.job`. 값: 2006001 영업, 2006002 PM, 2006003 기계설계, 2006004 전기설계, 2006005 구매, 2006006 생산관리, 2006007 제관, 2006008 용접, 2006009 조립, 2006010 품질검사, 2006011 NDE, 2006012 회계, 2006013 인사, 2006014 정보보안
- mes 2006 직무 — 컬럼 `mes.md_worker.job`. 값: 2006001 영업, 2006002 PM, 2006003 기계설계, 2006004 전기설계, 2006005 구매, 2006006 생산관리, 2006007 제관, 2006008 용접, 2006009 조립, 2006010 품질검사, 2006011 NDE, 2006012 회계, 2006013 인사, 2006014 정보보안
- erp 2001 내/외부사원유형 — 컬럼 `erp.hr_emp.emp_kind`. 값: 2001001 내부사원, 2001002 외부사원
- mes 2001 내/외부사원유형 — 컬럼 `mes.md_worker.emp_kind`. 값: 2001001 내부사원, 2001002 외부사원
- erp 2003 재직구분 — 컬럼 `erp.hr_emp.work_status`. 값: 2003001 재직, 2003002 휴직, 2003003 퇴직
- mes 2003 재직구분 — 컬럼 `mes.md_worker.work_status`. 값: 2003001 재직, 2003002 휴직, 2003003 퇴직
- erp 1102 거래처분류 — 컬럼 `erp.da_cust.cust_class`. 값: 1102001 발전사, 1102002 EPC, 1102003 소재공급, 1102004 가공외주, 1102005 검사용역, 1102006 사내협력사
- mes 1102 거래처분류 — 컬럼 `mes.md_cust.cust_class`. 값: 1102001 발전사, 1102002 EPC, 1102003 소재공급, 1102004 가공외주, 1102005 검사용역, 1102006 사내협력사
- erp 1107 품목조달구분 — 컬럼 `erp.da_item.proc_type`. 값: 1107001 사내제작, 1107002 구매, 1107003 외주제작
- mes 1107 품목조달구분 — 컬럼 `mes.md_item.proc_type`. 값: 1107001 사내제작, 1107002 구매, 1107003 외주제작
- erp 1114 프로젝트품목구분 — 컬럼 `erp.da_item.pjt_item_kind`. 값: 1114001 프로젝트품목, 1114002 호기품목, 1114003 재료자원품목, 1114004 유형품목
- mes 1114 프로젝트품목구분 — 컬럼 `mes.md_item.pjt_item_kind`. 값: 1114001 프로젝트품목, 1114002 호기품목, 1114003 재료자원품목, 1114004 유형품목
- erp 5006 진행상태(품의·발주) — 컬럼 `erp.pu_po_row.delv_progress`, `erp.pu_po_row.in_progress`. 값: 5006001 미완료, 5006002 완료
- erp 6030 검사구분 — 컬럼 `erp.pu_delv_row.insp_kind`. 값: 6030001 무검사, 6030002 미검사, 6030003 합격, 6030004 불합격
- erp 5007 입고진행상태(납품) — 컬럼 `erp.pu_delv_row.in_progress`. 값: 5007001 미입고, 5007002 입고완료
- erp 5012 입고구분 — 컬럼 `erp.pu_in.in_kind`. 값: 5012001 일반, 5012002 납품자동, 5012003 검사자동
- erp 5008 정산여부(입고·지급예정) — 컬럼 `erp.pu_in_row.settle_status`. 값: 5008001 미정산, 5008002 정산
- mes 3509 수령상태 — 컬럼 `mes.mt_issue.recv_status`. 값: 3509001 수령대기, 3509002 수령, 3509003 식별완료, 3509004 출고취소
- mes 3512 대조결과 — 컬럼 `mes.mt_idtag.verify_result`. 값: 3512001 일치, 3512002 불일치
- mes 3511 식별표상태 — 컬럼 `mes.mt_idtag.status`. 값: 3511001 발행, 3511002 대조완료, 3511003 불일치, 3511004 사용완료, 3511005 무효
  - 발행: 용해번호 대조 전이라 쓸 수 없습니다.
  - 대조완료: 용해번호 대조를 마쳐 자르거나 투입할 수 있습니다.
  - 불일치: 용해번호가 성적서와 달라 쓸 수 없습니다.
  - 사용완료: 남은 수량이 없습니다.
  - 무효: 무효 처리했습니다.
- mes 3514 피스상태 — 컬럼 `mes.mt_piece.status`. 값: 3514001 이기대기, 3514002 사용가능, 3514003 투입, 3514004 분할, 3514005 보류, 3514006 폐기
- mes 6011 작업구분 — 컬럼 `mes.wo_workorder.work_kind`. 값: 6011001 생산계획, 6011002 재작업
- erp 6011 작업구분 — 컬럼 `erp.pd_workorder.work_kind`. 값: 6011001 생산계획, 6011002 재작업
- mes 2501 작업지시상태 — 컬럼 `mes.wo_workorder.status`. 값: 2501001 접수, 2501002 배분, 2501003 진행, 2501004 공정완료, 2501005 완료, 2501006 취소
  - 접수: 받았고 아직 배분하지 않았습니다.
  - 배분: 워크센터·작업반·예정일이 정해졌습니다.
  - 진행: 첫 실적이 시작되었습니다.
  - 공정완료: 공정 완료 실적을 보냈고 ERP의 완료를 기다립니다.
  - 완료: ERP가 완료로 바꿨습니다.
  - 취소: ERP 작업지시취소를 받았습니다.
- erp 6012 작업지시진행상태 — 컬럼 `erp.pd_workorder.status`. 값: 6012001 작성, 6012002 완료, 6012003 취소
- mes 6012 작업지시진행상태 — 컬럼 `mes.wo_workorder.erp_status`. 값: 6012001 작성, 6012002 완료, 6012003 취소
- mes 3501 실적상태 — 컬럼 `mes.pp_result.status`. 값: 3501001 작업중, 3501002 종료, 3501003 취소
- mes 4504 이음상태 — 컬럼 `mes.wd_joint.status`. 값: 4504001 미착수, 4504002 취부, 4504003 용접, 4504004 검사대기, 4504005 합격, 4504006 불합격, 4504007 보수
  - 미착수: 이음 일람표에 저장했고 아직 취부하지 않았습니다.
  - 취부: 합격 취부 기록을 저장했습니다. 패스가 쌓여도 용접 완료 전까지 이 상태입니다.
  - 용접: 용접 완료(육안 자주검사 합격)를 저장했고 그 차수의 검사 요구가 없습니다.
  - 검사대기: 용접은 끝났고 그 차수의 검사 요구 중 `대기`·`보류`가 남았습니다.
  - 합격: 그 차수의 검사 요구가 모두 `합격`·`면제`입니다.
  - 불합격: 그 차수의 검사 요구 중 하나라도 `불합격`입니다. 보수 차수가 열려도 첫 보수 기록 전까지는 이 상태입니다.
  - 보수: 열린 보수 차수에서 결함 제거 확인이나 첫 보수 패스를 저장했습니다(보수 용접 중).
- mes 3515 투입구분 — 컬럼 `mes.wd_joint.base_a_kind`. 값: 3515001 피스, 3515002 식별표, 3515003 생산Lot
- mes 4522 용접기록상태 — 컬럼 `mes.wd_weld.status`. 값: 4522001 진행, 4522002 완료, 4522003 취소
- mes 6034 판정 — 컬럼 `mes.wd_weld.vt_judge`, `mes.qi_insp.judge`. 값: 6034001 합격, 6034002 불합격, 6034003 보류
- mes 4505 층구분 — 컬럼 `mes.wd_weld_pass.layer_kind`. 값: 4505001 가용접, 4505002 루트, 4505003 필러, 4505004 캡, 4505005 이면
- mes 4501 용접프로세스 — 컬럼 `mes.wd_weld_pass.process`. 값: 4501001 GTAW, 4501002 SMAW, 4501003 GMAW, 4501004 FCAW, 4501005 SAW
- mes 4523 패스상태 — 컬럼 `mes.wd_weld_pass.status`. 값: 4523001 진행, 4523002 완료, 4523003 미완, 4523004 취소
- mes 4517 용접사상태 — 컬럼 `mes.wd_welder.status`. 값: 4517001 사용, 4517002 정지
- mes 1510 개정상태 — 컬럼 `mes.wd_wps_rev.status`. 값: 1510001 작성, 1510002 검토, 1510003 승인, 1510004 유효, 1510005 폐지
- mes 4508 검사시점 — 컬럼 `mes.wd_joint_nde.stage`, `mes.qi_nde_joint.stage`. 값: 4508001 용접뒤, 4508002 PWHT뒤
- mes 4509 검사요구상태 — 컬럼 `mes.wd_joint_nde.req_status`. 값: 4509001 대기, 4509002 합격, 4509003 불합격, 4509004 보류, 4509005 면제
  - 대기: 아직 판정이 없습니다(검사 전).
  - 합격: 검사 확정으로 합격이 반영되었습니다.
  - 불합격: 검사 확정으로 불합격이 반영되었습니다.
  - 보류: 판정이 보류되었습니다. `대기`와 함께 아직 끝나지 않은 요구로 셉니다.
  - 면제: 검사를 면제했습니다. 합격과 같이 끝난 요구로 셉니다.
- mes 5512 검사형태 — 컬럼 `mes.qi_insp.insp_form`. 값: 5512001 공정검사, 5512002 비파괴검사, 5512003 수압시험, 5512004 서류검토
- mes 5511 검사방식 — 컬럼 `mes.qi_insp.mode`. 값: 5511001 자주, 5511002 순회, 5511003 검사원, 5511004 입회확인
- mes 5510 검사시점 — 컬럼 `mes.qi_insp.stage`. 값: 5510001 초물, 5510002 중물, 5510003 종물, 5510004 해당없음
- erp 6034 판정 — 컬럼 `erp.qc_proc_insp.insp_judge`, `erp.qc_proc_insp.item_judge`. 값: 6034001 합격, 6034002 불합격, 6034003 보류
- pms 5002 검사 판정 — 컬럼 `pms.mf_insp.judge_cd`. 값: 5002001 합격, 5002002 불합격, 5002003 보류
- mes 5509 검사기록상태 — 컬럼 `mes.qi_insp.status`. 값: 5509001 작성, 5509002 확정, 5509003 정정중, 5509004 취소
  - 작성: 검사 기록을 쓰는 중이고 아직 확정하지 않았습니다. 판정이 이음·ERP·PMS에 반영되지 않습니다.
  - 확정: 확정했습니다. 비파괴검사는 확정할 때 이음별 판정이 검사 요구에 반영됩니다.
  - 정정중: 확정한 기록을 고치는 중입니다.
  - 취소: 취소한 기록입니다.
- mes 6032 검사주체 — 컬럼 `mes.qi_insp.insp_party`. 값: 6032001 자체, 6032002 발주처, 6032003 공인검사원
- erp 6032 검사주체 — 컬럼 `erp.qc_proc_insp.insp_party`. 값: 6032001 자체, 6032002 발주처, 6032003 공인검사원
- mes 6033 입회구분 — 컬럼 `mes.qi_insp.witness_kind`. 값: 6033001 H, 6033002 W, 6033003 SW, 6033004 R
- erp 6033 입회구분 — 컬럼 `erp.qc_proc_insp.witness_kind`. 값: 6033001 H, 6033002 W, 6033003 SW, 6033004 R
- erp 6031 검사종류 — 컬럼 `erp.qc_proc_insp.insp_kind`. 값: 6031001 수입검사, 6031002 공정검사, 6031003 최종검사
- mes 5514 판독결과 — 컬럼 `mes.qi_nde_joint.judge`. 값: 5514001 미판독, 5514002 합격, 5514003 불합격, 5514004 보류, 5514005 면제
  - 미판독: 촬영했지만 아직 판독하지 않았습니다.
- mes 6036 부적합상태 — 컬럼 `mes.nc_ncr.status`. 값: 6036001 발행, 6036002 처리중, 6036003 재검사대기, 6036004 종결
  - 종결: 처리를 끝내 닫은 부적합입니다. 그 밖의 값은 아직 열린(미결) 부적합입니다.
- erp 6036 부적합상태 — 컬럼 `erp.qc_ncr.status`. 값: 6036001 발행, 6036002 처리중, 6036003 재검사대기, 6036004 종결
- pms 5004 부적합 상태 — 컬럼 `pms.mf_ncr.status_cd`. 값: 5004001 발행, 5004002 처리중, 5004003 재검사대기, 5004004 종결
  - 종결: 닫힌 부적합입니다. 발행·처리중·재검사대기는 미결입니다.
- mes 5515 부적합세부진행 — 컬럼 `mes.nc_ncr.detail_step`. 값: 5515001 초안, 5515002 결정대기, 5515003 동의대기, 5515004 승인대기, 5515005 재작업지시대기, 5515006 보수대기, 5515007 보수중, 5515008 폐기처리대기, 5515009 재검사대기, 5515010 종결대기, 5515011 종결
  - 초안: 발행 전 초안입니다. 부적합번호와 상태(6036)가 아직 없습니다.
  - 종결: 닫힌 부적합입니다.
- mes 6035 부적합처리유형 — 컬럼 `mes.nc_ncr.disp_kind`. 값: 6035001 재작업, 6035002 보수, 6035003 특채, 6035004 폐기
- erp 6035 부적합처리유형 — 컬럼 `erp.qc_ncr.disp_kind`. 값: 6035001 재작업, 6035002 보수, 6035003 특채, 6035004 폐기
- pms 5003 부적합 처리유형 — 컬럼 `pms.mf_ncr.disp_kind_cd`. 값: 5003001 재작업, 5003002 보수, 5003003 특채, 5003004 폐기
- mes 5517 발견경로 — 컬럼 `mes.nc_ncr.found_via`. 값: 5517001 검사, 5517002 공정중, 5517003 자재대조, 5517004 공인검사원지적, 5517005 발주처지적, 5517006 기타
- mes 4510 보수상태 — 컬럼 `mes.wd_repair.status`. 값: 4510001 대기, 4510002 보수중, 4510003 용접완료, 4510004 합격, 4510005 불합격, 4510006 취소

## 업무 정의

### 지금 차수 프로젝트(ERP) (`CurrentProjectRev`, 프로젝트)

ERP 프로젝트는 차수가 바뀔 때마다 행이 늘어납니다. 한 프로젝트의 지금 값은 is_current = 1인 한 행입니다. 다른 테이블의 pjt_seq는 차수와 상관없이 같은 값입니다.

```sql
SELECT p.* FROM erp.pj_project p WHERE p.is_current = 1
```

### 유효 용접부 (`ValidWeldJoint`, 용접부(이음))

무효 표시(is_void)가 없는 이음입니다. 무효는 상태가 아니라 표시이고, 무효 이음은 용접 완료 판정과 검사 대상에서 빠집니다. 이음을 셀 때는 보통 유효 용접부만 셉니다.

```sql
SELECT j.* FROM mes.wd_joint j WHERE j.is_void = 0
```

### 미착수 용접부 (`NotStartedWeldJoint`, 용접부(이음))

일람표에 등록했고 아직 취부하지 않은 유효 이음입니다. 합격 취부 기록을 저장하면 `취부`가 되고, 그 취부를 취소하면 다시 `미착수`가 됩니다.

```sql
SELECT j.* FROM mes.wd_joint j WHERE j.status = '4504001' AND j.is_void = 0
```

### 검사대기 용접부 (`AwaitingInspectionWeldJoint`, 용접부(이음))

용접은 끝났고 지금 차수의 검사 요구 중 `대기`·`보류`가 남은 유효 이음입니다.

```sql
SELECT j.* FROM mes.wd_joint j WHERE j.status = '4504004' AND j.is_void = 0
```

### 합격 용접부 (`PassedWeldJoint`, 용접부(이음))

지금 차수의 검사 요구가 모두 `합격`·`면제`인(또는 요구가 없는) 유효 이음입니다. 검사 확정이 이음 상태를 다시 계산해 정합니다.

```sql
SELECT j.* FROM mes.wd_joint j WHERE j.status = '4504005' AND j.is_void = 0
```

### 불합격 용접부 (`FailedWeldJoint`, 용접부(이음))

확정된 검사의 판정이 반영되어 지금 차수의 검사 요구 중 하나라도 `불합격`인 유효 이음입니다. 보수 차수가 열려도 첫 보수 기록 전까지는 `불합격`이고, 보수를 시작하면 `보수`가 됩니다.

```sql
SELECT j.* FROM mes.wd_joint j WHERE j.status = '4504006' AND j.is_void = 0
```

### 끝나지 않은 검사 요구 (`OpenInspectionRequirement`, 검사 요구)

유효 이음의 지금 차수(wd_joint.repair_rev) 검사 요구 중 상태가 `대기`·`보류`인 것입니다. 보수 취소로 무효 표시한 요구(src_note가 '보수 취소(무효)'로 시작)는 뺍니다. 검사항목별로 보려면 insp_item_seq를 검사항목(md_insp_item.insp_item_cd)으로 거릅니다.

```sql
SELECT n.* FROM mes.wd_joint_nde n JOIN mes.wd_joint j ON j.joint_seq = n.joint_seq WHERE j.is_void = 0 AND n.repair_rev = j.repair_rev AND n.req_status IN ('4509001', '4509004') AND COALESCE(n.src_note, '') NOT LIKE '보수 취소(무효)%'
```

### 검사가 남은 용접부 (`JointWithOpenInspection`, 용접부(이음))

끝나지 않은 검사 요구가 하나라도 있는 유효 이음입니다. 용접이 끝났으면 상태가 `검사대기`이고, 아직 용접 전이면(미착수·취부) 요구는 `대기`로 미리 있습니다.

```sql
SELECT j.* FROM mes.wd_joint j WHERE j.is_void = 0 AND EXISTS (SELECT 1 FROM mes.wd_joint_nde n WHERE n.joint_seq = j.joint_seq AND n.repair_rev = j.repair_rev AND n.req_status IN ('4509001', '4509004') AND COALESCE(n.src_note, '') NOT LIKE '보수 취소(무효)%')
```

### 용접이 끝난 이음 차수 (`WeldDoneJointRev`, 용접 기록)

이음 × 차수의 용접 기록 중 취소가 아니고 상태가 `완료`이며 진행 중인 패스가 없는 것입니다. 작업지시의 용접 완료 판정(wo_weld_done)이 이 기준으로 셉니다.

```sql
SELECT w.* FROM mes.wd_weld w WHERE w.status = '4522002' AND NOT EXISTS (SELECT 1 FROM mes.wd_weld_pass p WHERE p.weld_seq = w.weld_seq AND p.status = '4523001')
```

### 확정된 검사 (`ConfirmedInspection`, 검사)

상태가 `확정`인 MES 검사 기록입니다. 비파괴검사는 확정할 때 이음별 판정이 검사 요구와 이음 상태에 반영됩니다. `작성` 중인 기록의 판정은 아직 반영되지 않습니다.

```sql
SELECT i.* FROM mes.qi_insp i WHERE i.status = '5509002'
```

### 미결 부적합(MES) (`OpenNcrMes`, 부적합(NCR))

세부 진행(5515)이 `종결`이 아닌 MES 부적합입니다. 초안(번호·상태가 아직 없음)도 들어갑니다. 발행된 것만 보려면 ncr_no가 있는 것으로 거릅니다.

```sql
SELECT n.* FROM mes.nc_ncr n WHERE n.detail_step <> '5515011'
```

### 미결 부적합(PMS) (`OpenNcrPms`, 부적합(NCR))

PMS가 받은 부적합 중 미결 표시(is_open)가 켜져 있고 ERP에서 없어지지 않은 것입니다. 상태가 발행·처리중·재검사대기면 미결, 종결이면 닫힌 것입니다(모르는 상태값이면 미결).

```sql
SELECT n.* FROM pms.mf_ncr n WHERE n.is_open = 1 AND n.is_gone = 0
```

### 열린 보수 (`OpenRepair`, 보수)

상태가 `대기`·`보수중`·`용접완료`인 보수 차수입니다. `합격`·`불합격`·`취소`는 닫힌 것입니다.

```sql
SELECT r.* FROM mes.wd_repair r WHERE r.status IN ('4510001', '4510002', '4510003')
```

### 쓸 수 있는 식별표 (`UsableIdTag`, 식별표)

용해번호 대조를 마친(상태 `대조완료`) 식별표 중 그 출고가 ERP에서 출고취소되지 않은 것입니다. 그 밖의 식별표는 자르거나 투입할 수 없습니다.

```sql
SELECT t.* FROM mes.mt_idtag t JOIN mes.mt_issue i ON i.issue_seq = t.issue_seq WHERE t.status = '3511002' AND i.recv_status <> '3509004'
```

### 납기일을 넘겨 배분된 작업지시 (`WoDispatchedPastDue`, 작업지시)

배분한 예정 종료일(plan_end)이 작업지시 납기일(due_date)보다 늦은 MES 작업지시입니다. 배분 화면이 경고(막지 않음)로 알리는 조건입니다. 실제 완료 여부와는 상관없는 계획상의 조건입니다.

```sql
SELECT w.* FROM mes.wo_workorder w WHERE w.due_date IS NOT NULL AND w.plan_end IS NOT NULL AND w.plan_end > w.due_date
```

### 납품 지연 발주 줄 (`LatePoLine`, 발주(발주 품목))

중단되지 않은 발주 줄 중 지연일수가 0보다 큰 것입니다. 지연일수 = 기준일 − 현재 납품예정일(due_date)이고, 기준일은 미납수량(발주수량 − 납품수량)이 있으면 오늘, 다 납품했으면 마지막 납품일입니다. :today는 오늘(시드 기준일)입니다. `:today`는 오늘(기준일)입니다.

```sql
SELECT r.* FROM erp.pu_po_row r WHERE r.is_stopped = 0 AND r.due_date IS NOT NULL AND ((r.po_qty - r.delv_qty > 0 AND :today > r.due_date) OR (r.po_qty - r.delv_qty <= 0 AND (SELECT MAX(d.delv_date) FROM erp.pu_delv d JOIN erp.pu_delv_row dr ON dr.delv_seq = d.delv_seq WHERE dr.from_kind = 'PUPO' AND dr.from_seq = r.po_seq AND dr.from_serl = r.serl) > r.due_date))
```

### 지연 작업(PMS) (`DelayedTaskPms`, WBS 작업)

PMS가 판정 기준일(judged_on)에 `지연`으로 판정한 작업입니다. 말단 작업은 기준일이 계획 시작일을 지났는데 실적 시작이 없으면 착수지연, 계획 종료일을 지났는데 완료(진척 100%)가 아니면 완료지연입니다. 상위 작업은 아래에 지연이 있으면 지연입니다. 판정은 매일 배치가 저장한 값이므로 기준일을 함께 봅니다.

```sql
SELECT s.* FROM pms.wk_task_state s WHERE s.status_cd = '3010003'
```

### 지연진행 작업(PMS) (`SlowTaskPms`, WBS 작업)

시작한 작업 중 진척률이 계획 진척률보다 낮거나 계획 종료일을 지났거나 공기 초과가 유효한 작업입니다(작업 진행 `지연진행`).

```sql
SELECT s.* FROM pms.wk_task_state s WHERE s.work_status_cd = '3020003'
```

### 지연 프로젝트(기준일별, PMS) (`DelayedProjectPms`, 프로젝트)

기준일(base_date)마다 계획 진척률(기준선) − 실적 진척률의 차이가 기준(기본 10) 이상이면 `지연`, −기준 이하면 `선행`, 그 사이는 `정상`, 값이 없으면 `판정 불가`입니다. 기준일마다 한 줄이 쌓입니다.

```sql
SELECT d.* FROM pms.wk_project_delay d WHERE d.judge_cd = '3120003'
```

### 납기 위험·지연 호기(PMS) (`AtRiskUnit`, 호기)

PMS 납기 판정이 `위험`(출하 여유 < 0) 또는 `지연`(기준일 > 현재 납품예정일)인 미납품 호기입니다. 납품한 호기는 `준수`·`지연납품`으로 판정이 끝납니다.

```sql
SELECT u.* FROM pms.mf_unit u WHERE u.due_judge_cd IN ('5008003', '5008004')
```
