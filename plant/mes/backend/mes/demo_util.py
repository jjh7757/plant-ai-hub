"""시연 거래 자료 seed(`*_demo.py`)가 함께 쓰는 도우미.

시연 자료는 처리(서비스)를 불러 만든다. 그러려면 (1) 그때의 시각으로 시계를 얼리고, (2) 사번으로 사람을 찾고, (3) 설계서가 정한 번호가
나오도록 채번 순번을 맞추고, (4) ERP가 보낸 것처럼 받는 처리를 부르고, (5) 쌓인 송신 대기 행을 "이미 보낸 것"으로 닫아야 한다.
"""

from __future__ import annotations

import json
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

from sqlalchemy import select

from plant_common import clock
from plant_common.codes import code
from plant_common.context import use


def at(text: str) -> datetime:
    """`"2026-12-16 08:10"` -> datetime. 날짜만 주면 00:00."""
    t = text.strip()
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(t, fmt)
        except ValueError:
            continue
    raise ValueError(text)


def freeze_at(text: str) -> datetime:
    """시계를 그 시각으로 고정한다(이후 `clock.now()`가 이 값). 블록 없이 계속 쓰는 seed용. 끝나면 `unfreeze()`."""
    t = at(text)
    clock.set_frozen(t)
    return t


def unfreeze() -> None:
    clock.set_frozen(None)


@contextmanager
def frozen(text: str):
    with clock.freeze(at(text)):
        yield


# ---------------------------------------------------------------- 사람

def worker(s, emp_no: str):
    from mes.modules.md.models import MdWorker

    return s.scalars(select(MdWorker).where(MdWorker.emp_no == emp_no)).one()


def worker_seq(s, emp_no: str) -> int:
    return worker(s, emp_no).worker_seq


def user_seq(s, emp_no: str) -> int | None:
    from mes.modules.sy.models import SyUser

    return s.scalar(select(SyUser.user_seq).where(SyUser.worker_seq == worker_seq(s, emp_no)))


def principal(s, emp_no: str):
    from plant_common.web.principal import Principal

    from mes.modules.sy.models import SyUser

    w = worker(s, emp_no)
    u = s.scalars(select(SyUser).where(SyUser.worker_seq == w.worker_seq)).one()
    return Principal(user_seq=u.user_seq, user_id=u.user_id, emp_seq=w.worker_seq, emp_no=emp_no)


def term_seq(s, term_no: str) -> int:
    from mes.modules.sy.models import SyPopTerminal

    return s.scalar(select(SyPopTerminal.term_seq).where(SyPopTerminal.term_no == term_no))


def crew_seq(s, crew_cd: str) -> int:
    from mes.modules.md.models import MdCrew

    return s.scalar(select(MdCrew.crew_seq).where(MdCrew.crew_cd == crew_cd))


def wo_seq(s, erp_wo_no: str) -> int:
    from mes.modules.wo.models import WoWorkorder

    return s.scalar(select(WoWorkorder.wo_seq).where(WoWorkorder.erp_wo_no == erp_wo_no))


# ---------------------------------------------------------------- 채번

def set_serial(s, rule_cd: str, base_date: date | None, parent: str | None, next_serial: int, *, force: bool = False) -> None:
    """그 줄기의 다음 번호가 `next_serial`이 되도록 현재값을 `next_serial - 1`로 맞춘다(설계서의 번호에 맞추는 용도).
    이미 그보다 큰 값이면 건드리지 않는다. `force`면 낮추기도 한다(시각 순서가 아닌 파일 순서로 만든 자료의 번호를 맞출 때 — 이미 쓴 번호와
    겹치지 않는 것은 부르는 쪽이 책임진다)."""
    from mes.modules.sy import services as sy
    from mes.modules.sy.models import SyExtKeyRule, SyExtKeySeq

    rule = s.scalars(select(SyExtKeyRule).where(SyExtKeyRule.rule_cd == rule_cd)).one()
    stem, unit_key, _ = sy._render(rule, base_date, parent, None, s)
    row = s.get(SyExtKeySeq, (rule.rule_seq, stem, unit_key))
    if row is None:
        s.add(SyExtKeySeq(rule_seq=rule.rule_seq, stem=stem, unit_key=unit_key, last_serial=next_serial - 1, updated_at=clock.now()))
    elif row.last_serial < next_serial - 1 or force:
        row.last_serial = next_serial - 1
        row.updated_at = clock.now()
    s.flush()


# ---------------------------------------------------------------- 연동

