"""시연 결재 문서 seed: 문서 A·B-1·B-2·C·D와 그 주변 (개요 10.3절, 01 7.17절, 02 7.13절, 03 7.13절, 04 7.13절).

**테이블에 직접 쓰지 않고 실제 처리 함수를 시연 시각 순서대로 불러** 만든다(처리 이력·알림·연동 기록이 실제와 같은 길로 생긴다).
`DEMO_DOCS = True`라 `run_all(s, demo_docs=False)`(시험의 바탕 DB, `gw reset --no-demo-docs`)는 이 파일을 건너뛴다.

| 일 | 무엇 |
|---|---|
| 2026-03-09~12 | 문서 A 실행예산 품의서: IF-GW-02 받기 → 열기 → 상신 → 승인·협조·승인·승인(완료) → IF-GW-04 확정성공 |
| 2026-11-16~17 | 문서 B-1 구매품의서 회차 1: 받기 → 상신 → 협조 → 반려 |
| 2026-11-18~19 | 문서 B-2 회차 2(첨부 사본): 받기 → 상신 → 협조 → 승인 → 배성훈 전결(완료) → IF-GW-04 확정성공 |
| 2027-01-08 | 임수빈의 부재 설정(01-15~01-19, 대결자 조현우). 01-15 05:10 `AL.DAILY`가 `진행`으로 바꾼다 |
| 2027-01-14~15 | 문서 D 기안서: 상신 → 정민아 승인 → 배성훈 보류 |
| 2027-01-15 | 문서 C 회계전표: 받기 → 황지민 상신(결재자 임수빈은 부재라 대결자 조현우 차례) |
| 2026-06-23~2027-01-13 | **ERP가 그룹웨어 결재를 거쳐 확정했다고 가진 나머지 완료 문서 21건**(구매품의 9·회계전표 12): 아래 "ERP 완료 문서" |

- **ERP는 없다.** IF-GW-03 송신은 ERP가 받은 것으로 만든다: 대기열 건을 `성공`으로 바꾸고(커밋 뒤 바로 보내기가 걸리지 않게) 연동 기록 한 줄,
  `ex_on_send_result`(이벤트 `성공`·`ex_link` 반영)를 시각을 바꿔 가며 부른다. 시연 첫 실행에 보낼 건이 남지 않는다.
- ERP 첨부(`견적비교표_대성정밀.pdf`)는 `SY.ATTACH.FETCH`가 받아 온 것으로 만든다(받기 → 파일 저장·크기·해시 대조 결과를 같은 칸에).
- 메일은 `NT.MAIL.SEND`를 그 시각에 돌린 것으로 만든다. `nt.smtp_enabled`가 꺼져 있어 `기록만`이고, 메일러는 이 seed 동안 메모리 기록기로 바꿔
  `data/mail.log`에 옛 메일이 쌓이지 않게 한다.
- 채번: 견본 번호(결재 문서 ID의 일련 `000005`·`000007`·`000002`·`000003`, 문서번호 `0004`·`0031`)가 나오도록 `sy_ext_key_seq`에 그 줄기의 직전 값을
  넣어 둔 뒤 처리 함수가 다음 번호를 받게 한다(번호 칸을 덮어쓰지 않는다). 견본과 다르게 나오면 오류로 멈춘다.
- 시각 고정은 `clock.freeze`(예외가 나도 풀린다).
- **ERP 완료 문서 21건**(`gw/demo_fixture/erp_appr_docs.json`): ERP 시연 DB가 가진 결재 연동 문서(`sy_appr_link`) 25건 중 A·B-1·B-2·C를 뺀 것이다.
  원천은 ERP라 문서 번호·금액·기안자·본문(IF-GW-02)·처리자·시각·확정 회신(IF-GW-04)은 ERP 값 그대로이고(견본 파일에 ERP 시연 DB에서 뽑아 둔
  것), 결재선은 그룹웨어가 이 문서 종류·금액·기안부서에 대해 내는 선을 쓴다. 문서 A·B와 같은 길(받기 → 열기 → 상신 → 결재선 처리 → IF-GW-03 송신 →
  IF-GW-04 받기)로 만들고, 처리자가 그 자리의 결재자가 아니면(ERP와 그룹웨어 규정이 어긋나면) 오류로 멈춘다.
  결재 문서 ID·문서번호가 ERP가 가진 것과 다르면 오류로 멈춘다. 문서번호의 일련은 문서마다 완료 직전에 그 줄기의 직전 값을 넣어 맞춘다.
"""

from __future__ import annotations

import hashlib
import json
import logging
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from plant_common import clock, mail
from plant_common import context as ctxmod
from plant_common.codes import code, code_name as N
from plant_common.integration.iflog import body_for_log

from ....core import user_of_emp
from ...al.daily import run_daily
from ...al.services import absence_save
from ...ap.actions import ap_act
from ...ap.drafts import draft_save
from ...ap.folders import folder_add_docs, folder_save
from ...ap.models import ApDoc, ApLine
from ...ap.printing import ap_print
from ...ap.submit import ap_submit
from ...ap.view import doc_open, ap_attach_get
from ...ex.compose import judge_open
from ...ex.drafts import draft_by_no
from ...ex.events import ex_on_send_result
from ...ex.receive import receive_draft
from ...ex.results import receive_result
from ...fm.services import form_get
from ...ifm.inbound import sync_summary
from ...ifm.models import IfKeyState, IfLog, IfOutbox
from ...ifm.outbound import _key_state
from ...nt.mailing import send_pending
from ...nt.models import NtItem
from ...sy.models import SyAttachFile, SyExtKeyRule, SyExtKeySeq
from ...sy.services import _render

ORDER = 950
DEMO_DOCS = True

KANG, BAE, JUNG, LIM, NOH, JO, KIM, LEE, HWANG, YUN = (
    "050001", "070002", "080003", "090011", "100009", "140019", "150012", "200031", "220018", "110008")
PJT = "HRS-260302-001"
PJT_NAME = "청솔복합 2단계 HRSG 제작"
ERP_IP = "192.0.2.15"  # 문서 범위의 주소(실제 주소가 아니다)
T = datetime

