"""`gw.core`의 코드·채번·설정 처리 (01 7.9·7.10절, 3.3·3.4절, 7.16절의 secret 환경설정)."""

from __future__ import annotations

import json
import threading
from datetime import date, datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from plant_common.db import Database
from plant_common.errors import Conflict, Invalid

from gw import core
from gw.config import Settings
from gw.db import Base
from gw.main import create_app
from gw.modules.sy.models import SyDataChangeLog, SyEnv, SyExtKeyRule, SyExtKeySeq
from gw.modules.sy.seed.s130_numbering import add_rule


# ---------------------------------------------------------------- 7.9 코드


def test_code_and_name(db):  # 01 7.9: 코드는 이름으로 찾는다
    with db() as s:
        assert core.code("1501", "영구사용") == "1501001"
        assert core.code_name("1501003") == "잠김"
        with pytest.raises(LookupError):
            core.code("1501", "없는상태")
        assert core.code_name(None) is None


def test_code_list_with_extra_columns(db):  # 01 7.9 code_list: 사용 중인 소분류를 순서대로 + 추가 열
    with db() as s:
        rows = core.code_list("1508")
        assert [(r["code"], r["name"], r["attr1"]) for r in rows] == [
            ("1508001", "공개", "1"), ("1508002", "사내", "2"), ("1508003", "대외비", "3"), ("1508004", "통제기술", "4")]
        from gw.modules.sy.models import SyCode

        s.get(SyCode, "1508002").use_yn = False
        s.flush()
        assert [r["name"] for r in core.code_list("1508")] == ["공개", "대외비", "통제기술"]  # 사용 안 함은 뺀다


def test_grade_level_and_max(db):  # 01 7.9: 등급 비교는 `수준` 추가 열로
    with db():
        assert [core.grade_level(n) for n in ("공개", "사내", "대외비", "통제기술")] == [1, 2, 3, 4]
        assert core.grade_level("1508003") == 3 and core.grade_level(None) == 0 and core.grade_level(2) == 2
        assert core.grade_max("1508002", "1508004") == "1508004"
        assert core.grade_max("대외비", "사내") == "1508003"
        assert core.grade_max(None, "1508002") == "1508002" and core.grade_max("1508001", None) == "1508001"
        with pytest.raises(Invalid):
            core.grade_level("1501001")  # 등급 코드가 아니다


# ---------------------------------------------------------------- 3.4 설정


def test_env_helpers(db):  # 01 3.4: 환경설정 읽기
    with db():
        assert core.env("sy.base_url") == "https://gw.example.local"
        assert core.env("없는.키") is None and core.env("없는.키", "x") == "x"
        assert core.env_int("acct.setup_link_valid_min", 1) == 30 and core.env_int("없는.키", 7) == 7
        assert core.env_bool("acct.auto_create") is True and core.env_bool("nt.smtp_enabled", True) is False
        assert core.env_code("att.block_download_grade") == "1508003"
        core.env_set("og.page_size", "20")
        assert core.env_int("og.page_size", 50) == 20
        with pytest.raises(Invalid):
            core.env_set("og.page_size", "많이")  # 숫자 형식
        with pytest.raises(LookupError):
            core.env_set("없는.키", "1")


