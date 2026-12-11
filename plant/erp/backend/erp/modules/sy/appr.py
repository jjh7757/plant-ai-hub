"""결재 연동 ERP 쪽 공통 처리 (ERP 01 4.6·7.9절, 연동 계약 4.1·5.1절).

문서 종류별 처리(본문 만들기·확정·진행·확정취소)는 02·03·05가 `plant_common.approval`의 장식자로 등록한다.
여기는 흐름만 갖는다: 회차, 작성중 잠금, IF-GW-02 동기 호출, IF-GW-03 이벤트 반영, IF-GW-04 회신, IF-GW-05 조회.

원천 문서의 머리 테이블은 전자결재문서설정 상세(`sy_appr_doc_prog`)의 머리테이블·Seq컨트롤명·번호컨트롤명이 가리킨다.
그 테이블에는 `appr_status`(1008), `appr_doc_id`, `appr_round` 칸이 있어야 한다(ERP 개요 4.5절).

그룹웨어가 아직 없으므로 IF-GW-02·05 호출은 `set_gw_client()`로 갈아 끼운다. 기본은 환경 변수
`ERP_GW_MODE`(fake = `FakeGw`, http = 연동계정 `erp-to-gw`의 상대주소로 서명해 호출).

모듈이 쓰는 처리:

| 처리 | 언제 |
|---|---|
| `assert_editable(doc_kind_cd, doc_seq, appr_status)` | 원천 문서 저장·삭제 전. 결재중·보류·결재완료·유효한 작성중이면 409 |
| `submit(doc_kind_cd, doc_seq, user)` | [결재상신] (`POST /api/v1/sy/appr/{doc_kind_cd}/{erp_doc_seq}/submit`) |
| `cancel_confirmed(doc_kind_cd, doc_seq, user, reason, has_next=False)` | 결재완료 문서의 확정취소 |
| `reconfirm(link_seq, user)` | [확정재실행] (5.61절) |
| `@appr_access("문서종류")` | 결재상신·결재상태 앞의 문서 단위 접근 검사 등록(`fn(session, user, doc_seq)`, 권한이 없으면 `Forbidden`). 등록이 없는 종류는 화면 권한만. 02 실행예산·03 구매품의가 등록한다 |

확정 처리가 실패하면 그 쓰기를 되돌린 뒤 문서 종류의 `@appr_confirm_failed("확정명")`을 같은 트랜잭션에서 부른다(원천 문서에 사유 남기기).
"""

from __future__ import annotations

import inspect
import json
import uuid
from datetime import datetime, timedelta
from typing import Any, Protocol

from sqlalchemy import Table, select, update
from sqlalchemy.orm import Session

from plant_common import approval as reg
from plant_common import attach as attachmod
from plant_common import clock
from plant_common import context as ctxmod
from plant_common.audit import log_change
from plant_common.codes import code, code_name
from plant_common.db import current_session
from plant_common.errors import AppError, Conflict, Forbidden, Invalid, NotFound
from plant_common.integration import accounts
from plant_common.integration.client import IfClient, IfResponse, failure_note
from plant_common.integration.iflog import result_value, write_if_log
from plant_common.integration.inbound import InboundRequest, InboundResult, if_endpoint
from plant_common.integration.outbox import enqueue, outbound
from plant_common.security import sha256_hex
from plant_common.system import cfg
from plant_common.web import Principal

from ...db import Base
from ..hr.models import HrEmp
from ..da.models import DaDept
from .models import SyApprDocCfg, SyApprDocProg, SyApprLink, SyApprLinkEvent, SyUser

# ---------------------------------------------------------------- 그룹웨어 호출


class GwClient(Protocol):
    def create_draft(self, payload: dict, request_id: str) -> IfResponse: ...

    def approval_status(self, params: dict) -> IfResponse: ...


class FakeGw:
    """그룹웨어가 없는 동안의 가짜 응답(IF-GW-02 200, IF-GW-05 404)."""

    def __init__(self) -> None:
        self.drafts: dict[tuple, dict] = {}
        self.calls: list[tuple[str, dict]] = []
        self.next_status: int | None = None  # 시험에서 응답 상태를 바꿀 때
        self.next_body: dict | None = None

    def create_draft(self, payload: dict, request_id: str) -> IfResponse:
        self.calls.append(("drafts", payload))
        if self.next_status:
            st, body = self.next_status, self.next_body or {}
            self.next_status, self.next_body = None, None
            return IfResponse(st, body, json.dumps(body, ensure_ascii=False), 1, request_id)
        key = (payload["doc_kind_cd"], payload["erp_doc_no"], payload["appr_round"])
        reissued = key in self.drafts
        if not reissued:
            n = len(self.drafts) + 1
            self.drafts[key] = {"draft_no": f"EX{clock.today():%Y%m%d}-{n:04d}",
                                "expires_at": (clock.now() + timedelta(minutes=30)).isoformat()}
        d = self.drafts[key]
        body = {"draft_no": d["draft_no"], "expires_at": d["expires_at"], "reissued": reissued,
                "compose_url": f"http://localhost:8400/approval/compose/erp/{d['draft_no']}#{uuid.uuid4().hex}",
                "suggest": {"blocks": 0, "warnings": 0}}
        return IfResponse(200, body, json.dumps(body), 1, request_id)

    def approval_status(self, params: dict) -> IfResponse:
        self.calls.append(("status", params))
        return IfResponse(404, {"code": "없음", "message": "그룹웨어 없음(가짜)"}, "", 1, str(uuid.uuid4()))


