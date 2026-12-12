"""가짜 허브: 에이전트가 보내는 모든 요청(경로·헤더·본문)을 기록한다. 직원 원문이 어디에도 없는지 본다."""

from __future__ import annotations

import json

import httpx

DELEG = "deleg-token-1"


class FakeHub:
    def __init__(self):
        # 시스템별 계정 응답(없으면 사용 상태). 값에 "ERR"를 두면 시스템 응답 없음(items 비어 있음)
        self.accounts: dict[str, dict | str] = {}
        self.converse_resp: tuple[int, dict] | None = None   # None이면 문장틀 이름을 돌려주는 모델
        self.reply_resp: list[tuple[int, dict]] = []         # 앞에서부터 쓰고 없으면 200
        self.log: list[tuple[str, str, dict, bytes]] = []    # (메서드, 경로, 헤더, 본문)

    def calls(self, suffix: str) -> list[dict]:
        return [json.loads(b) for _, p, _, b in self.log if p.endswith(suffix)]

    def everything(self) -> str:
        """에이전트가 허브로 보낸 모든 것(경로·헤더·본문)을 한 글로."""
        return "\n".join(f"{m} {p} {sorted(h.items())} {b.decode('utf-8')}" for m, p, h, b in self.log)

    def __call__(self, req: httpx.Request) -> httpx.Response:
        path, body = req.url.path, req.content
        self.log.append((req.method, path + ("?" + req.url.query.decode() if req.url.query else ""), dict(req.headers), body))
        data = json.loads(body) if body else {}
        if path == "/agent/v1/token":
            return httpx.Response(200, json={"access_token": "tok"})
        assert req.headers["authorization"] == "Bearer tok"
        assert req.headers["x-hub-delegation"] == DELEG  # 대화 에이전트는 모든 호출에 위임 토큰을 싣는다
        if path == "/agent/v1/tools/account.status":
            sys_ = data["args"]["system"]
            acc = self.accounts.get(sys_, {"status": "사용"})
            if acc == "ERR":
                return httpx.Response(200, json={"tool": "account.status", "items": [], "refs": [],
                                                 "counts": {"errors": {sys_: {"code": "connection_error"}}}})
            item = {"system": sys_, "exists": acc.get("status") != "없음", "grade": 2, "origin": 1, "withheld": False,
                    "ref": f"R-{sys_}", "emp_no": "P001", "user_id": "P002", **acc}
            return httpx.Response(200, json={"tool": "account.status", "items": [item], "refs": [item["ref"]], "counts": {}})
        if path == "/agent/v1/tools/ticket.forward":
            return httpx.Response(200, json={"tool": "ticket.forward", "items": [{"ref": "R-TK", "notice_seq": 5}], "refs": ["R-TK"], "counts": {}})
        if path == "/agent/v1/llm/converse":
            if self.converse_resp is not None:
                code, payload = self.converse_resp
                return httpx.Response(code, json=payload)
            return httpx.Response(200, json={"text": f"(모델) {data['template_id']} 안내", "provider": "stub"})
        if path.startswith("/agent/v1/conversations/") and path.endswith("/reply"):
            if self.reply_resp:
                code, payload = self.reply_resp.pop(0)
                return httpx.Response(code, json=payload)
            return httpx.Response(200, json={"turn_id": 9})
        return httpx.Response(404, json={"code": "not_found"})
