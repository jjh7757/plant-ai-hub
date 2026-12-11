# IF-GW-02 계약 견본

`erp_drafts.json`은 ERP가 시연 자료로 **실제로 만든** IF-GW-02(결재상신) 요청 본문이다. 손으로 고치지 않는다.

- ERP에 등록되어 쓰는 결재 문서 종류마다 하나: `ApprovalReqPMS`(B-2 구매품의 회차 2), `PjtBudget`(A 실행예산), `Slip`(C 회계전표).
  `ApprovalReq`·`PjtOSContract`는 ERP에서 사용이 꺼져 있고(2차) 본문 처리가 없어 견본이 없다.
- ERP 시험 `plant/erp/backend/tests/demo/test_gw_draft_samples.py`가 "지금 ERP가 만드는 본문 = 이 파일"을 본다(낡으면 실패).
- 그룹웨어 시험 `tests/ex/test_erp_draft_samples.py`가 이 파일을 받는 처리에 넣어 모두 200으로 받는지 본다.
- 같은 내용이 `plant/gw/backend/gw/demo_fixture/erp_drafts.json`에도 있다. 그룹웨어 시연 seed(`ap/seed/s950_demo_docs.py`)가 손으로 만드는 문서 A·B-1·B-2·C의
  본문으로 읽는다(seed가 시험 폴더를 읽지 않게 따로 둔다).

다시 만들기(저장소 루트에서. 네 시스템의 다른 견본도 같이 다시 뽑고 위 두 파일을 같은 내용으로 쓴다):

```powershell
python plant/tools/refresh_fixtures.py --until-stable
```