# 결재 문서 ID·문서번호의 견본(01 7.17절, 02 7.13절)
ID_A, ID_B1, ID_B2, ID_C, ID_D = ("GW20260309-000001", "GW20261116-000005", "GW20261118-000007", "GW20270115-000003",
                                  "GW20270114-000002")
NO_A, NO_B2 = "PBG-2026-0004", "PPR-2026-0031"

ATTACH_NAME = "견적비교표_대성정밀.pdf"
ATTACH_SIZE = 482113  # 04 7.13절의 견본 크기


# ================================================================ 도우미


def _uid(s: Session, emp: str) -> int:
    u = user_of_emp(emp, session=s)
    if u is None:
        raise RuntimeError(f"시연 사람 {emp}의 계정이 없습니다(og seed).")
    return u


@contextmanager
def _as(s: Session, emp: str | None, when: datetime, ip: str = "10.20.1.10"):
    """시각을 `when`으로 고정하고 그 사람이 한 일로 기록한다. 예외가 나도 풀린다."""
    with clock.freeze(when), ctxmod.use(user_seq=_uid(s, emp) if emp else None, actor_kind="user" if emp else "system",
                                        actor_label=emp or "시연 seed", client_ip=ip):
        yield


@contextmanager
def _memory_mailer():
    """이 seed 동안만 메일러를 메모리 기록기로 바꾼다(`data/mail.log`에 시연용 옛 메일이 남지 않게)."""
    old, lg = mail.mailer(), logging.getLogger("plant.mail")
    level = lg.level
    lg.setLevel(logging.WARNING)  # `gw reset` 출력에 시연 메일 본문이 쏟아지지 않게
    mail.set_mailer(mail.LogMailer())
    try:
        yield
    finally:
        mail.set_mailer(old)
        lg.setLevel(level)


def _preload_serial(s: Session, rule_cd: str, base: date, parent: str | None, last: int) -> None:
    """채번 줄기의 직전 값을 넣어 다음 번호가 `last + 1`이 되게 한다(`next_no`가 줄기를 찾는 방식 그대로: `(B)`만 비운 문자열)."""
    rule = s.scalars(select(SyExtKeyRule).where(SyExtKeyRule.rule_cd == rule_cd)).one()
    stem, _ = _render(rule, base, parent)
    row = s.get(SyExtKeySeq, (rule.rule_seq, stem))
    if row is None:
        s.add(SyExtKeySeq(rule_seq=rule.rule_seq, stem=stem, last_serial=last, updated_at=clock.now()))
    else:
        row.last_serial = last
    s.flush()


def _expect(got: Any, want: Any, what: str) -> None:
    if got != want:
        raise RuntimeError(f"시연 seed: {what}이(가) 견본과 다릅니다(견본 {want}, 실제 {got}). 채번 줄기를 확인하십시오.")


def _rid(name: str) -> str:
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"onworks-demo/{name}"))


def _res(name: str) -> str:
    return code("1517", name)


# ---------------------------------------------------------------- 연동 기록(ERP 없이 만든 호출의 기록)


def _log_recv(s: Session, *, if_no: str, key: str, call: str, at: datetime, request_id: str, summary: str | None, detail: str,
              payload: Any, grade: Any, processed: int = 1, skipped: int = 0, warn: str | None = None) -> None:
    """받은 호출의 연동 기록 한 줄(`ifm/inbound.py`가 남기는 것과 같은 칸)."""
    body, summarized = body_for_log(if_no, key, payload, grade)
    s.add(IfLog(direction=code("1515", "받음"), call_kind=code("1518", call), if_no=if_no, if_key=key[:100], request_id=request_id,
                account_id="erp-to-gw", started_at=at, ended_at=at + timedelta(milliseconds=95), elapsed_ms=95, http_status=200,
                agent_result=_res("성공"), agent_detail="서명 확인", gw_result=_res("성공" if not warn else "경고"), gw_detail=detail,
                processed_count=processed, skipped_count=skipped, warn_detail=warn, body=body, body_is_summary=summarized,
                resp_summary=summary, client_ip=ERP_IP, created_at=at))
    s.flush()


def _log_send(s: Session, row: IfOutbox, at: datetime) -> None:
    """보낸 호출의 연동 기록 한 줄(`ifm/outbound.py`의 `attempt`가 남기는 것과 같은 칸)."""
    payload = json.loads(row.payload) if row.payload else None
    body, summarized = body_for_log(row.if_no, row.if_key, payload, row.sec_grade)
    s.add(IfLog(direction=code("1515", "보냄"), call_kind=code("1518", "대기열"), if_no=row.if_no, if_key=row.if_key,
                outbox_seq=row.outbox_seq, request_id=_rid(f"send/{row.if_key}/{row.seq_no}"), account_id="gw-to-erp",
                started_at=at, ended_at=at + timedelta(milliseconds=120), elapsed_ms=120, http_status=200,
                agent_result=_res("성공"), agent_detail="HTTP 200 ok", gw_result=_res("성공"), gw_detail="대기열: 성공",
                processed_count=1, body=body, body_is_summary=summarized, created_at=at))
    s.flush()


def _ack_outbox(s: Session, doc_id: str, event_at: datetime) -> int:
    """이 문서의 새 IF-GW-03 대기 건을 ERP가 받은 것으로 만든다. 건마다 1초씩 늦게 받는다(순서 송신). 건수를 돌려준다.

    커밋 뒤 바로 보내기(`if_dispatch_soon`)는 건 상태가 `대기`가 아니면 건너뛰므로, 먼저 `성공`으로 바꿔 둔다."""
    rows = list(s.scalars(select(IfOutbox).where(IfOutbox.if_no == "IF-GW-03", IfOutbox.if_key == doc_id,
                                                 IfOutbox.state == code("1514", "대기")).order_by(IfOutbox.seq_no)))
    for k, row in enumerate(rows):
        sent = event_at + timedelta(seconds=k)
        row.state, row.try_count, row.last_try_at, row.done_at, row.last_error = code("1514", "성공"), 1, sent, sent + timedelta(seconds=1), None
        row.wait_prev_yn = False
        st = _key_state(s, row.if_no, row.if_key, create=True)
        st.last_sent_ok_seq = max(st.last_sent_ok_seq or 0, row.seq_no or 0)
        st.updated_at = sent
        _log_send(s, row, sent)
        with clock.freeze(sent + timedelta(seconds=1)), ctxmod.use(actor_kind="system", actor_label="송신결과:IF-GW-03"):
            ex_on_send_result(row.outbox_seq, row.if_key, row.seq_no, "성공", 200, '{"result":"ok","processed":1}', session=s)
    s.flush()
    return len(rows)


