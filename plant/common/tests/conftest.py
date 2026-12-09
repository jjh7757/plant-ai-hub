import pytest

from plant_common import codes
from plant_common.integration import client as ifclient
from plant_common.system import configure

from . import toy


@pytest.fixture()
def system():
    cfg = toy.make_system()
    configure(cfg)
    cfg.database.create_all(toy.Base)
    with cfg.database.session() as s:
        toy.seed_codes(s)
    codes.invalidate()
    yield cfg
    ifclient.set_transport(None)
    cfg.database.drop_all(toy.Base)
    cfg.database.dispose()


@pytest.fixture()
def db(system):
    with system.database.session() as s:
        yield s