class HttpGw:
    def _client(self) -> IfClient:
        s = current_session()
        acct = accounts.send_account_for(s, "그룹웨어")
        if acct is None:
            raise Conflict("그룹웨어로 보낼 연동 계정(erp-to-gw)이 없거나 인증키가 없습니다.")
        return IfClient(base_url=acct.base_url or "", account_id=acct.account_id,
                        sign_key=accounts.sign_key_for_send(acct), timeout=10)

    def create_draft(self, payload: dict, request_id: str) -> IfResponse:
        return self._client().request("POST", "/if/v1/gw/drafts", payload=payload, request_id=request_id)

    def approval_status(self, params: dict) -> IfResponse:
        return self._client().request("GET", "/if/v1/gw/approval-status", params=params)


_gw: GwClient | None = None


def set_gw_client(c: GwClient | None) -> None:
    global _gw
    _gw = c


def gw() -> GwClient:
    global _gw
    if _gw is None:
        settings = cfg().extra.get("settings")
        _gw = HttpGw() if settings and settings.gw_mode == "http" else FakeGw()
    return _gw


# IF-GW-04는 대기열로 보낸다
outbound("IF-GW-04", path="/if/v1/gw/approval-results")

# ---------------------------------------------------------------- 문서 종류별 접근 검사 (문서 단위 권한)

ACCESS: dict[str, Any] = {}  # 문서 종류(doc_kind_cd) → fn(session, user, doc_seq). 권한이 없으면 `Forbidden`


def appr_access(doc_kind_cd: str):
    """결재상신·결재상태가 본문·상태를 만들기 전에 부르는 문서 단위 접근 검사를 문서 종류별로 등록한다.

    ```python
    @appr_access("PjtBudget")
    def budget_access(session, user, doc_seq) -> None:
        pj.assert_projects_access(session, user, [session.get(PjBudget, doc_seq).pjt_seq])   # 권한이 없으면 Forbidden
    ```

    등록이 없는 종류는 화면 권한만 본다(전표 `Slip`은 코드권한이 2차라 등록하지 않는다). 등록된 종류는 문서가
    없을 때도 권한이 없을 때와 같은 403이다(문서 번호를 넣어 보며 있는지 알아내지 못하게).
    """

    def deco(fn):
        if doc_kind_cd in ACCESS and ACCESS[doc_kind_cd].__module__ != fn.__module__:
            raise ValueError(f"결재 접근 검사 '{doc_kind_cd}'이 이미 등록되어 있습니다({ACCESS[doc_kind_cd].__module__}).")
        ACCESS[doc_kind_cd] = fn
        return fn

    return deco


def check_access(s: Session, user: Principal, c: SyApprDocCfg, doc_seq: int) -> None:
    fn = ACCESS.get(c.doc_kind_cd)
    if fn is None:
        return
    prog = doc_prog(s, c)
    head = Base.metadata.tables[prog.head_table]
    col = head.c[prog.seq_ctrl_name]
    if s.scalar(select(col).where(col == doc_seq)) is None:
        raise Forbidden("권한이 없거나 없는 문서입니다.")
    fn(s, user, doc_seq)

# ---------------------------------------------------------------- 원천 문서 다루기


def _ls(name: str) -> str:
    return code("1009", name)


def _as(name: str) -> str:
    return code("1008", name)


def doc_cfg(s: Session, doc_kind_cd: str) -> SyApprDocCfg:
    c = s.scalars(select(SyApprDocCfg).where(SyApprDocCfg.doc_kind_cd == doc_kind_cd)).first()
    if c is None:
        raise NotFound(f"전자결재문서설정에 '{doc_kind_cd}'가 없습니다.")
    return c


def doc_prog(s: Session, c: SyApprDocCfg) -> SyApprDocProg:
    p = s.scalars(select(SyApprDocProg).where(SyApprDocProg.doc_kind_seq == c.doc_kind_seq)
                  .order_by(SyApprDocProg.serl)).first()
    if p is None or not p.head_table:
        raise Conflict(f"전자결재문서설정 '{c.doc_kind_name}'에 화면(머리테이블)이 등록되지 않았습니다.")
    return p


class SourceDoc:
    """원천 문서 머리 한 줄을 테이블 이름으로 다룬다(모듈 모델을 몰라도 되게)."""

    def __init__(self, s: Session, prog: SyApprDocProg, doc_seq: int):
        self.s = s
        self.table: Table = Base.metadata.tables[prog.head_table]
        self.key = self.table.c[prog.seq_ctrl_name]
        self.no_col = self.table.c[prog.no_ctrl_name]
        self.doc_seq = doc_seq
        row = s.execute(select(self.table).where(self.key == doc_seq)).mappings().first()
        if row is None:
            raise NotFound("원천 문서가 없습니다.")
        self.row = dict(row)

    @property
    def doc_no(self) -> str:
        return str(self.row[self.no_col.name])

    @property
    def appr_status(self) -> str | None:
        return self.row.get("appr_status")

    def set(self, **values: Any) -> None:
        self.s.execute(update(self.table).where(self.key == self.doc_seq).values(**values))
        self.row.update(values)