def _mails(s: Session, when: datetime) -> None:
    """`NT.MAIL.SEND`(1분 간격)가 그 일이 있고 1분 뒤 돈 것으로 만든다. 상태는 `기록만`(`nt.smtp_enabled` 해제)."""
    with clock.freeze(when + timedelta(minutes=1)), ctxmod.use(actor_kind="system", actor_label="NT.MAIL.SEND"), _memory_mailer():
        send_pending(s, now=when + timedelta(minutes=1))
    s.flush()


# ---------------------------------------------------------------- 결재 처리

def _act(s: Session, doc_id: str, action: str, emp: str, when: datetime, comment: str | None = None, opinion: str | None = None) -> dict:
    d = s.scalars(select(ApDoc).where(ApDoc.doc_id == doc_id)).one()
    with _as(s, emp, when):
        out = ap_act(doc_id, action, _uid(s, emp), comment, opinion, d.row_ver, session=s)
    _ack_outbox(s, doc_id, when)
    _mails(s, when)
    return out


def _submit(s: Session, doc_seq: int, emp: str, when: datetime, comment: str = "상신합니다. 재가 바랍니다.") -> dict:
    d = s.get(ApDoc, doc_seq)
    with _as(s, emp, when):
        out = ap_submit(doc_seq, _uid(s, emp), comment, d.row_ver, session=s)
    _ack_outbox(s, out["doc_id"], when)
    _mails(s, when)
    return out


def _view(s: Session, doc_id: str, emp: str, when: datetime, path: str) -> dict:
    with _as(s, emp, when):
        return doc_open(doc_id, _uid(s, emp), path, "10.20.1.10", session=s)


# ================================================================ IF-GW-02 본문 견본 (04 7.13절의 모양)


def _head(*items: tuple[str, str, Any]) -> list[dict]:
    return [{"key": k, "label": lb, "value": v} for k, lb, v in items]


def _cols(*items: tuple[str, str, str]) -> list[dict]:
    return [{"key": k, "label": lb, "type": t} for k, lb, t in items]


def _purchase(round_no: int) -> dict:
    """B-1·B-2 구매품의(04 7.13절 IF-GW-02 요청). 회차 1은 특이사항이 비어 있고 첨부가 없다."""
    pur_cols = _cols(("no", "No", "숫자"), ("pjt_no", "프로젝트번호", "글"), ("unit_no", "호기", "글"), ("item_name", "품명", "글"),
                     ("item_no", "품번", "글"), ("spec", "규격", "글"), ("unit", "단위", "글"), ("currency", "통화", "글"),
                     ("qty", "수량", "숫자"), ("price", "단가", "금액"), ("amount", "금액", "금액"), ("due_date", "납기일", "날짜"),
                     ("vendor", "구매거래처", "글"), ("remark", "비고", "글"))
    rows = [
        {"no": 1, "pjt_no": PJT, "unit_no": PJT + "-02", "item_name": "고압 헤더 가공품(HP 헤더 A)", "item_no": "PH-HPHDR-A01",
         "spec": "SA-335 P91 가공", "unit": "EA", "currency": "KRW", "qty": 2, "price": 51000000, "amount": 102000000,
         "due_date": "2026-12-28", "vendor": "대성정밀(주)", "remark": ""},
        {"no": 2, "pjt_no": PJT, "unit_no": PJT + "-02", "item_name": "고압 헤더 가공품(HP 헤더 B)", "item_no": "PH-HPHDR-B01",
         "spec": "SA-335 P91 가공", "unit": "EA", "currency": "KRW", "qty": 1, "price": 66300000, "amount": 66300000,
         "due_date": "2026-12-28", "vendor": "대성정밀(주)", "remark": ""}]
    head = _head(("appr_no", "품의번호", "PUApproReq202611160002"), ("appr_date", "품의일", "2026-11-16"),
                 ("appr_dept", "품의부서", "구매팀"), ("appr_emp", "품의담당자", "이하늘"), ("total_qty", "총수량", 3),
                 ("total_krw", "총원화금액", 168300000), ("total_amt", "총금액계", 185130000), ("total_vat", "총부가세액", 16830000),
                 ("remark", "특이사항", "견적비교표 첨부(회차 2)" if round_no == 2 else ""))
    return {"doc_kind_cd": "ApprovalReqPMS", "erp_doc_no": "PUApproReq202611160002", "appr_round": round_no, "gw_form_cd": "ERP_PJT_PUR",
            "doc_kind_name": "(PMS)구매품의", "confirm_name": "구매품의확정", "drafter_emp_no": LEE, "draft_dept_cd": "D500",
            "erp_user_id": LEE, "title": "구매품의_구매팀_PUApproReq202611160002", "amount": 168300000, "pjt_no": PJT,
            "pjt_pm_emp_no": KIM, "sec_grade": "대외비", "data_origin": "자사",
            "body": {"head": head, "spec": {"cols": pur_cols, "rows": rows, "total": {"qty": 3, "amount": 168300000}}},
            "attachments": []}