def receive(s, fn, if_no: str, path: str, body, when: str | None = None, *, key: str | None = None, account_id: str = "erp-to-mes"):
    """ERP가 보낸 것처럼 받는 처리 `fn(req)`를 부르고 연동 기록(`if_log`)을 남긴다. 다른 상대(예: 허브 `hubr-to-mes`)가 보낸 것처럼 부르려면 `account_id`를 준다. 결과(`InboundResult`)를 돌려준다.
    HTTP 서명·계정 검사는 건너뛴다(같은 트랜잭션 안에서 부르므로). 거절이면 예외를 그대로 낸다(시연 자료는 거절이 없어야 한다)."""
    from mes.modules.ifm import services as ifs

    if when:
        freeze_at(when)
    rid = str(uuid.uuid4())
    started = clock.now_ms()
    res = ifs.InboundResult(if_key=key)
    req = ifs.InboundRequest(session=s, if_no=if_no, path=path, account_id=account_id, request_id=rid, body=body, if_key=key,
                             result=res)
    with use(user_seq=ifs._system_erp_user(s), actor_kind="if", actor_label=f"연동:{account_id}"):
        out = fn(req)
    if isinstance(out, ifs.InboundResult) and out is not res:
        res = out
    if not res.touched:
        res.processed = 1
    if res.errors:
        raise RuntimeError(f"시연 수신이 거절됐습니다: {if_no} {res.errors}")
    body_text, summarized = ifs.log_body(if_no, key, body, res.sec_grade, session=s)
    ifs.write_if_log(session=s, direction=ifs.dir_cd("받음"), if_no=if_no, if_key=key, request_id=rid, account_id=account_id,
                     started_at=started, http_status=200, agent_result=ifs.result_cd("성공"), agent_detail="서명 확인",
                     mes_result=ifs.result_cd("경고" if res.warnings else "성공"), warn_detail="; ".join(res.warnings) or None,
                     processed_count=res.processed, skipped_count=res.skipped, held_count=res.held, error_count=0,
                     body=body_text, body_is_summary=summarized)
    s.flush()
    return res


def close_outbox(s) -> int:
    """쌓인 송신 대기 행(보냄, 대기·실패)을 "이미 보낸 것"(성공, 보낸 시각 = 쌓은 시각 + 수 초)으로 닫는다. 닫은 행 수."""
    from datetime import timedelta

    from mes.modules.ifm import services as ifs
    from mes.modules.ifm.models import IfOutbox

    n = 0
    send, wait, fail = ifs.dir_cd("보냄"), ifs.state_cd("대기"), ifs.state_cd("실패")
    rows = s.scalars(select(IfOutbox).where(IfOutbox.direction == send, IfOutbox.state.in_([wait, fail]))
                     .order_by(IfOutbox.outbox_seq)).all()
    for r in rows:
        t = (r.next_try_at or r.created_at or clock.now()) + timedelta(seconds=3)
        r.state = ifs.state_cd("성공")
        r.try_count = 1
        r.last_try_at = t
        r.done_at = t
        r.last_error = None
        ifs.write_if_log(session=s, direction=send, if_no=r.if_no, if_key=r.if_key, outbox_seq=r.outbox_seq,
                         started_at=t, ended_at=t, http_status=200, agent_result=ifs.result_cd("성공"),
                         agent_detail="200 ok (시연 자료: 이미 보낸 것)", mes_result=ifs.result_cd("성공"), processed_count=1,
                         body=r.payload, body_is_summary=False)
        n += 1
    s.flush()
    return n


def close_mail(s) -> int:
    """알림의 메일 대기(`nt_item.mail_status`)와 메일 묶음(`nt_mail`)의 대기를 보낸 것(발송)으로 표시한다. 바꾼 행 수."""
    from plant_common.codes import code as _code

    from mes.modules.nt.models import NtItem, NtMail

    wait, sent = _code("1525", "대기", session=s), _code("1525", "발송", session=s)
    n = 0
    for r in s.scalars(select(NtItem).where(NtItem.mail_status == wait)):
        r.mail_status = sent
        n += 1
    for r in s.scalars(select(NtMail).where(NtMail.status == wait)):
        r.status, r.sent_at, r.next_try_at = sent, r.queued_at, None
        n += 1
    s.flush()
    return n


def pdf(note: str = "") -> bytes:
    """내용 없는 최소 PDF(첨부 파일 자리를 채우는 용도). `note`를 주면 파일마다 내용이 달라진다(해시가 다름)."""
    tail = (b"%" + note.encode("utf-8") + b"\n") if note else b""
    return (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
            b"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 200 200]>>endobj\ntrailer<</Root 1 0 R>>\n" + tail + b"%%EOF\n")