def _links(s: Session, c: SyApprDocCfg, doc_seq: int) -> list[SyApprLink]:
    return list(s.scalars(select(SyApprLink).where(SyApprLink.doc_kind_seq == c.doc_kind_seq,
                                                    SyApprLink.erp_doc_seq == doc_seq)
                          .order_by(SyApprLink.appr_round.desc())))


def _valid_composing(link: SyApprLink | None) -> bool:
    return bool(link and link.link_status == _ls("작성중") and link.compose_expires_at
                and clock.now() < link.compose_expires_at)


def assert_editable(doc_kind_cd: str, doc_seq: int, appr_status: str | None, *, session: Session | None = None) -> None:
    """원천 문서를 고치거나 지울 수 있는지(4.6절 표). 막히면 409."""
    s = session or current_session()
    name = code_name(appr_status) if appr_status else "상신전"
    if name in ("결재중", "보류"):
        raise Conflict("결재가 진행 중인 문서는 고칠 수 없습니다.")
    if name == "결재완료":
        raise Conflict("결재가 끝난 문서입니다. 고치려면 확정취소하십시오.")
    c = s.scalars(select(SyApprDocCfg).where(SyApprDocCfg.doc_kind_cd == doc_kind_cd)).first()
    if c is not None:
        links = _links(s, c, doc_seq)
        if links and _valid_composing(links[0]):
            raise Conflict("그룹웨어에서 결재 문서를 작성 중입니다. 작성 화면의 유효 시각까지 고칠 수 없습니다.")


def _emp_of(s: Session, user_seq: int | None) -> HrEmp | None:
    u = s.get(SyUser, user_seq) if user_seq else None
    return s.get(HrEmp, u.emp_seq) if u and u.emp_seq else None


def _user_by_emp_no(s: Session, emp_no: str | None) -> SyUser | None:
    if not emp_no:
        return None
    e = s.scalars(select(HrEmp).where(HrEmp.emp_no == emp_no)).first()
    return s.scalars(select(SyUser).where(SyUser.emp_seq == e.emp_seq)).first() if e else None


# ---------------------------------------------------------------- 결재상신 (7.9절)

DEFAULT_SEC_GRADE = 2  # 사내 (개요 4.6절 등급 1 공개·2 사내·3 대외비·4 통제기술)
DEFAULT_DATA_ORIGIN = 1  # 자사 (출처 1 자사·2 발주처 제공·3 라이선서 제공)


def submit(doc_kind_cd: str, doc_seq: int, user: Principal, *, session: Session | None = None) -> dict:
    s = session or current_session()
    c = doc_cfg(s, doc_kind_cd)
    if not c.use_yn:  # 1
        raise Conflict(f"'{c.doc_kind_name}'은(는) 결재 연동을 쓰지 않습니다.")
    check_access(s, user, c, doc_seq)  # 문서 단위 권한(등록된 종류만). 본문을 만들기 전에 본다
    prog = doc_prog(s, c)
    doc = SourceDoc(s, prog, doc_seq)
    st = code_name(doc.appr_status) if doc.appr_status else "상신전"
    if st not in ("상신전", "반려"):  # 2
        raise Conflict(f"결재상태가 '{st}'인 문서는 상신할 수 없습니다.")
    links = _links(s, c, doc_seq)
    last = links[0] if links else None
    reuse = None
    if _valid_composing(last):
        if last.drafter_user_seq != user.user_seq:
            drafter = _emp_of(s, last.drafter_user_seq)
            raise Conflict(f"기안자 {drafter.emp_name if drafter else last.drafter_emp_no}이(가) 작성 중입니다.")
        reuse = last
    appr_round = reuse.appr_round if reuse else ((last.appr_round if last else 0) + 1)  # 3
    payload, emp, sec_grade = _draft_payload(s, c, doc, doc_seq, user, appr_round)  # 4
    body_hash = sha256_hex(json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str))
    requested_at = clock.now()
    # 5. 그룹웨어 호출과 그 기록(`if_log`, 업무가 되돌려져도 남게 따로 연 세션에서 커밋)을 **주 세션이 쓰기 전에** 한다.
    #    주 세션이 연동 건을 먼저 쓰면(flush) SQLite 파일 DB에서는 그 쓰기 잠금이 트랜잭션 끝까지 남아 기록 세션의
    #    커밋이 `database is locked`로 실패한다(500). 여기까지 주 세션은 읽기만 했다. 연동 건은 응답을 본 뒤 쓴다.
    resp = _call_draft(payload)
    if resp.status == 409 and isinstance(resp.body, dict) and resp.body.get("code") == "duplicate_request":
        # `_call_draft`는 늘 새 요청 ID를 쓰므로 이 409는 송신 결함이 아니면 가로챈 같은 요청이 먼저 도착한 것이다(기록에 드러난다).
        # IF-GW-02만은 새 요청 ID로 한 번 더 부른다: 그룹웨어가 같은 작성 건의 주소를 재발급해 먼저 나간 주소를 쓸 수 없게 한다
        # (그룹웨어 04 7.2절 ⑦, 연동 계약 6절 "재처리"). 대기열 송신은 다시 보내지 않고 실패로 둔다.
        resp = _call_draft(payload)
    if reuse is None:
        link = SyApprLink(biz_unit_seq=doc.row.get("biz_unit_seq"), doc_kind_seq=c.doc_kind_seq, erp_doc_seq=doc_seq,
                          erp_doc_no=doc.doc_no, appr_round=appr_round, link_status=_ls("작성중"),
                          drafter_user_seq=user.user_seq, drafter_emp_no=emp.emp_no, requested_at=requested_at,
                          sec_grade=sec_grade, last_event_serl=0, last_reply_serl=0)
    else:
        link = reuse
    link.body_hash = body_hash
    if resp.ok:
        body = resp.body or {}
        if reuse is None:
            s.add(link)
        link.gw_draft_no = body.get("draft_no")
        if not link.compose_expires_at:
            link.compose_expires_at = _parse_dt(body.get("expires_at"))
        s.flush()
        msg = "그룹웨어 결재 작성 화면을 엽니다."
        if (body.get("suggest") or {}).get("blocks", 0) > 0:
            msg += " 그룹웨어에서 결재선을 확인하십시오."
        return {"message": msg, "open_url": body.get("compose_url"), "result": {"appr_round": appr_round,
                                                                             "draft_no": link.gw_draft_no}}
    err = (resp.body or {}).get("message") if isinstance(resp.body, dict) else None
    err_code = (resp.body or {}).get("code") if isinstance(resp.body, dict) else None
    if reuse is not None:  # 같은 기안자의 재상신 실패: 건은 그대로(작성중) 둔다
        s.flush()
        raise _Keep(f"결재상신에 실패했습니다: {err or resp.error or resp.status}")
    if resp.status == 409 and err_code in ("회차종료", "회차지남", "회차만료"):
        link.link_status = _ls("만료")  # 만료로 남겨 다음 상신이 회차를 올리게 한다
        s.add(link)
        s.flush()
        raise _Keep(err or "결재 회차가 끝났습니다. 다시 상신하면 회차가 올라갑니다.")
    # 그 밖의 실패(422·시간 초과·연결 오류·5xx): 건을 남기지 않는다(다시 누르면 같은 회차)
    if resp.status is None or resp.status >= 500:
        raise _Keep(f"그룹웨어에 연결하지 못했습니다: {resp.error or resp.status}")
    raise _Keep(err or f"그룹웨어가 거절했습니다(HTTP {resp.status}).")