def _budget() -> dict:
    """A 프로젝트실행예산. **ERP가 상신 때 실제로 보내는 본문**(`pj/budget_services.py`의 `build_budget_body`)과 같다:
    예산과목 10줄을 예산과목 순서대로, 상위 예산분류는 그 과목의 1레벨 이름(재료비·노무비·경비·외주비), 비고는 빈 글, 열의 `type`은 영어.
    과목별 금액은 ERP 시연 seed(`s619_pj_master.py`)의 값이고 합계는 3,280,000,000원(결재 금액)이다(시연 자료 대조 3.8절)."""
    head = _head(("pjt", "프로젝트", f"{PJT_NAME} ({PJT})"), ("rev", "차수", 0), ("contract_amt", "계약금액", 4000000000),
                 ("total_amt", "합계", 3280000000))
    cols = _cols(("upper_class", "상위예산분류", "text"), ("budget_acct", "예산과목", "text"), ("req_amt", "예산신청금액", "amount"),
                 ("remark", "비고", "text"))
    rows = [{"upper_class": up, "budget_acct": acct, "req_amt": amt, "remark": ""} for up, acct, amt in BUDGET_ROWS]
    assert sum(r["req_amt"] for r in rows) == 3280000000
    return {"doc_kind_cd": "PjtBudget", "erp_doc_no": "202603090001", "appr_round": 1, "gw_form_cd": "ERP_PJT_BGT",
            "doc_kind_name": "프로젝트실행예산", "confirm_name": "예산확정", "drafter_emp_no": KIM, "draft_dept_cd": "D310",
            "erp_user_id": KIM, "title": "실행예산_PM팀_202603090001", "amount": 3280000000, "pjt_no": PJT, "pjt_pm_emp_no": KIM,
            "sec_grade": "대외비", "data_origin": "자사",
            "body": {"head": head, "spec": {"cols": cols, "rows": rows, "total": {"req_amt": 3280000000}}}, "attachments": []}


# 문서 A의 예산과목 10줄(상위 예산분류, 예산과목, 금액). ERP 예산과목 순서와 ERP 시연 seed 금액 그대로.
BUDGET_ROWS = [
    ("재료비", "직접재료비", 1800000000), ("재료비", "간접재료비", 100000000),
    ("노무비", "직접노무비", 480000000), ("노무비", "간접노무비", 100000000),
    ("경비", "여비교통비", 100000000), ("경비", "운반비", 100000000), ("경비", "검사비", 150000000), ("경비", "기타경비", 100000000),
    ("외주비", "외주가공비", 300000000), ("외주비", "외주용역비", 50000000)]


def _slip() -> dict:
    """C 회계전표(ERP 05 견본: 일반전표, 회계일 2027-01-15, 기표부서 재무팀, 기표자 황지민, 차변 합계 4,620,000원, 프로젝트 없음).
    행은 ERP 시연 전표 `20270115-0012`의 행이다. 계정 이름은 ERP 계정과목 이름 `(제)소모품비`, 열의 `type`은 ERP가 보내는 영어."""
    head = _head(("slip_no", "전표번호", "20270115-0012"), ("acct_date", "회계일", "2027-01-15"), ("slip_type", "전표유형", "일반전표"),
                 ("dept", "기표부서", "재무팀"), ("emp", "기표자", "황지민"), ("dr_total", "합계", 4620000))
    cols = _cols(("acct", "계정과목", "text"), ("dr_amt", "차변", "amount"), ("cr_amt", "대변", "amount"), ("summary", "적요", "text"),
                 ("vendor", "거래처", "text"), ("pjt_no", "프로젝트번호", "text"))
    rows = [{"acct": "(제)소모품비", "dr_amt": 4200000, "cr_amt": 0, "summary": "사무용품", "vendor": "한빛상사", "pjt_no": ""},
            {"acct": "부가세대급금", "dr_amt": 420000, "cr_amt": 0, "summary": "부가세", "vendor": "한빛상사", "pjt_no": ""},
            {"acct": "미지급금", "dr_amt": 0, "cr_amt": 4620000, "summary": "사무용품 대금", "vendor": "한빛상사", "pjt_no": ""}]
    return {"doc_kind_cd": "Slip", "erp_doc_no": "20270115-0012", "appr_round": 1, "gw_form_cd": "ERP_SLIP", "doc_kind_name": "회계전표",
            "confirm_name": "전표승인", "drafter_emp_no": HWANG, "draft_dept_cd": "D120", "erp_user_id": HWANG,
            "title": "회계전표_일반전표_20270115-0012", "amount": 4620000, "pjt_no": "", "pjt_pm_emp_no": "", "sec_grade": "사내",
            "data_origin": "자사", "body": {"head": head, "spec": {"cols": cols, "rows": rows, "total": {"dr_amt": 4620000, "cr_amt": 4620000}}},
            "attachments": []}


def _attachment_bytes() -> bytes:
    """견적비교표 견본 PDF: 한 쪽짜리 진짜 PDF를 만들고 뒤를 채워 04 7.13절의 크기(482,113바이트)로 맞춘다(화면 보기가 열 수 있어야 한다)."""
    from PIL import ImageDraw, Image

    from ...ap import print_draw as pd

    img = Image.new("RGB", (794, 1123), "white")
    d = ImageDraw.Draw(img)
    f = pd.font(30)
    d.text((60, 80), "견적 비교표 (시연용 견본)", fill="black", font=f)
    d.text((60, 160), "2호기 고압 헤더 가공품 / 대성정밀(주)", fill="black", font=pd.font(22))
    pdf = pd.to_pdf([img], title=ATTACH_NAME)
    if len(pdf) > ATTACH_SIZE:
        raise RuntimeError("시연 첨부 PDF가 견본 크기보다 큽니다.")
    return pdf + b"\n%" + b"0" * (ATTACH_SIZE - len(pdf) - 2)  # `%%EOF` 뒤의 주석 줄(PDF 읽기 프로그램은 무시한다)


# ================================================================ IF-GW-02 받기 → 열기


