"""허브 에이전트 API 클라이언트(AI 01 3.4절). 토큰은 15분이라 만료 전에 새로 받고, 401이면 한 번 다시 받는다."""

from __future__ import annotations

import time
from typing import Any

import httpx


class HubError(Exception):
    def __init__(self, status: int | None, code: str, message: str, body: dict | None = None):
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code, self.message, self.body = status, code, message, body or {}

    @property
    def fallback(self) -> bool:
        """게이트웨이가 "모델 없이 만들라"고 한 실패(503·429, `fallback: true`)."""
        return bool(self.body.get("fallback"))


class HubClient:
    def __init__(self, base_url: str, agent_cd: str, secret: str, *, transport: httpx.BaseTransport | None = None,
                 timeout: float = 60.0, investigate_timeout: float = 180.0):
        self.base, self.agent_cd, self.secret = base_url.rstrip("/"), agent_cd, secret
        self.investigate_timeout = investigate_timeout  # 단계별 조사의 모델 호출은 오래 걸릴 수 있다
        self._http = httpx.Client(base_url=self.base, transport=transport, timeout=timeout)
        self._tok: str | None = None
        self._tok_until = 0.0

    def close(self) -> None:
        self._http.close()

    def _token(self, force: bool = False) -> str:
        if self._tok and not force and time.monotonic() < self._tok_until:
            return self._tok
        r = self._http.post("/agent/v1/token", json={"agent_cd": self.agent_cd, "secret": self.secret})
        if r.status_code != 200:
            raise self._err(r)
        self._tok = r.json()["access_token"]
        self._tok_until = time.monotonic() + 14 * 60
        return self._tok

    @staticmethod
    def _err(r: httpx.Response) -> HubError:
        try:
            body = r.json()
        except ValueError:
            body = {}
        if not isinstance(body, dict):
            body = {}
        return HubError(r.status_code, str(body.get("code") or "error"), str(body.get("message") or r.text[:200]), body)

    def _post(self, path: str, body: dict, timeout: float | None = None) -> dict:
        extra = {} if timeout is None else {"timeout": timeout}
        for attempt in (0, 1):
            try:
                r = self._http.post(path, json=body, headers={"Authorization": f"Bearer {self._token(force=attempt == 1)}"}, **extra)
            except httpx.HTTPError as e:
                raise HubError(None, "connection_error", f"허브에 연결하지 못했습니다: {type(e).__name__}") from e
            if r.status_code == 401 and attempt == 0:
                continue
            if r.status_code != 200:
                raise self._err(r)
            return r.json()
        raise HubError(401, "unauthenticated", "토큰을 받지 못했습니다.")

    def tool(self, tool_cd: str, args: dict[str, Any], run_id: str, call_id: str | None = None) -> dict:
        """`call_id`는 단계별 조사에서 모델이 고른 조회를 실행할 때 붙인다(허브가 모델이 고른 것과 같은지 확인한다)."""
        body: dict[str, Any] = {"args": args, "run_id": run_id}
        if call_id:
            body["call_id"] = call_id
        return self._post(f"/agent/v1/tools/{tool_cd}", body)

    def converse(self, args: dict[str, Any], run_id: str) -> dict:
        return self._post("/agent/v1/llm/converse", {**args, "run_id": run_id})

    def investigate(self, run_id: str, data_refs: list[str] | None = None, note: str | None = None, timeout: float | None = None) -> dict:
        """단계별 조사의 모델 한 차례(AI 06 4절). `data_refs`와 `note`는 첫 호출에서만 보낸다."""
        body: dict[str, Any] = {"run_id": run_id}
        if data_refs is not None:
            body["data_refs"] = data_refs
        if note is not None:
            body["note"] = note
        return self._post("/agent/v1/llm/investigate", body, timeout=self.investigate_timeout if timeout is None else timeout)

    def investigation(self, run_id: str, sections: list[dict], causes: list[dict], refs: list[str], model_note: str | None) -> dict:
        return self._post("/agent/v1/investigations", {"run_id": run_id, "sections": sections, "causes": causes, "refs": refs,
                                                       "model_note": model_note})