def _draft_payload(s: Session, c: SyApprDocCfg, doc: SourceDoc, doc_seq: int, user: Principal,
                   appr_round: int) -> tuple[dict, HrEmp, int]:
    """IF-GW-02 요청 본문(7.9절 4번 표). (본문, 기안 사원, 실은 등급)을 돌려준다. 주 세션에 쓰지 않는다."""
    emp = _emp_of(s, user.user_seq)
    if emp is None:
        raise Invalid("사원이 연결되지 않은 사용자는 결재상신할 수 없습니다(기안자 사번이 필요합니다).")
    dept = s.get(DaDept, emp.dept_seq) if emp.dept_seq else None
    body_fn = reg.BODY.get(c.print_service or "")
    if body_fn is None:
        raise Conflict(f"'{c.doc_kind_name}'의 본문 만들기 처리({c.print_service})가 등록되지 않았습니다.")
    if "user" in inspect.signature(body_fn).parameters:  # 본문 처리가 요청한 사람을 받으면 넘긴다(그 사람의 데이터 권한 검사)
        b = body_fn(s, doc_seq, user=user)
    else:
        b = body_fn(s, doc_seq)
    title_vals = {"문서명": c.doc_kind_name, "부서": dept.dept_name if dept else "", "문서번호": doc.doc_no,
                  **b.title_values}
    # 등급·출처는 그룹웨어가 필수로 본다(그룹웨어 04 7.2절). 원천 문서·행에서 값을 얻지 못하면(전표처럼 등급 칸이 없고
    # 프로젝트도 없는 문서) ERP가 기본값 사내·자사를 싣는다(7.9절 4번). 받는 쪽은 받은 등급보다 낮추지 않고 양식 기본 등급과 높은 쪽을 쓴다.
    sec_grade = b.sec_grade if b.sec_grade is not None else DEFAULT_SEC_GRADE
    data_origin = b.data_origin if b.data_origin is not None else DEFAULT_DATA_ORIGIN
    files = []
    for f in attachmod.list_files(b.attach_group_seq, session=s):
        files.append({"file_name": f.file_name, "size": f.file_size, "hash": f.file_hash,
                      "url": f"/if/v1/erp/files/{attachmod.file_key(f.attach_group_seq, f.serl)}"})
    payload = {
        "doc_kind_cd": c.doc_kind_cd, "erp_doc_no": doc.doc_no, "appr_round": appr_round,
        "gw_form_cd": c.gw_form_cd, "doc_kind_name": c.doc_kind_name, "confirm_name": c.confirm_name,
        "drafter_emp_no": emp.emp_no, "draft_dept_cd": dept.dept_cd if dept else None, "erp_user_id": user.user_id,
        "title": reg.format_title(c.title_format or "", title_vals), "amount": b.amount,
        "pjt_no": b.pjt_no or "", "pjt_pm_emp_no": b.pjt_pm_emp_no or "",
        "sec_grade": sec_grade, "data_origin": data_origin,
        "body": {"head": b.head, "spec": b.spec}, "attachments": files,
    }
    return payload, emp, sec_grade


class _Keep(Conflict):
    """링크 정리는 커밋하고 사용자에게는 오류를 보이는 예외. 라우터가 커밋 뒤 409로 바꾼다."""

    keep_changes = True