def _receive(s: Session, payload: dict, at: datetime, opened: list[tuple[datetime, str | None]], *, doc_name: str) -> dict:
    """IF-GW-02를 `at`에 받고(연동 기록 한 줄), 주소 열기를 시각마다 판정한다(`judge_open`: 사람이 없으면 `로그인필요`, 있으면 03 임시저장 문서).
    돌려주는 값: 작성 건 번호·작성 건 seq·doc_seq."""
    rid = _rid(f"recv/{doc_name}")
    with clock.freeze(at):
        res = receive_draft(s, payload, rid)
    key = f"{payload['doc_kind_cd']}|{payload['erp_doc_no']}|{payload['appr_round']}"
    d = draft_by_no(res["draft_no"], session=s)
    _log_recv(s, if_no="IF-GW-02", key=key, call="동기", at=at, request_id=rid, summary=sync_summary(res, 200),
              detail=f"작성 건 {res['draft_no']}", payload=payload, grade=d.sec_grade)
    token = res["compose_url"].split("#", 1)[1]
    drafter = payload["drafter_emp_no"]
    doc_seq = None
    for when, who in opened:
        sess = {"user_seq": _uid(s, who), "emp_no": who, "name": who} if who else None
        with clock.freeze(when), ctxmod.use(user_seq=_uid(s, who) if who else None, actor_kind="user", actor_label=who or "방문자"):
            status, body = judge_open(s, res["draft_no"], token, sess=sess, cookie=None, ip=ERP_IP, ua="Mozilla/5.0 Chrome/126")
        if who == drafter:
            if status != 200:
                raise RuntimeError(f"시연 seed: 작성 화면 주소를 열 수 없습니다({body.get('result')}).")
            doc_seq = body["doc_seq"]
    s.flush()
    return {"draft_no": res["draft_no"], "draft_seq": d.draft_seq, "doc_seq": doc_seq}


def _fetch_attachment(s: Session, draft_seq: int, at: datetime, content: bytes) -> None:
    """`SY.ATTACH.FETCH`가 ERP에서 받아 온 것으로 만든다: 파일 저장, 크기·해시 대조 결과 `완료`, 연동 기록(동기, 보냄) 한 줄."""
    from ...ex.models import ExDraft
    from ...sy.attach_services import _store

    d = s.get(ExDraft, draft_seq)
    f = s.scalars(select(SyAttachFile).where(SyAttachFile.attach_group_seq == d.attach_group_seq, SyAttachFile.serl == 1)).one()
    if len(content) != f.erp_size or hashlib.sha256(content).hexdigest() != f.erp_hash.lower():
        raise RuntimeError("시연 seed: 첨부의 크기·해시가 IF-GW-02 본문과 다릅니다.")
    with clock.freeze(at), ctxmod.use(actor_kind="system", actor_label="SY.ATTACH.FETCH"):
        f.storage_key, f.file_hash, f.file_size = _store(content), f.erp_hash.lower(), len(content)
        f.fetch_status, f.fetch_try, f.fetch_error = "완료", 1, None
        s.add(IfLog(direction=code("1515", "보냄"), call_kind=code("1518", "동기"), if_no="IF-GW-02",
                    if_key=f"GET /if/v1/erp/files/{f.erp_file_ref} {f.file_name}"[:100], request_id=_rid(f"fetch/{f.erp_file_ref}"),
                    account_id="gw-to-erp", started_at=at, ended_at=at + timedelta(milliseconds=210), elapsed_ms=210, http_status=200,
                    agent_result=_res("성공"), agent_detail="크기·해시 일치, 첨부 완료", gw_result=_res("성공"),
                    gw_detail="크기·해시 일치, 첨부 완료", processed_count=1, body_is_summary=False, created_at=at))
        s.flush()


# ================================================================ 본체


def run(s: Session) -> None:
    from ...ap import registration as ap_registration
    from ...ex import registration as ex_registration
    from ...nt.hooks import install as install_nt_hooks

    # `gw reset`은 앱을 만들지 않으므로 처리 사이의 등록(03↔04·02, 알림 엔진)을 여기서 한다. 여러 번 불러도 겹쳐 걸리지 않는다.
    ap_registration.install()
    ex_registration.install()
    install_nt_hooks()

    _preload_serial(s, "AP_DOC_ID", date(2026, 11, 16), None, 4)  # B-1 = 000005
    _preload_serial(s, "AP_DOC_ID", date(2026, 11, 18), None, 6)  # B-2 = 000007
    _preload_serial(s, "AP_DOC_ID", date(2027, 1, 14), None, 1)  # D = 000002
    _preload_serial(s, "AP_DOC_ID", date(2027, 1, 15), None, 2)  # C = 000003

    _doc_a(s)
    b1_seq = _doc_b1(s)
    _doc_b2(s, b1_seq)
    _erp_done_docs(s)
    _absence(s)
    _doc_d(s)
    _doc_c(s)
    _views_late(s)
    s.flush()


# ---------------------------------------------------------------- 문서 A


def _doc_a(s: Session) -> None:
    """실행예산 품의서(연동, 대외비). 03 7.13절 문서 A, 04 7.13절 문서 A."""
    _preload_serial(s, "AP_DOC_NO", date(2026, 3, 12), "PBG", 3)  # A = PBG-2026-0004
    folder_at = T(2026, 3, 9, 9, 40)
    with _as(s, KIM, folder_at):  # 03-10 개인문서함 묶음: 자동 담기 양식 `실행예산 품의서(연동)`(03 7.13절 개인문서함)
        f = folder_save(_uid(s, KIM), {"name": PJT, "show_progress_yn": True, "show_done_yn": True,
                                       "auto_form_seqs": [form_get("ERP_PJT_BGT", session=s)["form_seq"]]}, session=s)
    s.info["demo_folder_seq"] = f["folder_seq"]
    r = _receive(s, _budget(), T(2026, 3, 9, 9, 52, 10), [(T(2026, 3, 9, 9, 52, 31), KIM)], doc_name="A")
    out = _submit(s, r["doc_seq"], KIM, T(2026, 3, 9, 10, 0, 5))
    _expect(out["doc_id"], ID_A, "문서 A의 결재 문서 ID")
    _act(s, ID_A, "승인", JUNG, T(2026, 3, 10, 9, 30), "해당 기안을 승인합니다.")
    _act(s, ID_A, "협조", LIM, T(2026, 3, 10, 16, 20), "동의. 예산과목별 금액을 확인하였습니다.", "동의")
    _act(s, ID_A, "승인", BAE, T(2026, 3, 11, 11, 0), "해당 기안을 승인합니다.")
    done = _act(s, ID_A, "승인", KANG, T(2026, 3, 12, 14, 0), "승인합니다.")
    _expect(done["doc_no"], NO_A, "문서 A의 문서번호")
    # ERP 예산확정 → IF-GW-04 확정성공(회신 1, 14:01, 확정자 강태호)
    _reply(s, ID_A, T(2026, 3, 12, 14, 1), {
        "doc_kind_cd": "PjtBudget", "erp_doc_no": "202603090001", "appr_round": 1, "reply_serl": 1, "reply_kind": "확정성공",
        "reason": None, "erp_status": "결재완료", "confirm_name": "예산확정", "confirmed_at": "2026-03-12", "confirmer_emp_no": KANG,
        "confirmer_name": "강태호", "slip_no": None, "acct_slip_no": None, "erp_user_name": None,
        "result": {"budget_no": "202603090001", "rev": 0, "confirm_name": "예산확정", "confirmed_at": "2026-03-12", "confirmer": "강태호",
                   "erp_status": "결재완료"}})