# ---------------------------------------------------------------- ERP 파일(성적서) 받기

_ERP_BLOBS: dict[str, bytes] = {}


def register_fixture_files(entries: list[dict]) -> int:
    """ERP가 실제로 보낸 IF-MES-09 본문(견본)의 파일 참조 `rows[].files[]`를 `erp_files()`의 가짜 ERP가 내줄 바이트와 이어 준다. 등록한 파일 수.

    견본에는 참조(이름·크기·해시·조회 주소)만 있고 내용은 없다. ERP 시연 seed가 올린 자재성적서 PDF는 `erp.demo.util.pdf(파일 이름)`이고
    이 파일의 `pdf()`와 바이트가 같다. 그래서 내용을 같은 식으로 다시 만들고 **ERP가 알려 준 크기·해시와 같은지 확인**한다
    (다르면 두 `pdf()`가 어긋난 것이라 시연 자료가 깨진다 — 예외). 파일 이름·크기·해시·주소는 ERP 것 그대로이고 MES가 짓지 않는다."""
    import hashlib

    n = 0
    for e in entries:
        if e.get("if_no") != "IF-MES-09":
            continue
        for row in e["payload"].get("rows") or []:
            for f in row.get("files") or []:
                data = pdf(f["file_name"])
                if len(data) != f["file_size"] or hashlib.sha256(data).hexdigest() != f["file_hash"]:
                    raise RuntimeError(f"ERP 견본의 파일 참조 {f['file_name']}이(가) MES pdf()로 만든 내용과 크기·해시가 다릅니다. "
                                       "ERP 시연 seed의 pdf()와 같은 식인지 확인하십시오.")
                _ERP_BLOBS[f["url"].rsplit("/", 1)[-1]] = data
                n += 1
    return n


def fixture_issue(out_no: str) -> dict:
    """견본(`erp_work`)에서 그 출고번호의 IF-MES-09 한 건: `{seq, if_no, if_key, created_at, payload}`."""
    for e in load_fixture("erp_work"):
        if e["if_no"] == "IF-MES-09" and e["payload"]["out_no"] == out_no:
            return e
    raise KeyError(f"ERP 견본에 IF-MES-09 {out_no}가 없습니다.")


@contextmanager
def erp_files():
    """ERP 파일 조회(`GET /if/v1/erp/files/{키}`)를 `register_fixture_files`로 이은 바이트로 답하게 한다(진짜 `attach_fetch_pending`이 서명 GET을 보낸다).
    seed 연동 계정(`mes-to-erp`)에는 인증키가 없으므로(비밀값은 seed가 만들지 않는다) 이 블록 안에서만 계정을 "쓸 수 있는 것"으로 보고
    서명용 값은 저장하지 않는 자리표시를 쓴다."""
    import httpx
    from sqlalchemy import select as _select

    from plant_common.integration import accounts as ifaccounts
    from plant_common.integration import client as ifclient

    from mes.modules.ifm.models import IfAccount
    from mes.modules.sy import attach_services as att

    def handler(req: httpx.Request) -> httpx.Response:
        data = _ERP_BLOBS.get(req.url.path.rsplit("/", 1)[-1])
        return httpx.Response(200 if data is not None else 404, content=data or b"")

    def send_account(s, peer_name):
        return s.scalars(_select(IfAccount).where(IfAccount.account_id == "mes-to-erp")).one()

    real_send, real_key = ifaccounts.send_account_for, ifaccounts.sign_key_for_send
    ifaccounts.send_account_for = send_account
    ifaccounts.sign_key_for_send = lambda account: bytes(32)
    ifclient.set_transport(httpx.MockTransport(handler))
    try:
        yield
    finally:
        ifclient.set_transport(None)
        ifaccounts.send_account_for, ifaccounts.sign_key_for_send = real_send, real_key


def fetch_erp_files(s, when: str | None = None) -> dict:
    """대기 중인 ERP 파일을 모두 받는다(그 시각으로)."""
    from mes.modules.sy import attach_services as att

    if when:
        freeze_at(when)
    with erp_files():
        out = att.attach_fetch_pending(now=clock.now(), session=s)
    s.flush()
    if out["failed"] or out["retry"] or out["waiting"]:
        raise RuntimeError(f"시연 ERP 파일 받기가 끝나지 않았습니다: {out}")
    return out


# ---------------------------------------------------------------- ERP가 실제로 보낸 본문(견본 파일) 받기

FIXTURE_DIR = Path(__file__).resolve().parent / "demo_fixture"

