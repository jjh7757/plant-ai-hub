from __future__ import annotations

import pytest
from conftest import make_rrn

from dlpgate.textscan import find_markers, find_rrns, fingerprints, marker_pattern, valid_rrn


@pytest.fixture(scope="module")
def pats(cfg):
    return marker_pattern(cfg.policy.markers, cfg.policy.marker_labels)


@pytest.mark.parametrize("line,grade", [
    ("[대외비]", "대외비"), ("대외비", "대외비"), ("등급: 대외비", "대외비"), ("보안 등급 : 대외비", "대외비"), ("CONFIDENTIAL", "대외비"),
    ("  - 대 외 비 -  ", "대외비"), ("대​외​비", "대외비"), ("[대외비] HRSG 도면 송부", "대외비"), ("Classification: Confidential", "대외비"),
    ("[통제기술]", "통제기술"), ("등급: 통제기술", "통제기술"), ("CONTROLLED TECHNOLOGY", "통제기술"),
])
def test_marker_hits(pats, line, grade):
    assert grade in find_markers(line, pats)


@pytest.mark.parametrize("line", [
    "대외비가 아닌 자료입니다", "이 문서는 대외비 등급이 아닙니다", "대외비 문서 목록을 정리했습니다", "confidential 하게 다루지 마세요 공개 자료",
    "등급 분류 기준표", "", "일반 업무 메일입니다",
])
def test_marker_misses(pats, line):
    assert find_markers(line, pats) == set()


def test_marker_per_line(pats):
    assert find_markers("안녕하세요\n대외비\n끝", pats) == {"대외비"}
    assert find_markers("안녕하세요 대외비\n끝", pats) == set()


def test_rrn_validity():
    ok = make_rrn("900101", 1, "23456")
    assert valid_rrn(ok[:6], ok[7:])
    bad_check = ok[:-1] + str((int(ok[-1]) + 1) % 10)
    assert not valid_rrn(bad_check[:6], bad_check[7:])
    assert not valid_rrn("901301", "1234567")  # 13월
    assert not valid_rrn("900230", "1234567")  # 2월 30일


def test_rrn_count_distinct():
    nums = [make_rrn("85%02d01" % m, 1 + m % 2, "%05d" % (1000 + m)) for m in range(1, 7)]
    text = " / ".join(nums) + " / " + nums[0]  # 같은 번호 반복은 한 건
    assert len(find_rrns(text)) == 6
    assert len(find_rrns("전화 010-1234-5678, 사업자 123-45-67890, 주문 1234567890123")) == 0


def test_fingerprint_partial_paste():
    base = "".join(f"{i}번 배관 설계압력 {i * 3}.{i} MPa 재질 SA-{100 + i} 용접 검사 {i}. " for i in range(1, 80))
    full = fingerprints(base)
    part = fingerprints(base[len(base) // 3: len(base) // 3 * 2])
    assert part and len(part & full) / len(part) > 0.9
    other = fingerprints("".join(f"전혀 다른 문서 {i} 의 영업 보고 항목은 {i * 7} 건입니다. " for i in range(1, 80)))
    assert len(full & other) / len(full) < 0.05
    assert fingerprints("짧은 글") == set()
