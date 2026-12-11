"""DB 두 시점을 기본 키로 맞대어 "뜻이 있는 차이"만 가려내는 도우미(시연 seed 검증용).

`snapshot(connection)`은 모든 표의 행을 `{표: {기본 키: {칸: 값}}}`로 읽고, `meaningful_diff(앞, 뒤)`는 행 추가·삭제와 값이 바뀐 칸을 돌려준다.
- 기록 표(연동 기록·감사·알림·작업 기록·프로젝트 수신 이벤트 등 `LOG_TABLES`의 접두어)는 수신할 때마다 늘어나는 것이 당연하므로 건너뛴다. 프로젝트 히스토리(`pj_history`)는
  "연동" 종류(`2010007`: 생성 반영(덮어씀)·완료 무시(순번) 같은 수신 기록 줄)만 건너뛰고 나머지(프로젝트 정보·팀 구성 변경 등)는 본다.
- 요청 ID·수신 시각 같은 칸(`NOISE_COLS`)의 변화는 뜻이 없다.
"""

from __future__ import annotations

# 받을 때마다 한 줄씩 쌓이는 기록·알림·대기열 표(접두어 비교)
LOG_TABLES = ("pj_erp_event", "if_log", "if_outbox", "if_key_state", "sy_audit", "sy_job_run", "sy_login_log", "sy_access_log", "sy_data_change_log", "sy_session", "nt_", "sy_mail")
# 요청 ID·수신 시각·수정자처럼 같은 본문을 다시 받아도 바뀌는 칸
NOISE_COLS = {"sent_at", "updated_at", "updated_by", "created_at", "created_by", "if_request_id", "recv_at", "received_at", "recv_changed_at", "last_recv_at",
              "last_recv_changed_at", "synced_at", "erp_changed_at", "last_sync_at", "full_seen_at", "sync_seen_at"}


RECEIPT_HISTORY_KIND = "2010007"  # 프로젝트 히스토리의 종류 `연동`: 수신 처리가 남기는 줄


def snapshot(conn) -> dict[str, dict[tuple, dict]]:
    out: dict[str, dict[tuple, dict]] = {}
    tables = [r[0] for r in conn.exec_driver_sql("select name from sqlite_master where type='table' order by 1")]
    for t in tables:
        if any(t.startswith(p) for p in LOG_TABLES):
            continue
        info = conn.exec_driver_sql(f"pragma table_info({t})").fetchall()
        cols = [r[1] for r in info]
        pk = [r[1] for r in sorted(info, key=lambda r: r[5]) if r[5] > 0] or cols[:1]
        rows = {}
        for r in conn.exec_driver_sql(f"select {','.join(cols)} from {t}"):
            d = dict(zip(cols, r))
            if t == "pj_history" and d.get("kind_cd") == RECEIPT_HISTORY_KIND:
                continue
            rows[tuple(d[k] for k in pk)] = d
        out[t] = rows
    return out


def meaningful_diff(before: dict, after: dict) -> list[str]:
    """뜻이 있는 차이를 글로 돌려준다(없으면 빈 목록)."""
    diffs: list[str] = []
    for t, rb in after.items():
        ra = before.get(t, {})
        for k in rb:
            if k not in ra:
                diffs.append(f"{t}: 행 추가 {k} {str({c: v for c, v in rb[k].items() if v is not None})[:300]}")
        for k in ra:
            if k not in rb:
                diffs.append(f"{t}: 행 삭제 {k}")
        for k, row in rb.items():
            if k in ra:
                ch = {c: (ra[k][c], v) for c, v in row.items() if c not in NOISE_COLS and ra[k][c] != v}
                if ch:
                    diffs.append(f"{t}: 값 변경 {k} {str(ch)[:300]}")
    return diffs
