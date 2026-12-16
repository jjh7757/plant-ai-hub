"""조치 서버의 받는 주소 둘(AI 02 9.8절, 연동 서명 v2).

| 번호 | 주소 | 계정 |
|---|---|---|
| IF-AI-31 지금 상태 | `GET /if/v1/ops/state` | `hub-to-ops`(허브 서버) |
| IF-AI-32 조치 | `POST /if/v1/ops/act` | `hubx-to-ops`(허브의 실행기만) |

조치는 일곱이다. `주소차단`·`서버분리`·`계정잠금`은 되돌리는 `해제`가 있고, `서비스재시작`·`설정복구`·`로그백업`·`파일정리`는 설정에 적은 대상만 되며 `해제`가 없다(`파일정리`는 되돌릴 수 없다). 막는 시간은 하루를 넘지 못한다.
허브가 무엇을 시키든 보호 주소(`PLANTRESPOND_PROTECT`)와 막을 수 없는 주소는 여기서 한 번 더 거절한다.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from ipaddress import AddressValueError, IPv4Address
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from plant_common.integration.signing import H_ACCOUNT, H_REQUEST_ID, SignatureError, verify_request

from .config import Config
from .devices import ACCOUNT, DeviceError, Firewall, Folders, LogBackup, RemoteAccounts, Services, sql_reader
from .keys import EXEC, READ, sign_key

log = logging.getLogger("plantrespond")

SETS = {"주소차단": "blocked", "서버분리": "isolated"}
LOCK, RESTART, REVERT = "계정잠금", "서비스재시작", "설정복구"
BACKUP, CLEAN = "로그백업", "파일정리"
MAX_MINUTES = 24 * 60
MAX_BODY = 16 * 1024
KEEP_ID_SEC = 900  # 서명의 시각 허용 폭(앞뒤 300초)보다 길게


class Refused(Exception):
    def __init__(self, status: int, code: str, message: str):
        super().__init__(message)
        self.status, self.code, self.message = status, code, message


class Responder:
    def __init__(self, cfg: Config, fw: Firewall | None = None, remote: RemoteAccounts | None = None, services: Services | None = None,
                 backup: LogBackup | None = None, folders: Folders | None = None):
        self.cfg = cfg
        self.fw = fw or (Firewall(cfg.fw) if cfg.fw else None)
        self.remote = remote or (RemoteAccounts(cfg.remote_db) if cfg.remote_db else None)
        self.services = services or Services(cfg.services, cmd=cfg.restart_cmd, configs=cfg.configs)
        self.backup = backup or (LogBackup(cfg.log_backup_cmd, cfg.log_backup_dbs, sql_reader(cfg.mssql_host, cfg.mssql_port, cfg.mssql_user, cfg.mssql_password))
                                 if cfg.log_backup_cmd and cfg.log_backup_dbs and cfg.mssql_host else None)
        self.folders = folders or (Folders(cfg.clean) if cfg.clean else None)
        self._seen: dict[str, float] = {}
        self._lock = threading.Lock()

    def state(self) -> dict:
        """장비마다 따로 읽는다. 하나가 죽어도 나머지는 보인다."""
        out: dict[str, Any] = {"label": self.cfg.label, "can": [], "active": [], "sessions": [], "services": self.services.state(), "configs": [], "db_logs": [], "folders": [], "errors": []}
        if out["services"]:
            out["can"].append(RESTART)
        if self.services.configs:
            out["configs"], errs = self.services.config_state()
            out["errors"] += errs
            if out["configs"]:
                out["can"].append(REVERT)
        if self.fw:
            try:
                self.fw.ensure()
                for kind, name in SETS.items():
                    out["active"] += [{"kind": kind, "target": ip, "left_sec": left, "hits": hits} for ip, (left, hits) in sorted(self.fw.members(name).items())]
                out["can"] += list(SETS)
            except DeviceError as e:
                out["errors"].append(str(e))
        if self.remote:
            try:
                out["active"] += [{"kind": LOCK, "target": a, "left_sec": None, "hits": 0} for a in self.remote.locked()]
                out["sessions"] = self.remote.sessions()
                out["can"].append(LOCK)
            except DeviceError as e:
                out["errors"].append(str(e))
        if self.backup:
            try:
                out["db_logs"] = self.backup.state()
                out["can"].append(BACKUP)
            except DeviceError as e:
                out["errors"].append(str(e))
        if self.folders:
            out["folders"], errs = self.folders.state()
            out["errors"] += errs
            if out["folders"]:
                out["can"].append(CLEAN)
        return out

    def _address(self, target: str) -> IPv4Address:
        try:
            ip = IPv4Address(target)
        except AddressValueError:
            raise Refused(422, "invalid_target", "IPv4 주소가 아닙니다.") from None
        if ip.is_loopback or ip.is_multicast or ip.is_unspecified or ip.is_link_local or ip == IPv4Address("255.255.255.255"):
            raise Refused(422, "invalid_target", "막을 수 있는 주소가 아닙니다.")
        if any(ip in net for net in self.cfg.protect):
            raise Refused(409, "protected", "막으면 복구할 길까지 끊기는 주소라 조치 서버가 거절했습니다.")
        return ip

    def act(self, body: Any) -> dict:
        if not isinstance(body, dict):
            raise Refused(422, "invalid", "본문은 JSON 객체입니다.")
        kind, op, target, minutes = body.get("kind"), body.get("op"), body.get("target"), body.get("minutes")
        if kind not in (*SETS, LOCK, RESTART, REVERT, BACKUP, CLEAN) or op not in ("적용", "해제") or not isinstance(target, str):
            raise Refused(422, "invalid", "kind·op·target을 확인하십시오.")
        if kind in (BACKUP, CLEAN):
            if op != "적용":
                raise Refused(422, "invalid", "로그 백업과 파일 정리는 해제가 없습니다.")
            if kind == BACKUP:
                if not self.backup or target not in self.backup.dbs:
                    raise Refused(409, "no_device", "로그 백업을 할 수 있는 DB로 정해 두지 않았습니다.")
                ok, message = self.backup.backup(target)
            else:
                if not self.folders or target not in self.folders.rules:
                    raise Refused(409, "no_device", "정리할 수 있는 폴더로 정해 두지 않았습니다.")
                ok, message = self.folders.clean(target)
            if not ok:
                raise Refused(502, "not_verified", message)
            return {"result": "ok", "verified": True, "message": message}
        if kind == RESTART:
            if target not in self.services.rows:
                raise Refused(409, "no_device", "다시 시작할 수 있는 서비스로 정해 두지 않았습니다.")
            if op != "적용":
                raise Refused(422, "invalid", "다시 시작은 되돌릴 수 없습니다.")
            if not self.services.restart(target):
                odd = target in self.services.configs and self.services.changed(target)
                raise Refused(502, "not_verified", "다시 시작했지만 서비스가 아직 답하지 않습니다." + (" 설정 파일이 바뀌어 있습니다." if odd else ""))
            return {"result": "ok", "verified": True}
        if kind == REVERT:
            if target not in self.services.configs:
                raise Refused(409, "no_device", "설정을 되돌릴 수 있는 서비스로 정해 두지 않았습니다.")
            if op != "적용":
                raise Refused(422, "invalid", "설정 되돌리기는 해제가 없습니다.")
            ok, message = self.services.revert(target)
            if not ok:
                raise Refused(502, "not_verified", message)
            return {"result": "ok", "verified": True, "message": message}
        if kind == LOCK:
            if not ACCOUNT.match(target):
                raise Refused(422, "invalid_target", "계정 이름이 아닙니다.")
            if not self.remote:
                raise Refused(409, "no_device", "원격 접속 서버가 연결되어 있지 않습니다.")
            ok = self.remote.set_locked(target, op == "적용")
        else:
            if not self.fw:
                raise Refused(409, "no_device", "방화벽이 연결되어 있지 않습니다.")
            if op == "해제":
                ok = self.fw.drop(SETS[kind], self._address(target))
            else:
                ip = self._address(target)
                if isinstance(minutes, bool) or not isinstance(minutes, int) or not 1 <= minutes <= MAX_MINUTES:
                    raise Refused(422, "invalid", f"minutes는 1~{MAX_MINUTES}입니다.")
                ok = self.fw.put(SETS[kind], ip, minutes)
        if not ok:
            raise Refused(502, "not_verified", "명령은 보냈지만 장비에서 다시 읽어 보니 바뀌지 않았습니다.")
        return {"result": "ok", "verified": True}

    def check(self, request: Request, raw: bytes, account: str) -> None:
        """서명이 맞는 정해진 계정인가. 실패 까닭은 밖에 알리지 않는다."""
        got = request.headers.get(H_ACCOUNT, "")
        key = sign_key(self.cfg, got) if got in (READ, EXEC) else None
        try:
            if key is None:
                raise SignatureError("모르는 계정이거나 키가 없습니다.")
            verify_request(request, raw, [key])
        except SignatureError as e:
            log.warning("인증 실패: %s", e.reason)
            raise Refused(401, "unauthenticated", "인증에 실패했습니다.") from None
        if got != account:
            raise Refused(403, "forbidden", "이 계정은 부를 수 없습니다.")
        now, rid = time.monotonic(), request.headers.get(H_REQUEST_ID, "").lower()
        with self._lock:
            self._seen = {k: t for k, t in self._seen.items() if now - t < KEEP_ID_SEC}
            if rid in self._seen:
                raise Refused(409, "duplicate_request", "같은 요청 ID를 이미 받았습니다.")
            self._seen[rid] = now


def build_app(r: Responder) -> FastAPI:
    app = FastAPI(title="조치 서버", docs_url=None, redoc_url=None, openapi_url=None)

    def answer(fn) -> JSONResponse:
        try:
            return JSONResponse(fn())
        except Refused as e:
            return JSONResponse({"result": "error", "code": e.code, "message": e.message}, e.status)
        except DeviceError as e:
            return JSONResponse({"result": "error", "code": "device_error", "message": str(e)}, 502)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/if/v1/ops/state")
    def state(request: Request):
        def go():
            r.check(request, b"", READ)
            return r.state()
        return answer(go)

    @app.post("/if/v1/ops/act")
    async def act(request: Request):
        raw = b""
        async for chunk in request.stream():
            raw += chunk
            if len(raw) > MAX_BODY:
                return JSONResponse({"result": "error", "code": "payload_too_large", "message": "본문이 너무 큽니다."}, 413)

        def go():
            r.check(request, raw, EXEC)
            try:
                body = json.loads(raw)
            except ValueError:
                raise Refused(400, "invalid", "본문이 JSON이 아닙니다.") from None
            out: dict | None = None
            try:
                out = r.act(body)
                return out
            finally:  # 무엇을 누구의 요청으로 했는지 이 서버에도 남긴다
                b = body if isinstance(body, dict) else {}
                log.info("조치 %s: %s", "성공" if out else "실패",
                         json.dumps({k: b.get(k) for k in ("action_no", "kind", "op", "target", "minutes", "requested_by")}, ensure_ascii=False))
        return await run_in_threadpool(answer, go)

    return app
