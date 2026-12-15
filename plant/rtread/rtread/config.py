"""설정 파일(rtread.toml) 읽기. 키 값은 파일에서만 읽고 설정·로그에 싣지 않는다."""
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

SHA_RE = re.compile(r"^[0-9a-f]{64}$")


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class Config:
    host: str = "127.0.0.1"
    port: int = 8610
    api_key_file: str = ""
    max_body_mb: int = 64
    max_side_px: int = 30000
    device: str = "xpu"
    reverify_minutes: int = 60
    model_cd: str = ""
    seg_file: str = ""
    seg_sha256: str = ""
    band_file: str = ""
    band_sha256: str = ""
    threshold_cd: str = "miss_low"
    threshold: float = 0.0366
    # 실행 중에 채워지는 값(파일에는 없다): 키는 api_key_file에서 읽어 둔다
    api_key: str = field(default="", repr=False)

    @property
    def max_body_bytes(self):
        return self.max_body_mb * 1024 * 1024


def _need(sec, name, typ):
    if name not in sec:
        raise ConfigError(f"설정에 {name}이(가) 없습니다.")
    v = sec[name]
    if not isinstance(v, typ) or isinstance(v, bool):
        raise ConfigError(f"설정 {name}의 형식이 맞지 않습니다.")
    return v


def read_key(path):
    try:
        key = Path(path).read_text(encoding="utf-8").strip()
    except OSError:
        raise ConfigError("api_key_file을 읽을 수 없습니다.") from None
    if not key:
        raise ConfigError("api_key_file이 비어 있습니다.")
    return key


def parse(data, *, load_key=True):
    s, m, t = data.get("server", {}), data.get("model", {}), data.get("threshold", {})
    cfg = dict(
        host=s.get("host", "127.0.0.1"), port=s.get("port", 8610),
        api_key_file=_need(s, "api_key_file", str),
        max_body_mb=s.get("max_body_mb", 64), max_side_px=s.get("max_side_px", 30000),
        device=s.get("device", "xpu"), reverify_minutes=s.get("reverify_minutes", 60),
        model_cd=_need(m, "model_cd", str),
        seg_file=_need(m, "seg_file", str), seg_sha256=_need(m, "seg_sha256", str).lower(),
        band_file=_need(m, "band_file", str), band_sha256=_need(m, "band_sha256", str).lower(),
        threshold_cd=_need(t, "threshold_cd", str), threshold=_need(t, "value", (int, float)),
    )
    for name in ("port", "max_body_mb", "max_side_px", "reverify_minutes"):
        if not isinstance(cfg[name], int) or isinstance(cfg[name], bool) or cfg[name] < 0:
            raise ConfigError(f"설정 {name}은(는) 0 이상의 정수여야 합니다.")
    if cfg["max_body_mb"] < 1 or cfg["max_side_px"] < 1:
        raise ConfigError("max_body_mb와 max_side_px는 1 이상이어야 합니다.")
    if cfg["device"] not in ("xpu", "cpu"):
        raise ConfigError('device는 "xpu" 또는 "cpu"여야 합니다.')
    for name in ("seg_sha256", "band_sha256"):
        if not SHA_RE.match(cfg[name]):
            raise ConfigError(f"설정 {name}은(는) 소문자 hex 64자여야 합니다.")
    cfg["threshold"] = float(cfg["threshold"])
    cfg["api_key"] = read_key(cfg["api_key_file"]) if load_key else ""
    return Config(**cfg)


def load(path, *, load_key=True):
    try:
        with open(path, "rb") as f:
            data = tomllib.load(f)
    except OSError:
        raise ConfigError("설정 파일을 읽을 수 없습니다.") from None
    except tomllib.TOMLDecodeError as e:
        raise ConfigError(f"설정 파일 형식 오류: {e}") from None
    return parse(data, load_key=load_key)
