"""rtread serve | hash | verify"""
import argparse
import sys

from .config import ConfigError, load
from .integrity import IntegrityError, ModelFile, ModelGuard, sha256_file


def _load(path, **kw):
    try:
        return load(path, **kw)
    except ConfigError as e:
        print(f"설정 오류: {e}", file=sys.stderr)
        raise SystemExit(2) from None


def setup_logging():
    """요청마다 남기는 기록(request_id·해시·상태·시간)이 uvicorn 설정에 묻혀 사라지지 않게 rtread 로거를 따로 연다."""
    import logging
    log = logging.getLogger("rtread")
    if not log.handlers:
        h = logging.StreamHandler()
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        log.addHandler(h)
    log.setLevel(logging.INFO)
    log.propagate = False
    return log


def cmd_serve(args):
    import uvicorn

    from .app import create_app
    cfg = _load(args.config)
    setup_logging()
    try:
        app = create_app(cfg)
    except IntegrityError as e:
        print(f"기동 거부: {e}", file=sys.stderr)
        return 3
    uvicorn.run(app, host=cfg.host, port=cfg.port, log_level="info")
    return 0


def cmd_hash(args):
    """승인 기록에 적을 해시를 낸다."""
    code = 0
    for p in args.files:
        try:
            print(f"{sha256_file(p)}  {p}")
        except OSError:
            print(f"읽을 수 없음: {p}", file=sys.stderr)
            code = 1
    return code


def cmd_verify(args):
    """설정의 승인 해시와 파일을 대조한다(서버를 띄우지 않는다)."""
    cfg = _load(args.config, load_key=False)
    guard = ModelGuard([ModelFile("seg", cfg.seg_file, cfg.seg_sha256), ModelFile("band", cfg.band_file, cfg.band_sha256)])
    try:
        guard.startup()
    except IntegrityError as e:
        print(f"불일치: {e}", file=sys.stderr)
        return 3
    print("모델 파일이 승인 해시와 같습니다.")
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="rtread")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="판독 서버 실행")
    s.add_argument("--config", default="rtread.toml")
    s.set_defaults(fn=cmd_serve)
    h = sub.add_parser("hash", help="파일의 SHA-256 출력")
    h.add_argument("files", nargs="+")
    h.set_defaults(fn=cmd_hash)
    v = sub.add_parser("verify", help="모델 파일을 승인 해시와 대조")
    v.add_argument("--config", default="rtread.toml")
    v.set_defaults(fn=cmd_verify)
    args = ap.parse_args(argv)
    code = args.fn(args)
    raise SystemExit(code)


if __name__ == "__main__":
    main()
