from datetime import datetime, timedelta

import pytest

from plantcollect.config import Config
from plantcollect.model import KST
from plantcollect.state import State

T0 = datetime(2027, 1, 18, 6, 0, tzinfo=KST)


@pytest.fixture
def cfg(tmp_path):
    return Config(data_dir=tmp_path / "data", enc_key="테스트-암호화-키", mssql_host="", mail_container="",
                  services=[("erp", "http://erp.test/health")], mail_smtp="", disks=[("작업볼륨", ".")])


@pytest.fixture
def state(cfg):
    return State(cfg.state_path)


def at(minutes: int = 0):
    return T0 + timedelta(minutes=minutes)
