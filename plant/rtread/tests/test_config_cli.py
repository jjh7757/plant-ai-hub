import hashlib

import pytest

from rtread import cli
from rtread.config import ConfigError, load


def write_cfg(tmp_path, seg, band, key="k", **over):
    keyf = tmp_path / "k.key"
    keyf.write_text(key, encoding="utf-8")
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    seg_sha = over.get("seg_sha", sha(seg))
    text = f'''[server]
api_key_file = "{keyf.as_posix()}"
device = "cpu"
[model]
model_cd = "m"
seg_file = "{seg.as_posix()}"
seg_sha256 = "{seg_sha}"
band_file = "{band.as_posix()}"
band_sha256 = "{sha(band)}"
[threshold]
threshold_cd = "miss_low"
value = 0.0366
'''
    p = tmp_path / "rtread.toml"
    p.write_text(text, encoding="utf-8")
    return p


def test_설정_읽기(tmp_path, files):
    c = load(write_cfg(tmp_path, *files, key="비밀\n"))
    assert c.port == 8610 and c.api_key == "비밀" and c.threshold == 0.0366 and c.max_body_bytes == 64 * 1024 * 1024


def test_해시_형식이_틀리면_설정_오류(tmp_path, files):
    with pytest.raises(ConfigError):
        load(write_cfg(tmp_path, *files, seg_sha="abc"))


def test_키_파일이_없으면_설정_오류(tmp_path, files):
    p = write_cfg(tmp_path, *files)
    (tmp_path / "k.key").unlink()
    with pytest.raises(ConfigError):
        load(p)


def test_hash_명령(tmp_path, files, capsys):
    assert cli.cmd_hash(type("A", (), {"files": [str(files[0])]})) == 0
    assert hashlib.sha256(b"seg-weights").hexdigest() in capsys.readouterr().out


def test_verify_명령_일치와_불일치(tmp_path, files, capsys):
    p = write_cfg(tmp_path, *files)
    A = type("A", (), {"config": str(p)})
    assert cli.cmd_verify(A) == 0
    files[0].write_bytes(b"tampered")
    assert cli.cmd_verify(A) == 3
    assert "불일치" in capsys.readouterr().err


def test_serve는_해시가_다르면_0이_아닌_코드로_기동을_거부(tmp_path, files, capsys):
    p = write_cfg(tmp_path, *files)
    files[1].write_bytes(b"tampered")
    A = type("A", (), {"config": str(p)})
    assert cli.cmd_serve(A) == 3
    assert "기동 거부" in capsys.readouterr().err


def test_serve용_로그_설정이_요청_기록을_남긴다(capsys):
    # 설계서 50-AI/09 4.2 기록: 요청마다 request_id·해시·상태가 남아야 한다
    import logging
    from rtread.cli import setup_logging
    log = setup_logging()
    assert log.level == logging.INFO and log.handlers
    logging.getLogger("rtread").info("read request_id=t1 sha256=%s status=흔적없음", "0" * 64)
    assert "request_id=t1" in capsys.readouterr().err
