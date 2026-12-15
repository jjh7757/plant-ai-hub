"""FastAPI 앱(설계서 50-AI/09 4절). 영상은 디스크에 쓰지 않고 로그에도 남기지 않는다."""
import hmac
import logging
import re
import threading
import time
from contextlib import asynccontextmanager
from io import BytesIO

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from .config import SHA_RE, Config
from .integrity import IntegrityError, ModelFile, ModelGuard, sha256_bytes
from .windows import BadImage, decode

log = logging.getLogger("rtread")

REQ_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,40}$")
TYPES = ("image/jpeg", "image/png", "image/tiff")


def _err(code, message, status):
    return JSONResponse({"error": code, "message": message}, status_code=status)


def default_reader_factory(cfg, blobs):
    """torch는 여기서 처음 불러온다. 검사를 통과한 바이트로 모델을 만든다."""
    from .reader import Reader
    return Reader(BytesIO(blobs["band"]), BytesIO(blobs["seg"]), cfg.threshold, cfg.device)


def create_app(cfg: Config, reader_factory=None):
    """기동 때 모델 해시를 대조한다. 다르면 IntegrityError(앱을 만들지 않는다).

    reader_factory(cfg, blobs) → read(gray) 를 가진 객체. blobs = {"seg": 바이트, "band": 바이트}
    """
    guard = ModelGuard([ModelFile("seg", cfg.seg_file, cfg.seg_sha256), ModelFile("band", cfg.band_file, cfg.band_sha256)])
    blobs = guard.startup()
    reader = (reader_factory or default_reader_factory)(cfg, blobs)
    del blobs
    infer_lock = threading.Lock()  # GPU가 하나라 추론은 한 번에 하나
    stop_evt = threading.Event()

    def watcher():
        while not stop_evt.wait(cfg.reverify_minutes * 60):
            if not guard.recheck():
                log.error("모델 파일 재검사 실패: 서비스를 중지합니다")

    @asynccontextmanager
    async def lifespan(app):
        t = None
        if cfg.reverify_minutes > 0:
            t = threading.Thread(target=watcher, name="rtread-reverify", daemon=True)
            t.start()
        yield
        stop_evt.set()

    app = FastAPI(title="rtread", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.guard = guard
    app.state.config = cfg

    def authed(request):
        h = request.headers.get("authorization", "")
        scheme, _, token = h.partition(" ")
        if scheme.lower() != "bearer" or not token:
            return False
        return hmac.compare_digest(token.strip().encode(), cfg.api_key.encode())

    def unauthorized():
        return _err("unauthorized", "인증에 실패했습니다.", 401)

    def unverified():
        return _err("model_unverified", "모델 파일 검증에 실패해 서비스를 중지했습니다.", 503)

    @app.get("/health")
    def health():
        return {"ok": guard.ok}

    @app.get("/v1/rt/model")
    def model(request: Request):
        if not authed(request):
            return unauthorized()
        if not guard.ok:
            return unverified()
        return {"model_cd": cfg.model_cd, "threshold_cd": cfg.threshold_cd, "threshold": cfg.threshold,
                "files": guard.describe(), "verified_at": guard.verified_at, "ok": guard.ok}

    def infer(data, request_id, sha, t0):
        try:
            gray = decode(data, cfg.max_side_px)
        except BadImage as e:
            log.info("read request_id=%s sha256=%s status=bad_image", request_id, sha)
            return _err("bad_image", str(e), 422)
        h, w = gray.shape
        try:
            with infer_lock:
                r = reader.read(gray)
        except Exception:
            log.exception("read request_id=%s sha256=%s status=server_error size=%dx%d", request_id, sha, w, h)
            return _err("server_error", "판독 중 오류가 발생했습니다.", 500)
        ms = int((time.perf_counter() - t0) * 1000)
        log.info("read request_id=%s sha256=%s status=%s ms=%d size=%dx%d", request_id, sha, r["status"], ms, w, h)
        return {"request_id": request_id, "sha256": sha, "status": r["status"], "reason": r.get("reason"),
                "film_score": r.get("film_score"), "marks": r.get("marks", []), "windows": r.get("windows", 0),
                "image": {"w": w, "h": h}, "model_cd": cfg.model_cd, "threshold_cd": cfg.threshold_cd, "elapsed_ms": ms}

    # 본문은 청크로 받으며 한도를 넘으면 그 자리에서 끊어야 해서 async로 받고, 추론은 스레드풀에서 돌린다.
    @app.post("/v1/rt/read")
    async def read(request: Request):
        t0 = time.perf_counter()
        if not authed(request):
            return unauthorized()
        if not guard.ok:
            return unverified()
        request_id = request.headers.get("x-request-id", "")
        sha = request.headers.get("x-image-sha256", "")
        if not REQ_ID_RE.match(request_id):
            return _err("bad_request", "X-Request-Id가 없거나 형식이 맞지 않습니다(40자 이하, 영문·숫자·._-).", 400)
        if not SHA_RE.match(sha):
            return _err("bad_request", "X-Image-Sha256이 없거나 형식이 맞지 않습니다(소문자 hex 64자).", 400)
        too_large = _err("too_large", f"본문이 {cfg.max_body_mb}MB를 넘습니다.", 413)
        cl = request.headers.get("content-length")
        if cl is not None:
            if not cl.isdigit():
                return _err("bad_request", "Content-Length 형식이 맞지 않습니다.", 400)
            if int(cl) > cfg.max_body_bytes:
                return too_large
        ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
        if ctype not in TYPES:
            return _err("unsupported_type", "image/jpeg, image/png, image/tiff만 받습니다.", 415)
        buf = bytearray()
        async for chunk in request.stream():
            buf += chunk
            if len(buf) > cfg.max_body_bytes:
                return too_large
        data = bytes(buf)
        if sha256_bytes(data) != sha:
            return _err("hash_mismatch", "받은 영상의 SHA-256이 X-Image-Sha256과 다릅니다.", 409)
        return await run_in_threadpool(infer, data, request_id, sha, t0)

    return app
