"""`security.same`: 비ASCII 문자열을 넣어도 예외 없이 거짓을 돌려준다(CSRF 헤더·로그인 표 비교)."""

from plant_common.security import csrf_for, read_ticket, same, sign_ticket


def test_same_handles_non_ascii_and_none():
    assert same("abc", "abc") is True
    assert same("abc", "abd") is False
    assert same("é", "abc") is False  # str 비교 그대로면 TypeError
    assert same("토큰", "토큰") is True
    assert same(None, "x") is False and same("x", None) is False


def test_ticket_and_csrf_with_non_ascii_do_not_raise():
    t = sign_ticket("secret", "12")
    assert read_ticket("secret", t) == "12"
    assert read_ticket("secret", "12.é" + "0" * 30) is None
    assert same(csrf_for("secret", "tok"), "é") is False