def _call_draft(payload: dict) -> IfResponse:
    started = clock.now_ms()
    rid = str(uuid.uuid4())
    resp = gw().create_draft(payload, rid)
    # compose_url은 일회용 토큰을 담은 비밀이라 기록에는 해시 앞 12자와 유효 시각만 남긴다(7.9절 5)
    log_body = {"draft_no": (resp.body or {}).get("draft_no") if isinstance(resp.body, dict) else None,
                "compose_url_hash12": sha256_hex((resp.body or {}).get("compose_url", ""))[:12]
                if isinstance(resp.body, dict) else None,
                "expires_at": (resp.body or {}).get("expires_at") if isinstance(resp.body, dict) else None}
    write_if_log(own_session=True, direction=accounts.direction_code("보냄"), if_no="IF-GW-02",
                 peer_system=code("1024", "그룹웨어"),
                 if_key=f"{payload['doc_kind_cd']}|{payload['erp_doc_no']}|{payload['appr_round']}",
                 request_id=resp.request_id, account_id="erp-to-gw", started_at=started, http_status=resp.status,
                 agent_result=result_value("성공" if resp.ok else "실패"),
                 agent_detail=None if resp.ok else failure_note(
                     resp, ((resp.body or {}).get("message") if isinstance(resp.body, dict) else resp.error) or ""),
                 body=json.dumps(log_body, ensure_ascii=False), body_is_summary=True)
    return resp


def _call_status(params: dict) -> IfResponse:
    """IF-GW-05 결재상태 조회와 그 보냄 기록(연동 계약 6절 "기록: 보낸 쪽과 받은 쪽 모두").

    조회라 본문 대신 요약(문서 종류·ERP 문서 번호·회차·조회자)만 남긴다. 응답의 결재선·의견은 남기지 않는다(통제기술 문서의
    의견이 기록으로 새지 않게). 기록은 IF-GW-02와 같이 따로 연 세션에서 커밋한다: 상태 조회는 주 세션에 쓰지 않으므로
    SQLite 파일 DB에서도 잠기지 않는다. 404(그룹웨어에 아직 없음)는 ERP가 받은 이벤트로 그리는 정상 길이지만
    전송 결과로는 `실패`와 그룹웨어 문구를 남긴다(7.9절)."""
    started = clock.now_ms()
    resp = gw().approval_status(params)
    summary = {"doc_kind_cd": params.get("doc_kind_cd"), "erp_doc_no": params.get("erp_doc_no"),
               "appr_round": params.get("appr_round"), "req_emp_no": params.get("req_emp_no")}
    key = f"{params.get('doc_kind_cd')}|{params.get('erp_doc_no')}" + (f"|{params['appr_round']}" if params.get("appr_round") else "")
    write_if_log(own_session=True, direction=accounts.direction_code("보냄"), if_no="IF-GW-05",
                 peer_system=code("1024", "그룹웨어"), if_key=key, request_id=resp.request_id, account_id="erp-to-gw",
                 started_at=started, http_status=resp.status, agent_result=result_value("성공" if resp.ok else "실패"),
                 agent_detail=None if resp.ok else failure_note(
                     resp, ((resp.body or {}).get("message") if isinstance(resp.body, dict) else resp.error) or ""),
                 body=json.dumps(summary, ensure_ascii=False), body_is_summary=True)
    return resp


def _parse_dt(v: Any) -> datetime | None:
    if not v:
        return None
    try:
        d = datetime.fromisoformat(str(v))
    except ValueError:
        return None
    if d.tzinfo is not None:
        from plant_common.clock import KST

        d = d.astimezone(KST).replace(tzinfo=None)
    return d.replace(microsecond=0)


def _dt_text(v: Any) -> Any:
    """결재상태 팝업의 처리일시: 다른 화면과 같은 `YYYY-MM-DD HH:MM:SS`(한국 표준시). 그룹웨어는 ISO(`+09:00`)로 준다.
    읽을 수 없는 값은 그대로 둔다(보이는 것을 숨기지 않는다)."""
    if v is None or v == "":
        return v
    d = v.replace(microsecond=0) if isinstance(v, datetime) and v.tzinfo is None else _parse_dt(v)
    return d.strftime("%Y-%m-%d %H:%M:%S") if d is not None else v


# ---------------------------------------------------------------- 이벤트 수신 IF-GW-03


def _find_link(s: Session, p: dict) -> SyApprLink | None:
    if p.get("appr_doc_id"):
        link = s.scalars(select(SyApprLink).where(SyApprLink.appr_doc_id == p["appr_doc_id"])).first()
        if link:
            return link
    c = s.scalars(select(SyApprDocCfg).where(SyApprDocCfg.doc_kind_cd == p.get("doc_kind_cd"))).first()
    if c is None:
        return None
    return s.scalars(select(SyApprLink).where(SyApprLink.doc_kind_seq == c.doc_kind_seq,
                                              SyApprLink.erp_doc_no == str(p.get("erp_doc_no")),
                                              SyApprLink.appr_round == int(p.get("appr_round") or 0))).first()


# 이벤트 종류별로 받을 수 있는 앞 상태(sy_appr_link.link_status). 같은 순번의 재전송은 이 검사 전에 멱등으로 걸러진다.
# 상신은 따로(작성중이 유효해야 한다). `완료`는 확정 처리를 한 번만 돌리려고 결재중·보류에서만 받는다.
EVENT_FROM: dict[str, tuple[str, ...]] = {
    "보류": ("결재중",),
    "승인": ("결재중", "보류"), "전결": ("결재중", "보류"), "협조": ("결재중", "보류"),
    "반려": ("결재중", "보류"), "회수": ("결재중", "보류"), "완료": ("결재중", "보류"),
}