def test_secret_env_is_encrypted_and_not_in_change_log(db):  # 01 6.5·7.16: secret은 암호화해 두고, 변경 기록에는 "변경됨"만
    with db() as s:
        core.env_set("nt.smtp_password", "S3cret!pw-value")
        row = s.scalars(select(SyEnv).where(SyEnv.env_key == "nt.smtp_password")).one()
        assert "S3cret" not in row.env_value and row.env_value.startswith("enc:")
        assert core.env("nt.smtp_password") == "S3cret!pw-value"  # 읽을 때 푼다
        core.env_set("nt.smtp_password", "Other!pw-value-2")
        s.flush()
        logs = s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_env",
                                                       SyDataChangeLog.row_key == str(row.env_seq))).all()
        assert logs
        text = " ".join(lg.changes for lg in logs)
        assert "S3cret" not in text and "Other!pw" not in text and "enc:" not in text
        assert json.loads(logs[-1].changes)["env_value"] == ["(비밀)", "변경됨"]
        # 글 형식은 값이 그대로 남는다(비밀이 아니다)
        core.env_set("sy.base_url", "https://gw2.example.local")
        s.flush()
        lg = s.scalars(select(SyDataChangeLog).where(SyDataChangeLog.table_name == "sy_env").order_by(
            SyDataChangeLog.log_seq.desc())).first()
        assert json.loads(lg.changes)["env_value"] == ["https://gw.example.local", "https://gw2.example.local"]


# ---------------------------------------------------------------- 7.10 채번


def test_next_no_ap_doc_id_and_day_rollover(db):  # 01 3.3·7.10 예: GW(A)-(B), (A) 상신일 → GW20261118-000007, 날이 바뀌면 1부터
    with db():
        nums = [core.next_no("AP_DOC_ID", date(2026, 11, 18)) for _ in range(7)]
        assert nums[0] == "GW20261118-000001" and nums[-1] == "GW20261118-000007"
        assert core.next_no("AP_DOC_ID", date(2026, 11, 19)) == "GW20261119-000001"
        assert core.next_no("AP_DOC_ID", datetime(2026, 11, 18, 23, 59)) == "GW20261118-000008"  # 날짜가 같은 줄기


def test_next_no_doc_no_with_parent_and_year(db):  # 01 3.3·7.10 예: (P)-(A)-(B), 줄기 PPR-2026-마다 따로, 해가 바뀌면 1부터
    with db() as s:
        for _ in range(30):
            core.next_no("AP_DOC_NO", date(2026, 11, 19), parent="PPR")
        assert core.next_no("AP_DOC_NO", date(2026, 11, 19), parent="PPR") == "PPR-2026-0031"
        assert core.next_no("AP_DOC_NO", date(2026, 11, 20), parent="EXP") == "EXP-2026-0001"  # 부모마다 따로
        assert core.next_no("AP_DOC_NO", date(2027, 1, 4), parent="PPR") == "PPR-2027-0001"  # 해가 바뀌면 줄기가 바뀐다
        stems = {r.stem: r.last_serial for r in s.scalars(select(SyExtKeySeq))}
        assert stems["PPR-2026-"] == 31 and stems["EXP-2026-"] == 1 and stems["PPR-2027-"] == 1


def test_next_no_other_rules(db):  # 01 3.3: 연동작성건번호·직인사용번호 형식
    with db():
        assert core.next_no("EX_DRAFT_NO", date(2026, 11, 18)) == "EX20261118-0001"
        assert core.next_no("EX_DRAFT_NO", date(2026, 11, 18)) == "EX20261118-0002"
        assert core.next_no("FM_SEAL_USE", date(2027, 3, 2)) == "SEAL-2027-0001"
        assert core.next_no("FM_SEAL_USE", date(2027, 12, 31)) == "SEAL-2027-0002"  # 연도 줄기
        assert core.next_no("FM_SEAL_USE", date(2028, 1, 1)) == "SEAL-2028-0001"


def test_next_no_parent_rules(db):  # 01 7.10 3단계: (P)는 영문 대문자·숫자·- 10자 이내, 없으면 오류
    with db():
        with pytest.raises(Invalid):
            core.next_no("AP_DOC_NO", date(2026, 1, 1))  # 부모 없음
        for bad in ("ppr", "PPR_1", "P P", "ABCDEFGHIJK", "한글"):
            with pytest.raises(Invalid):
                core.next_no("AP_DOC_NO", date(2026, 1, 1), parent=bad)
        assert core.next_no("AP_DOC_NO", date(2026, 1, 1), parent="A-1234567X") == "A-1234567X-2026-0001"  # 10자