def _reply(s: Session, doc_id: str, at: datetime, body: dict) -> None:
    """ERP가 보낸 IF-GW-04 확정 회신을 받는다(연동 기록 한 줄 + `receive_result`). 메일은 그 1분 뒤 돈 것으로 만든다."""
    p = {"appr_doc_id": doc_id, **body}
    rid = _rid(f"reply/{doc_id}/{body['reply_serl']}")
    with clock.freeze(at), ctxmod.use(user_seq=None, actor_kind="if", actor_label="연동:erp-to-gw", client_ip=ERP_IP):
        r = receive_result(s, rid, p)
    d = s.scalars(select(ApDoc).where(ApDoc.doc_id == doc_id)).one()
    _log_recv(s, if_no="IF-GW-04", key=doc_id, call="대기열", at=at, request_id=rid, summary=json.dumps(
        {"result": "ok", "processed": r.processed, "warnings": r.warnings}, ensure_ascii=False), detail="성공", payload=p,
        grade=d.sec_grade, processed=r.processed, skipped=r.skipped)
    _mails(s, at)


# ---------------------------------------------------------------- 문서 B-1, B-2


def _doc_b1(s: Session) -> int:
    r = _receive(s, _purchase(1), T(2026, 11, 16, 9, 31, 8), [(T(2026, 11, 16, 9, 31, 20), LEE)], doc_name="B1")
    out = _submit(s, r["doc_seq"], LEE, T(2026, 11, 16, 9, 40, 12))
    _expect(out["doc_id"], ID_B1, "문서 B-1의 결재 문서 ID")
    _act(s, ID_B1, "협조", KIM, T(2026, 11, 16, 14, 10, 5), "동의. 2호기 일정에 맞습니다.", "동의")
    _act(s, ID_B1, "반려", NOH, T(2026, 11, 17, 10, 20, 30), "견적 비교표가 첨부되지 않음")
    return r["doc_seq"]


def _doc_b2(s: Session, b1_seq: int) -> None:
    _preload_serial(s, "AP_DOC_NO", date(2026, 11, 19), "PPR", 30)  # B-2 = PPR-2026-0031
    content = _attachment_bytes()
    p = _purchase(2)
    p["attachments"] = [{"file_name": ATTACH_NAME, "size": len(content), "hash": hashlib.sha256(content).hexdigest(),
                         "url": "https://erp.example.local/if/v1/erp/files/1203-1"}]
    # 09:12:06 로그인 전 주소를 열어 `로그인필요`, 09:13:01 로그인한 뒤 열어 성공(04 7.13절 주소 열기 기록)
    r = _receive(s, p, T(2026, 11, 18, 9, 12, 4), [(T(2026, 11, 18, 9, 12, 6), None), (T(2026, 11, 18, 9, 13, 1), LEE)], doc_name="B2")
    _fetch_attachment(s, r["draft_seq"], T(2026, 11, 18, 9, 12, 31), content)
    out = _submit(s, r["doc_seq"], LEE, T(2026, 11, 18, 9, 20, 11))
    _expect(out["doc_id"], ID_B2, "문서 B-2의 결재 문서 ID")
    _view(s, ID_B2, LEE, T(2026, 11, 18, 9, 20, 40), "결재함")  # 03 7.13절 열람 이력(자체 견본)
    _view(s, ID_B2, KIM, T(2026, 11, 18, 10, 58), "알림")
    _act(s, ID_B2, "협조", KIM, T(2026, 11, 18, 11, 5, 40), "동의. 견적 비교표 확인했습니다.", "동의")
    _view(s, ID_B2, NOH, T(2026, 11, 18, 15, 31), "결재함")
    _attach_view(s, NOH, T(2026, 11, 18, 15, 33))
    _act(s, ID_B2, "승인", NOH, T(2026, 11, 18, 15, 40, 2), "해당 기안을 승인합니다.")
    _view(s, ID_B2, BAE, T(2026, 11, 19, 9, 55), "알림")
    _attach_view(s, BAE, T(2026, 11, 19, 9, 57))
    done = _act(s, ID_B2, "전결", BAE, T(2026, 11, 19, 10, 2, 15), "전결합니다.")
    _expect(done["doc_no"], NO_B2, "문서 B-2의 문서번호")
    _reply(s, ID_B2, T(2026, 11, 19, 10, 2, 41), {
        "doc_kind_cd": "ApprovalReqPMS", "erp_doc_no": "PUApproReq202611160002", "appr_round": 2, "reply_serl": 1,
        "reply_kind": "확정성공", "reason": None, "erp_status": "결재완료", "confirm_name": "구매품의확정", "confirmed_at": "2026-11-19",
        "confirmer_emp_no": BAE, "confirmer_name": "배성훈", "slip_no": None, "acct_slip_no": None, "erp_user_name": None,
        "result": {"confirm_name": "구매품의확정", "confirmed_at": "2026-11-19", "confirmer": "배성훈", "erp_status": "결재완료"}})
    _view(s, ID_B2, LEE, T(2026, 11, 19, 10, 5), "알림")
    with _as(s, LEE, T(2026, 11, 19, 10, 30)):  # 결재의견 포함 인쇄(직인 없음: 연동 양식)
        res = ap_print(ID_B2, _uid(s, LEE), opinions=True, session=s)
        if not res["ok"]:
            raise RuntimeError("시연 seed: 문서 B-2 인쇄가 거부되었습니다.")
    _ = b1_seq