@if_endpoint("IF-GW-03", "/gw/approval-events", key_of=lambda p: f"{p.get('appr_doc_id')}#{p.get('event_serl')}" if p else None)
def receive_event(req: InboundRequest) -> InboundResult:
    s, p = req.session, req.payload or {}
    link = _find_link(s, p)
    if link is None:
        raise NotFound("결재 연동 건을 찾을 수 없습니다.")
    serl = int(p.get("event_serl") or 0)
    if serl <= (link.last_event_serl or 0):  # 이미 처리한 순번 → 무시(연동 계약 6절 "순서")
        return InboundResult(skipped=1, if_key=link.appr_doc_id, sec_grade=link.sec_grade)
    kind = p.get("event_kind")
    if kind != "상신":  # 상신은 아래에서 작성중 유효 여부를 따로 본다
        allowed = EVENT_FROM.get(kind)
        if allowed is None:
            raise Invalid(f"알 수 없는 이벤트입니다: {kind}")
        if link.link_status not in {_ls(n) for n in allowed}:  # 앞 상태가 어긋나면 반영하지 않는다(확정이 두 번 돌거나 확정된 문서가 풀리는 것을 막는다)
            raise Conflict(f"'{kind}' 이벤트는 연동 건 상태가 '{code_name(link.link_status)}'일 때 받을 수 없습니다"
                           f"(받을 수 있는 상태: {', '.join(allowed)}).", code="state_mismatch")
    c = s.get(SyApprDocCfg, link.doc_kind_seq)
    prog = doc_prog(s, c)
    doc = SourceDoc(s, prog, link.erp_doc_seq)
    warnings: list[str] = []
    if kind == "상신":
        if not _valid_composing(link):
            reason = "만료" if link.link_status in (_ls("작성중"), _ls("만료")) else "다른 회차 결재중"
            raise Conflict(reason)
        other = [x for x in _links(s, c, link.erp_doc_seq) if x.link_seq != link.link_seq
                 and x.link_status in (_ls("결재중"), _ls("보류"))]
        if other:
            raise Conflict("다른 회차 결재중")
        if p.get("drafter_emp_no") and p.get("drafter_emp_no") != link.drafter_emp_no:
            warnings.append(f"기안자가 다릅니다(보냄 {link.drafter_emp_no}, 받음 {p.get('drafter_emp_no')})")
        link.appr_doc_id = p.get("appr_doc_id")
        link.link_status = _ls("결재중")
        link.submitted_at = _parse_dt(p.get("event_at")) or clock.now()
        doc.set(appr_status=_as("결재중"), appr_doc_id=link.appr_doc_id, appr_round=link.appr_round)
        if c.progress_yn and c.progress_name and c.progress_name in reg.PROGRESS:
            reg.PROGRESS[c.progress_name](s, link.erp_doc_seq)
    elif kind == "보류":
        link.link_status = _ls("보류")
        doc.set(appr_status=_as("보류"))
    elif kind in ("승인", "전결", "협조"):
        if link.link_status == _ls("보류"):  # 보류 뒤 다음 승인 이벤트에서 결재중(4.6절)
            link.link_status = _ls("결재중")
            doc.set(appr_status=_as("결재중"))
    elif kind == "반려":
        link.link_status = _ls("반려")
        link.finished_at = _parse_dt(p.get("event_at")) or clock.now()
        doc.set(appr_status=_as("반려"))
    elif kind == "회수":
        link.link_status = _ls("회수")
        doc.set(appr_status=_as("상신전"))
    elif kind == "완료":
        link.appr_doc_no = p.get("appr_doc_no")
        link.final_approver_emp_no = p.get("final_approver_emp_no")
        link.final_actor_emp_no = p.get("final_actor_emp_no") or p.get("actor_emp_no")
        link.finished_at = _parse_dt(p.get("event_at")) or clock.now()
    else:
        raise Invalid(f"알 수 없는 이벤트입니다: {kind}")
    s.add(SyApprLinkEvent(link_seq=link.link_seq, event_serl=serl, event_kind=kind, actor_emp_no=p.get("actor_emp_no"),
                          actor_name=p.get("actor_name"), event_at=_parse_dt(p.get("event_at")),
                          comment=p.get("comment"), comment_withheld=bool(p.get("comment_withheld")),
                          line_no=p.get("line_no"), line_kind=p.get("line_kind"), acting_yn=bool(p.get("acting_yn")),
                          orig_emp_no=p.get("orig_emp_no"), orig_name=p.get("orig_name"), received_at=clock.now()))
    link.last_event_serl = serl
    s.flush()
    if kind == "완료":
        _run_confirm(s, link, c, doc, erp_user=None)
    return InboundResult(processed=1, warnings=warnings, if_key=link.appr_doc_id, sec_grade=link.sec_grade)