def test_next_no_default_base_date_is_today(db):  # 기준일을 안 주면 오늘(`plant_common.clock`)
    from plant_common import clock

    with db():
        n = core.next_no("AP_DOC_ID")
        assert n == f"GW{clock.today():%Y%m%d}-000001"


def test_next_no_serial_overflow_and_max_len(db):  # 01 7.10 5단계: 자릿수·max_len을 넘으면 오류
    with db() as s:
        add_rule(s, "T_SMALL", "작은 번호", "T(B)", "없음", 2, sample="T01")
        assert [core.next_no("T_SMALL") for _ in range(99)][-1] == "T99"
        with pytest.raises(Conflict):
            core.next_no("T_SMALL")  # 100은 두 자리를 넘는다
        add_rule(s, "T_LONG", "긴 번호", "(P)-(A)-(B)", "YYYY", 4, max_len=12, sample="")
        assert core.next_no("T_LONG", date(2026, 1, 1), parent="AB") == "AB-2026-0001"  # 12자
        with pytest.raises(Conflict):
            core.next_no("T_LONG", date(2026, 1, 1), parent="ABC")  # 13자


def test_next_no_auto_off_returns_none(db):  # 01 7.10 1단계: 자동생성여부가 꺼진 규칙은 None(부른 쪽이 중복만 검사)
    with db() as s:
        add_rule(s, "T_MANUAL", "수동 번호", "M(B)", "없음", 3, auto_yn=False)
        assert core.next_no("T_MANUAL") is None
        with pytest.raises(LookupError):
            core.next_no("NO_SUCH_RULE")


def test_next_no_without_serial_duplicate_error(db):  # (B)가 없는 규칙은 줄기가 번호이고 이미 낸 번호면 오류
    with db() as s:
        add_rule(s, "T_STEM", "줄기 번호", "ITP-(P)", "없음", 0)
        assert core.next_no("T_STEM", parent="A1") == "ITP-A1"
        with pytest.raises(Conflict):
            core.next_no("T_STEM", parent="A1")
        assert core.next_no("T_STEM", parent="A2") == "ITP-A2"


def test_next_no_is_not_consumed_by_rollback_of_other_stem(app, db):  # 현재값은 부른 문서의 트랜잭션에서 커밋된다
    with pytest.raises(RuntimeError):
        with db():
            assert core.next_no("EX_DRAFT_NO", date(2026, 5, 1)) == "EX20260501-0001"
            raise RuntimeError("문서 저장 실패")
    with db():
        assert core.next_no("EX_DRAFT_NO", date(2026, 5, 1)) == "EX20260501-0001"  # 되돌려져 번호가 비지 않는다


def test_next_no_concurrent_requests_get_distinct_numbers(tmp_path):  # 01 7.10 4단계: 동시 채번에도 번호가 겹치지 않는다
    url = f"sqlite:///{(tmp_path / 'gw_concurrent.db').as_posix()}"
    settings = Settings(database_url=url, secret_key="k", enc_key="e", admin_password="Gw!Admin2026", secure_cookie=False,
                        attach_dir=str(tmp_path / "attach"), mail_log="")
    database = Database(url)
    create_app(settings, database)
    Base.metadata.create_all(database.engine)
    from gw.seed import run_all

    with database.session() as s:
        run_all(s, demo_docs=False)  # 시연 결재 문서가 같은 날짜의 번호를 먼저 쓰지 않게 한다
    got: list[str] = []
    errors: list[BaseException] = []
    lock = threading.Lock()

    def worker():
        try:
            for _ in range(5):
                with database.session():
                    n = core.next_no("AP_DOC_ID", date(2026, 11, 18))
                with lock:
                    got.append(n)
        except BaseException as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    database.dispose()
    assert not errors, errors
    assert len(got) == 30 and len(set(got)) == 30
    assert sorted(got)[0] == "GW20261118-000001" and sorted(got)[-1] == "GW20261118-000030"
