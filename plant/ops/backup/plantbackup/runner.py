"""명령이 같이 쓰는 흐름: 엔진 고르기, IF-AI-21 본문 만들기, 보고."""

from __future__ import annotations

from . import anchors as anc
from . import mssql_engine, sqlite_engine
from .config import Config
from .hubclient import SendReport, report
from .store import load_state, save_state
from .util import now, stamp


def engine(cfg: Config):
    if cfg.engine == "mssql":
        return mssql_engine
    if cfg.engine == "sqlite":
        return sqlite_engine
    raise ValueError(f"알 수 없는 엔진: {cfg.engine} (mssql·sqlite)")


def backup_payload(m: dict) -> dict:
    ok = m["result"] == "성공"
    p = {"run_id": m["run_id"], "kind": m["kind"], "target": m["target"], "started_at": m["started_at"],
         "ended_at": m["ended_at"], "result": m["result"], "location": "로컬"}
    if ok:
        p["size_bytes"] = m.get("size_bytes", sum(f["size"] for f in m["files"]))
        p["file_count"] = len(m["files"])
        p["manifest_hash"] = m["manifest_hash"]
        if m["kind"] in ("전체", "차등", "로그"):
            # BACKUP … WITH CHECKSUM이 끝났다(실패면 여기까지 오지 못한다). 복구 시험이 다시 확인한다.
            p["checks"] = {"checksum": "통과" if m.get("encrypted") else "안함", "encrypted": "통과" if m.get("encrypted") else "안함"}
    if m.get("message"):
        p["message"] = m["message"][:1000]
    return p


def restore_payload(r: dict) -> dict:
    p = {"run_id": r["run_id"], "kind": "복구시험", "target": r["target"], "started_at": r["started_at"],
         "ended_at": r["ended_at"], "result": r["result"], "checks": r["checks"], "location": "로컬",
         "message": (r.get("message") or "")[:1000]}
    if r.get("rto_sec") is not None:
        p["rto_sec"] = r["rto_sec"]
    return p


def send(cfg: Config, payload: dict, *, no_report: bool, client=None) -> SendReport:
    return report(cfg, payload, send=not no_report, client=client)


def anchors_run(cfg: Config, *, force_report: bool = False, from_start: bool = False, no_report: bool = False,
                client=None) -> tuple[anc.FetchResult, SendReport | None, dict | None]:
    """IF-AI-23로 새 앵커를 쌓고, 하루 한 번(또는 `force_report`) 목록을 IF-AI-21 `kind=앵커`로 보고한다."""
    t = now()
    res = anc.fetch(cfg, client, from_start=from_start)
    state = load_state(cfg)
    today = t.strftime("%Y-%m-%d")
    lst = anc.report_list(cfg)
    problems = res.problems + res.conflicts + ([res.error] if res.error else [])
    due = force_report or state.get("anchor_reported_on") != today
    if not due or not lst:
        return res, None, None
    payload = {"run_id": f"hub-anchor-{stamp(t)}", "kind": "앵커", "target": "hub", "started_at": t.isoformat(),
               "ended_at": now().isoformat(), "location": "로컬", "file_count": 1}
    if res.problems or res.conflicts:
        # 보관 파일이 바뀌었거나 허브의 앵커가 보관본과 다르다: 목록을 보내지 않는다(허브가 쓰는 사본을 이 목록으로 바꾸지 않게).
        payload.update(result="실패", message=("앵커 어긋남: " + "; ".join(res.problems + res.conflicts))[:1000])
    else:
        payload.update(result="경고" if res.error else "성공", anchors=lst,
                       message=f"앵커 {len(lst)}개 보관(새로 쌓은 것 {res.added})" + (f"; 가져오기 오류 {res.error}" if res.error else ""))
    sr = None if no_report else send(cfg, payload, no_report=False, client=client)
    if sr is not None and not sr.retry_later and not sr.dead and not problems:
        state["anchor_reported_on"] = today
        save_state(cfg, state)
    elif no_report:
        from .store import enqueue_report
        enqueue_report(cfg, payload)
    return res, sr, payload