def _run_confirm(s: Session, link: SyApprLink, c: SyApprDocCfg, doc: SourceDoc, *, erp_user: str | None) -> bool:
    """확정 처리 실행. 성공·실패와 상관없이 IF-GW-04를 쌓는다. 확정권한 검사는 하지 않는다(4.5절).

    확정자(실제 처리자의 사용자)를 실행 문맥의 사용자로 싣고 돌린다: 확정이 고치는 문서의 `updated_by`와
    데이터 변경 기록의 작업자가 비지 않는다(연동 수신의 문맥은 사용자 없이 `연동:계정`만 있다)."""
    confirmer = _user_by_emp_no(s, link.final_actor_emp_no) or s.get(SyUser, link.drafter_user_seq)
    base = ctxmod.current().actor_label
    with ctxmod.use(user_seq=confirmer.user_seq if confirmer else None,
                    actor_label="결재확정" + (f" ({base})" if base else "")):
        ok = _run_confirm_in(s, link, c, doc, confirmer, erp_user)
        s.flush()  # 문맥 안에서 쓴 값(작성자·변경 기록)을 이 블록 안에서 확정한다
    return ok


def _run_confirm_in(s: Session, link: SyApprLink, c: SyApprDocCfg, doc: SourceDoc, confirmer: SyUser | None,
                    erp_user: str | None) -> bool:
    fn = reg.CONFIRM.get(c.confirm_name or "")
    result: dict = {}
    error = None
    if fn is None:
        error = f"확정 처리 '{c.confirm_name}'이(가) 등록되지 않았습니다."
    else:
        try:
            with s.begin_nested():
                result = fn(s, link.erp_doc_seq, confirmer.user_seq if confirmer else None) or {}
        except AppError as e:
            error = e.message
    if error is not None and fn is not None:
        _run_confirm_failed(s, c, link.erp_doc_seq, error)
    now = clock.now()
    if error is None:
        link.link_status = _ls("결재완료")
        link.confirm_result, link.confirm_error, link.confirmed_at = "성공", None, now
        doc.set(appr_status=_as("결재완료"))
        emp = _emp_of(s, confirmer.user_seq) if confirmer else None
        _reply(s, link, c, "확정성공", erp_status="결재완료", erp_user=erp_user,
               extra={"confirm_name": c.confirm_name, "confirmed_at": now.isoformat(),
                      "confirmer_emp_no": emp.emp_no if emp else link.final_actor_emp_no,
                      "confirmer_name": emp.emp_name if emp else None, "result": result,
                      "slip_no": result.get("slip_no"), "acct_slip_no": result.get("acct_slip_no")})
        return True
    link.link_status = _ls("확정실패")
    link.confirm_result, link.confirm_error = "실패", error[:500]
    _reply(s, link, c, "확정실패", erp_status="결재중", reason=error, erp_user=erp_user)
    return False


def _run_confirm_failed(s: Session, c: SyApprDocCfg, doc_seq: int, error: str) -> None:
    """문서 종류의 "확정 실패 뒤 처리"(`@appr_confirm_failed`)를 부른다. 확정 처리의 savepoint가 되돌려진 뒤라
    여기서 원천 문서에 쓴 실패 사유는 같은 바깥 트랜잭션에 남는다. 이 처리가 `AppError`로 실패하면 그 쓰기만 되돌리고
    확정 실패의 기록(`sy_appr_link`, IF-GW-04)은 그대로 한다."""
    hook = reg.CONFIRM_FAILED.get(c.confirm_name or "")
    if hook is None:
        return
    try:
        with s.begin_nested():
            hook(s, doc_seq, error)
    except AppError:
        pass


def _reply(s: Session, link: SyApprLink, c: SyApprDocCfg, kind: str, *, erp_status: str, reason: str | None = None,
           erp_user: str | None = None, extra: dict | None = None) -> None:
    link.last_reply_serl = (link.last_reply_serl or 0) + 1
    payload = {"appr_doc_id": link.appr_doc_id, "doc_kind_cd": c.doc_kind_cd, "erp_doc_no": link.erp_doc_no,
               "appr_round": link.appr_round, "reply_serl": link.last_reply_serl, "reply_kind": kind,
               "reason": reason, "erp_status": erp_status, "erp_user_name": erp_user, **(extra or {})}
    row = enqueue("IF-GW-04", link.appr_doc_id or f"{c.doc_kind_cd}|{link.erp_doc_no}|{link.appr_round}", payload,
                  src=("sy_appr_link", link.link_seq), sec_grade=link.sec_grade, session=s)
    link.reply_outbox_seq = row.outbox_seq


def reconfirm(link_seq: int, user: Principal, *, session: Session | None = None) -> dict:
    """[확정재실행] (5.61절): 확정실패 건의 확정 처리를 다시 돌리고 회신 순번을 올려 다시 회신한다."""
    s = session or current_session()
    link = s.get(SyApprLink, link_seq)
    if link is None:
        raise NotFound("결재 연동 건이 없습니다.")
    if link.link_status != _ls("확정실패"):
        raise Conflict("확정실패 건만 확정재실행할 수 있습니다.")
    c = s.get(SyApprDocCfg, link.doc_kind_seq)
    doc = SourceDoc(s, doc_prog(s, c), link.erp_doc_seq)
    ok = _run_confirm(s, link, c, doc, erp_user=user.user_name)
    return {"message": "확정했습니다." if ok else f"확정하지 못했습니다: {link.confirm_error}"}