# 기준정보 묶음을 넣는 순서: 부모가 앞에 온다(보류 없이 한 번에 들어간다)
MASTER_ORDER = ("codes", "biz-units", "depts", "customers", "warehouses", "employees", "items", "processes", "routings",
                "item-routings", "workcenters", "item-proc-wcs", "insp-items", "proc-insp-items", "defect-types", "defect-causes", "boms")


def load_fixture(name: str) -> list[dict]:
    """`demo_fixture/{name}.json`: ERP가 실제로 만든 연동 대기열 본문(`plant/tools/refresh_fixtures.py`가 뽑은 것). 생성 순서대로 `{seq, if_no, if_key, created_at, payload}`."""
    return json.loads((FIXTURE_DIR / f"{name}.json").read_text(encoding="utf-8"))


def receive_master(s, entries: list[dict], when: str | None = None, *, latest_only: bool = False, changed_at: str | None = None):
    """IF-MES-01 견본 본문을 MES 받는 처리(`md_receive`)로 넣는다. 묶음은 `MASTER_ORDER` 순서(같은 묶음은 견본 순서).
    `latest_only`면 같은 묶음·같은 키는 마지막 본문만 쓴다. `changed_at`을 주면 모든 행의 원천 변경시각을 그 값으로 바꿔 넣는다
    (seed용: 원천 변경시각을 아주 이른 고정 시각으로 두어, 이후 ERP의 실제 송신이 "더 옛 것"으로 건너뛰어지지 않게 한다).
    돌려주는 값: 묶음 이름 -> 처리 결과 `InboundResult` 목록."""
    from mes.modules.md.receive import BUNDLES, md_receive

    by: dict[str, list] = {}
    for e in entries:
        p = e["payload"]
        for row in p["rows"]:
            name = p["bundle"]
            key = BUNDLES[name].keyfn(row)
            lst = by.setdefault(name, [])
            if latest_only:
                lst[:] = [x for x in lst if x[0] != key]
            lst.append((key, p, row))
    out: dict[str, list] = {}
    for name in MASTER_ORDER:
        for key, p, row in by.get(name, []):
            row = {**row, "changed_at": changed_at} if changed_at else row
            body = {"bundle": name, "rows": [row], **({"batch_kind": p["batch_kind"]} if "batch_kind" in p else {})}
            res = receive(s, lambda req, name=name: md_receive(name, req), "IF-MES-01", f"/if/v1/mes/master/{name}", body, when, key=key)
            out.setdefault(name, []).append(res)
    return out


def receive_work(s, entries: list[dict], when: str | None = None, *, only_new: bool = False) -> int:
    """IF-MES-02(작업지시)·08(재작업지시)·09(자재출고) 견본 본문을 받는 처리로 넣는다. 견본 순서대로, 각 본문의 `created_at`을 받은 시각으로 쓴다
    (`when`을 주면 모두 그 시각). `only_new`면 MES에 이미 있는 작업지시·출고는 건너뛴다(시작할 때 한 번 본다). 넣은 본문 수."""
    from sqlalchemy import select as _select

    from mes.modules.mt.models import MtIssue
    from mes.modules.mt.receive import PATH as MT_PATH
    from mes.modules.mt.receive import mt_receive_issue
    from mes.modules.wo.models import WoWorkorder
    from mes.modules.wo.receive import wo_receive, wo_receive_rework

    have_wo = set(s.scalars(_select(WoWorkorder.erp_wo_no))) if only_new else set()
    have_out = set(s.scalars(_select(MtIssue.erp_out_no))) if only_new else set()
    fns = {"IF-MES-02": (wo_receive, "/if/v1/mes/work-orders", "wo_no"), "IF-MES-08": (wo_receive_rework, "/if/v1/mes/rework-orders", "wo_no"),
           "IF-MES-09": (mt_receive_issue, MT_PATH, "out_no")}
    n = 0
    for e in entries:
        fn, path, kcol = fns[e["if_no"]]
        key = str(e["payload"][kcol])
        if only_new and key in (have_out if e["if_no"] == "IF-MES-09" else have_wo):
            continue
        at_ = when or e["created_at"][:19]
        receive(s, fn, e["if_no"], path, e["payload"], at_, key=key)
        if e["if_no"] == "IF-MES-09" and any(r.get("files") for r in e["payload"].get("rows") or []):
            register_fixture_files([e])  # ERP가 알려 준 성적서 파일은 받은 1분 뒤 받는다(설계서 시연 3절)
            fetch_erp_files(s, (datetime.fromisoformat(at_) + timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M"))
        n += 1
    return n
