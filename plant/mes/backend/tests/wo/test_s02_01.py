"""02-01 작업지시접수 화면(02 5.1절)."""

from __future__ import annotations

P = "/api/v1/mes/wo/02-01"


def test_def(admin):
    r = admin.get(f"{P}/def")
    assert r.status_code == 200, r.text
