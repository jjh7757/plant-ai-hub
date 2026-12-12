"""허브 에이전트 API 클라이언트(AI 01 3.4절). 대화 에이전트라 도구·답 올리기에 위임 토큰(`X-Hub-Delegation`)을 싣는다.

**이 클라이언트에는 직원 원문을 받는 자리가 없다.** 모델 호출은 `(문장틀, 자료 참조)`만, 도구는 시스템·증상 분류 같은 정해진 값만 받는다.
`reply`의 `text`만 글인데, 그것은 모델이 만든 문장이나 규칙 파일의 고정 문구다.
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from .config import PURPOSE


class HubError(Exception):
    def __init__(self, status: int | None, code: str, message: str, body: dict | None = None):
        super().__init__(f"{status} {code}: {message}")
        self.status, self.code, self.message, self.body = status, code, message, body or {}


class HubClient:
    def __init__(self, base_url: str, agent_cd: str, secret: str, delegation: str, *,
                 transport: httpx.BaseTransport | None = None, timeout: float = 60.0):
        self.base, self.agent_cd, self.secret, self.delegation = base_url.rstrip("/"), agent_cd, secret, delegation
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

    def _post(self, path: str, body: dict) -> dict:
        for attempt in (0, 1):
            try:
                r = self._http.post(path, json=body, headers={"Authorization": f"Bearer {self._token(force=attempt == 1)}",
                                                              "X-Hub-Delegation": self.delegation})
            except httpx.HTTPError as e:
                raise HubError(None, "connection_error", f"허브에 연결하지 못했습니다: {type(e).__name__}") from e
            if r.status_code == 401 and attempt == 0:
                continue
            if r.status_code != 200:
                raise self._err(r)
            return r.json()
        raise HubError(401, "unauthenticated", "토큰을 받지 못했습니다.")

    # ---- 도구: 정해진 값만 받는다(대상 사번은 허브가 위임 토큰으로 채운다)

    def account_status(self, system: str) -> dict:
        return self._post("/agent/v1/tools/account.status", {"args": {"system": system}})

    def ticket_forward(self, system: str, symptom_kind: str, occurred_at: str | None = None) -> dict:
        args: dict[str, Any] = {"system": system, "symptom_kind": symptom_kind}
        if occurred_at:
            args["occurred_at"] = occurred_at
        return self._post("/agent/v1/tools/ticket.forward", {"args": args})

    # ---- 모델: 문장틀과 자료 참조뿐. messages는 없다(허브도 받지 않는다)

    def converse(self, template_id: str, data_refs: list[str]) -> dict:
        return self._post("/agent/v1/llm/converse", {"purpose": PURPOSE, "template_id": template_id, "data_refs": list(data_refs)})

    # ---- 답 올리기

    def reply(self, conversation_id: int, text: str, template_id: str | None = None, proposal: dict | None = None) -> dict:
        body: dict[str, Any] = {"text": text}
        if template_id:
            body["template_id"] = template_id
        if proposal:
            body["proposal"] = proposal
        return self._post(f"/agent/v1/conversations/{conversation_id}/reply", body)