def _attach_view(s: Session, emp: str, when: datetime) -> None:
    """대외비 첨부는 내려받지 않고 화면 보기만(`sy_attach_view_log` 결과 `화면보기`, 01 7.17절)."""
    with _as(s, emp, when):
        ap_attach_get(ID_B2, 1, _uid(s, emp), page=1, client_ip="10.20.1.10", session=s)


# ---------------------------------------------------------------- ERP가 가진 나머지 완료 문서

# ERP 시연 seed에는 없으나 그룹웨어 결재선(프로젝트 전표 R3P: 프로젝트 PM 협조 → 재무팀장)이 요구하는 김도윤의 협조(ERP seed가 고칠 일).
# 문서 ID -> (협조 시각, 의견). 시각은 상신과 임수빈의 승인 사이다. 이 협조 이벤트는 ERP가 가진 이벤트 순번과 한 칸씩 어긋난다.
GW_ONLY_COOP = {
    "GW20261218-000001": ("2026-12-18 16:40:00", "동의. 프로젝트 비용으로 처리합니다."),
    "GW20261222-000001": ("2026-12-22 11:30:00", "동의. 프로젝트 비용으로 처리합니다."),
    "GW20261226-000001": ("2026-12-26 14:20:00", "동의. 외주 가공비 내역을 확인하였습니다."),
}
FIXTURE = Path(__file__).resolve().parents[3] / "demo_fixture" / "erp_appr_docs.json"


def erp_done_docs() -> list[dict]:
    """견본 파일의 ERP 완료 문서 21건을 상신 시각 순서로(같은 날 결재 문서 ID 일련이 상신 순서로 나온다)."""
    docs = json.loads(FIXTURE.read_text(encoding="utf-8"))
    return sorted(docs, key=lambda d: d["events"][0]["event_at"])


def _t(text: str) -> datetime:
    return datetime.fromisoformat(text.replace("T", " ")[:19])


def _erp_done_doc(s: Session, d: dict) -> None:
    """ERP가 가진 문서 하나를 ERP의 처리자·시각 그대로 완료까지 만든다(마지막 `완료` 이벤트는 처리 함수가 만든다)."""
    p, ev, doc_id = dict(d["draft"]), d["events"], d["appr_doc_id"]
    # ERP의 프로젝트 없는 회계전표는 등급·출처를 비워(null) 보내는데 그룹웨어는 비면 422로 받지 않는다(`ex/receive.py`). 문서 C 견본과 같이 채운다.
    if p.get("sec_grade") is None:
        p["sec_grade"] = "사내"
    if p.get("data_origin") is None:
        p["data_origin"] = "자사"
    drafter, name = p["drafter_emp_no"], f"E{d['erp_link_seq']}"
    asked = _t(d["requested_at"])
    r = _receive(s, p, asked + timedelta(seconds=2), [(asked + timedelta(seconds=14), drafter)], doc_name=name)
    if ev[0]["event_kind"] != "상신" or ev[0]["actor_emp_no"] != drafter:
        raise RuntimeError(f"시연 seed: ERP 문서 {doc_id}의 첫 이벤트가 기안자의 상신이 아닙니다.")
    out = _submit(s, r["doc_seq"], drafter, _t(ev[0]["event_at"]))
    _expect(out["doc_id"], doc_id, f"ERP 문서 {p['erp_doc_no']}의 결재 문서 ID")
    steps = [e for e in ev[1:] if e["event_kind"] != "완료"]
    if ev[-1]["event_kind"] != "완료" or not steps:
        raise RuntimeError(f"시연 seed: ERP 문서 {doc_id}의 이벤트 끝이 완료가 아닙니다.")
    dd = s.scalars(select(ApDoc).where(ApDoc.doc_id == doc_id)).one()
    gw_actors = [ln.emp_no for ln in s.scalars(select(ApLine).where(ApLine.doc_seq == dd.doc_seq, ApLine.line_no > 0)
                                               .order_by(ApLine.line_no))]
    erp_actors = [e["actor_emp_no"] for e in steps]
    if gw_actors != erp_actors:
        extra = GW_ONLY_COOP.get(doc_id)
        if extra is None or gw_actors != [KIM, *erp_actors]:
            raise RuntimeError(f"시연 seed: ERP 문서 {doc_id}의 처리자 {erp_actors}가 그룹웨어 결재선 {gw_actors}과 다릅니다. "
                               "ERP가 가진 처리자를 확인하십시오.")
        # 프로젝트 전표의 결재선은 프로젝트 PM의 협조 칸이 고정 칸이다(`al/seed/s660_rules.py` R3P). ERP seed에는 그 협조 이벤트가 없다.
        steps = [{"event_kind": "협조", "actor_emp_no": KIM, "event_at": extra[0], "comment": extra[1]}, *steps]
    done = None
    for k, e in enumerate(steps):
        if k == len(steps) - 1:  # 마지막 처리 직전에 문서번호 줄기를 맞춘다(완료 때 다음 번호를 받는다)
            prefix, year, serial = d["appr_doc_no"].split("-")
            _preload_serial(s, "AP_DOC_NO", _t(e["event_at"]).date(), prefix, int(serial) - 1)
        done = _act(s, doc_id, e["event_kind"], e["actor_emp_no"], _t(e["event_at"]) if isinstance(e["event_at"], str) else e["event_at"], e["comment"],
                    "동의" if e["event_kind"] == "협조" else None)
    _expect(done["doc_no"], d["appr_doc_no"], f"ERP 문서 {p['erp_doc_no']}의 문서번호")
    body = {k: v for k, v in d["reply"].items() if k != "appr_doc_id"}
    _reply(s, doc_id, _t(d["reply_at"]), body)