def cancel_confirmed(doc_kind_cd: str, doc_seq: int, user: Principal, reason: str, *, has_next: bool = False,
                     session: Session | None = None) -> None:
    """결재완료 문서의 확정취소(4.6절 끝, 7.9절 확정취소체크레벨). 확정권한(확정취소) 검사는 부른 쪽이 한다."""
    s = session or current_session()
    c = doc_cfg(s, doc_kind_cd)
    level = int(c.cancel_check_level or 0)
    if level == 2:
        raise Conflict("이 문서는 확정취소할 수 없습니다. 차수를 올리거나 반대 문서를 만드십시오.")
    if level == 1 and has_next:
        raise Conflict("다음 단계 문서가 있어 확정취소할 수 없습니다.")
    links = [x for x in _links(s, c, doc_seq) if x.link_status == _ls("결재완료")]
    if not links:
        raise Conflict("결재가 끝난 문서가 아닙니다.")
    link = links[0]
    doc = SourceDoc(s, doc_prog(s, c), doc_seq)
    fn = reg.CANCEL.get(c.confirm_name or "")
    if fn is not None:
        fn(s, doc_seq, user.user_seq)
    now = clock.now()
    link.link_status = _ls("확정취소")
    link.canceled_at, link.canceled_by = now, user.user_seq
    doc.set(appr_status=_as("상신전"))
    log_change(doc.table.name, doc_seq, "확정취소", {"appr_status": ["결재완료", "상신전"], "reason": reason}, session=s)
    _reply(s, link, c, "확정취소", erp_status="상신전", reason=reason, erp_user=user.user_name,
           extra={"canceled_at": now.isoformat(), "canceled_by_name": user.user_name})


def expire_composing(*, session: Session | None = None) -> int:
    """예약 작업 `결재 작성중 만료`(SY.APPR.EXPIRE): 유효 시각이 지난 작성중 건을 만료로 바꾼다."""
    s = session or current_session()
    n = 0
    for link in s.scalars(select(SyApprLink).where(SyApprLink.link_status == _ls("작성중"),
                                                   SyApprLink.compose_expires_at <= clock.now())):
        link.link_status = _ls("만료")
        n += 1
    return n


# ---------------------------------------------------------------- 결재상태 IF-GW-05


def status(doc_kind_cd: str, doc_seq: int, user: Principal, *, appr_round: int | None = None,
           session: Session | None = None) -> dict:
    """결재상태 팝업(5.0절). 그룹웨어 응답이 없으면(실패·404) ERP가 받은 이벤트로 그린다."""
    s = session or current_session()
    c = doc_cfg(s, doc_kind_cd)
    check_access(s, user, c, doc_seq)  # 문서 단위 권한(등록된 종류만). 상태를 읽기 전에 본다
    doc = SourceDoc(s, doc_prog(s, c), doc_seq)
    links = _links(s, c, doc_seq)
    link = next((x for x in links if appr_round is None or x.appr_round == appr_round), None)
    emp = _emp_of(s, user.user_seq)
    params = {"doc_kind_cd": doc_kind_cd, "erp_doc_no": doc.doc_no, "req_emp_no": emp.emp_no if emp else ""}
    if appr_round:
        params["appr_round"] = appr_round
    resp = _call_status(params)
    head = {"doc_type": c.doc_kind_name, "doc_no": doc.doc_no, "round": link.appr_round if link else None,
            "appr_doc_no": (link.appr_doc_no if link and link.appr_doc_no else "미부여"),
            "status": code_name(doc.appr_status) or "상신전"}
    rounds = [x.appr_round for x in links]
    if resp.ok and isinstance(resp.body, dict):
        h = resp.body.get("header") or {}
        head["appr_doc_no"] = h.get("appr_doc_no") or head["appr_doc_no"]
        steps = []
        for ln in resp.body.get("lines") or []:
            # 그룹웨어 04 7.8절의 이름(dept_name, acted_at, acting{emp_no, name})을 읽는다.
            # 예전 이름(dept, handled_at, acting_name)으로 오는 응답도 받는다.
            handler = ln.get("name")
            acting = ln.get("acting")
            acting_name = (acting.get("name") if isinstance(acting, dict) else None) or ln.get("acting_name")
            if acting_name:
                handler = f"{handler} (대결 {acting_name})"
            steps.append({"step": ln.get("step"), "kind": ln.get("kind"), "handler": handler,
                          "dept": ln.get("dept_name") or ln.get("dept"),
                          "status": ln.get("status"), "handled_at": _dt_text(ln.get("acted_at") or ln.get("handled_at")),
                          "comment": ln.get("comment")})
        return {"head": head, "steps": steps, "doc_url": resp.body.get("view_url"), "rounds": rounds, "source": "gw"}
    steps = []
    if link:
        secret = cfg().is_secret(link.sec_grade)  # 대외비 이상 문서의 의견은 ERP가 그릴 때도 가린다
        for ev in s.scalars(select(SyApprLinkEvent).where(SyApprLinkEvent.link_seq == link.link_seq)
                            .order_by(SyApprLinkEvent.event_serl)):
            handler = ev.actor_name or ev.actor_emp_no
            if ev.acting_yn and ev.orig_name:
                handler = f"{ev.orig_name} (대결 {ev.actor_name})"
            steps.append({"step": ev.line_no, "kind": ev.line_kind, "handler": handler, "dept": None,
                          "status": ev.event_kind, "handled_at": _dt_text(ev.event_at),
                          "comment": "의견 비공개" if ev.comment_withheld or (secret and ev.comment) else ev.comment})
    return {"head": head, "steps": steps, "doc_url": None, "rounds": rounds, "source": "erp"}


_ = Forbidden