def _erp_done_docs(s: Session) -> None:
    for d in erp_done_docs():
        _erp_done_doc(s, d)
    # 이미 끝난 지난 일의 알림은 받은 사람이 읽은 것으로 둔다(김도윤·조현우 등 시연 주인공의 알림 종에 옛 알림이 쌓여 보이지 않게).
    # 문서 A·B·C·D의 알림은 그대로(시연 견본의 카드)다. 처리한 때(닫힌 시각, 없으면 알림이 생긴 시각) 10분 뒤에 읽었다.
    seqs = list(s.scalars(select(ApDoc.doc_seq).where(ApDoc.doc_id.in_([d["appr_doc_id"] for d in erp_done_docs()]))))
    for it in s.scalars(select(NtItem).where(NtItem.ref_table == "ap_doc", NtItem.ref_seq.in_(seqs))):
        it.read_at = (it.closed_at or it.created_at) + timedelta(minutes=10)
    # 문서마다 완료 직전에 줄기 값을 맞췄으므로 줄기 끝 값은 마지막으로 처리한 문서의 번호다. 그 줄기에서 실제로 나온 가장 큰 일련으로 되돌려
    # 다음 번호가 이어지게 한다(문서 B-2 `PPR-2026-0031` 뒤에는 0032).
    top: dict[str, int] = {}
    for no in s.scalars(select(ApDoc.doc_no).where(ApDoc.doc_no.is_not(None))):
        prefix, year, serial = no.split("-")
        top[f"{prefix}-{year}-"] = max(top.get(f"{prefix}-{year}-", 0), int(serial))
    for row in s.scalars(select(SyExtKeySeq).where(SyExtKeySeq.stem.in_(list(top)))):
        row.last_serial = max(row.last_serial, top[row.stem])
    s.flush()


# ---------------------------------------------------------------- 부재, 문서 D, 문서 C


def _absence(s: Session) -> None:
    """임수빈이 2027-01-08에 본인 화면(02-06)에서 설정. 시작일이 미래라 `예정`이고, 01-15 05:10 `AL.DAILY`가 `진행`으로 바꾼다(02 7.13절)."""
    with _as(s, LIM, T(2027, 1, 8, 10, 0)):
        absence_save({"from_date": "2027-01-15", "to_date": "2027-01-19", "reason": "휴가", "delegate_emp_no": JO},
                     user=_uid(s, LIM), session=s)
    _mails(s, T(2027, 1, 8, 10, 0))


def _doc_d(s: Session) -> None:
    """기안서(일반, 사내). 04의 작성 건·연동 기록이 없다."""
    from ...al.services import line_suggest

    when = T(2027, 1, 14, 13, 30)
    with _as(s, KIM, when):
        sug = line_suggest("GEN_DRAFT", KIM, None, None, None, {"sec_grade": "사내"}, None, session=s)
        lines = {"approvals": [{"order": x["order"], "line_kind": x["line_kind"], "emp_no": x["emp_no"]} for x in sug["steps"]],
                 "receivers": [], "viewers": []}
        body = {"tpl_cd": "TPL_DRAFT", "tpl_rev": 1, "parts": [{"part_no": 2, "kind": "자유 본문", "html":
                "<p>2호기 Catch-Up CU-001 실행에 따라 용접 야간 2교대를 운영하고자 합니다.</p>"}]}
        r = draft_save(_uid(s, KIM), {"form_seq": form_get("GEN_DRAFT", session=s)["form_seq"],
                                      "title": "2호기 Catch-Up CU-001 실행에 따른 용접 야간 2교대 운영", "body": body, "lines": lines},
                       session=s)
    out = _submit(s, r["doc_seq"], KIM, when)
    _expect(out["doc_id"], ID_D, "문서 D의 결재 문서 ID")
    with _as(s, KIM, T(2027, 1, 14, 13, 31)):  # 개인문서함: D는 직접 담는다(03 7.13절)
        folder_add_docs(_uid(s, KIM), s.info["demo_folder_seq"], [ID_D], session=s)
    _act(s, ID_D, "승인", JUNG, T(2027, 1, 14, 17, 5), "해당 기안을 승인합니다.")
    _act(s, ID_D, "보류", BAE, T(2027, 1, 15, 16, 40), "야간 안전관리 계획을 붙여 주십시오")


def _doc_c(s: Session) -> None:
    """회계전표(연동, 사내). 결재자 임수빈이 부재라 대결자 조현우의 `결재할 문서`에 들어간다."""
    # 01-15 05:10 `AL.DAILY`: 임수빈의 부재 `예정` → `진행`(03 `ap_on_absence_change` `시작`)
    with clock.freeze(T(2027, 1, 15, 5, 10)), ctxmod.use(actor_kind="system", actor_label="AL.DAILY"):
        run_daily(s, today=date(2027, 1, 15))
    r = _receive(s, _slip(), T(2027, 1, 15, 14, 12, 30), [(T(2027, 1, 15, 14, 12, 44), HWANG)], doc_name="C")
    out = _submit(s, r["doc_seq"], HWANG, T(2027, 1, 15, 14, 20, 8))
    _expect(out["doc_id"], ID_C, "문서 C의 결재 문서 ID")


def _views_late(s: Session) -> None:
    """D(2027-01-18) 10:05 윤가영(보안감사)이 문서 B-2의 결재 문서 ID를 주소창에 넣어 열었다가 거부된다(03 7.13절 열람이력)."""
    out = _view(s, ID_B2, YUN, T(2027, 1, 18, 10, 5), "주소직접")
    if out["ok"]:
        raise RuntimeError("시연 seed: 관계 없는 보안감사가 문서를 볼 수 있습니다.")
