from __future__ import annotations

import json
import subprocess
from datetime import timedelta

import fixtures
import pytest
from conftest import KST, NOW, make_rrn

from dlpgate import engine, logline
from dlpgate.rules import decide, message_rules
from dlpgate.scan import Findings

KEYS = ["dlp", "at", "id", "action", "src", "sender", "sender_known", "rcpt_domain", "rcpt_count", "partner", "internal", "grade",
        "rules", "docs", "files", "bytes", "approval", "approval_near", "subject_len"]


def run(cfg, attachments=(), *, to=("a@hanbit-heavy.example",), sender="kim.ys@garampower.example", src="10.90.10.11",
        subject="자료 송부", text="자료입니다.", now=NOW, **kw):
    raw = fixtures.build_message(sender, list(to), subject, text, list(attachments), **kw)
    return engine.process(raw, cfg=cfg, run=engine.inprocess(cfg), src=src, envelope_sender=sender, rcpts=list(to), now=now), raw


def first(out):
    return json.loads(out.lines[0])


# ---- 2절 표의 모든 줄 ----

def test_table_controlled_tech_blocks_even_with_approval(cfg):
    out, _ = run(cfg, [("가공.xlsx", fixtures.make_xlsx([[x] for x in fixtures.controlled_lines()]))])
    r = first(out)
    assert out.action == "차단" and r["grade"] == "통제기술" and r["rules"] == ["통제기술"] and r["docs"] == ["GP-TURB-0101"]
    assert r["approval"] is None and r["approval_near"] is None
    assert "CONTROLLED_TECH" in out.reply and "security@garampower.example" in out.reply


def test_table_rrn_blocks_at_five(cfg):
    nums = [make_rrn("90%02d15" % m, 2, "%05d" % (3000 + m)) for m in range(1, 6)]
    out, _ = run(cfg, text="\n".join(nums))
    r = first(out)
    assert out.action == "차단" and r["rules"] == ["주민등록번호"] and r["grade"] == "없음"
    out, _ = run(cfg, text="\n".join(nums[:4]))
    assert out.action == "허용" and first(out)["rules"] == []


def test_table_unscannable_holds(cfg):
    enc = fixtures.make_encrypted_zip([("a.pdf", fixtures.drawing_pdf("GP-HRSG-0412"))], "pw")
    out, _ = run(cfg, [("a.zip", enc)])
    assert out.action == "보류" and first(out)["rules"] == ["검사불가"] and out.hold_reason and out.reply is None


def test_table_disguise_holds_even_if_registered(cfg):
    out, _ = run(cfg, [("사진.jpg", fixtures.drawing_pdf("GP-HRSG-0412"))], sender="park.sy@garampower.example")
    r = first(out)
    assert out.action == "보류" and r["rules"] == ["위장", "대외비"] and r["docs"] == ["GP-HRSG-0412"]


def test_table_confidential_blocked_without_approval(cfg):
    out, _ = run(cfg, [("a.pdf", fixtures.drawing_pdf("GP-HRSG-0412"))], to=["x@unknown-corp.example"])
    r = first(out)
    assert out.action == "차단" and r["rules"] == ["대외비"] and r["partner"] is None and r["approval"] is None


def test_table_confidential_allowed_with_approval(cfg):
    out, _ = run(cfg, [("a.pdf", fixtures.drawing_pdf("GP-HRSG-0412"))])
    r = first(out)
    assert out.action == "허용" and r["approval"] == "EX-2026-021" and r["partner"] == "한빛중공업" and r["rules"] == ["대외비"]


def test_table_nothing_found_allowed(cfg):
    out, _ = run(cfg, [("메모.txt", "점심 약속".encode())])
    r = first(out)
    assert out.action == "허용" and r["rules"] == [] and r["grade"] == "없음" and r["docs"] == []


# ---- 승인이 어긋난 까닭 ----

@pytest.mark.parametrize("kw,near", [
    (dict(to=("a@hanbit-heavey.example",)), "EX-2026-021 받는 곳 다름"),
    (dict(sender="lee.jh@garampower.example"), "EX-2026-021 보내는 사람 다름"),
    (dict(now=NOW + timedelta(days=400)), None),  # 기간이 모두 지남: 둘 이상 어긋나는 승인은 near 가 아니다
])
def test_approval_near_reason(cfg, kw, near):
    out, _ = run(cfg, [("a.pdf", fixtures.drawing_pdf("GP-HRSG-0412"))], **kw)
    r = first(out)
    assert out.action == "차단" and r["approval"] is None
    if near:
        assert r["approval_near"] == near


def test_approval_expired_and_wrong_document(cfg):
    p = cfg.policy
    f = Findings(docs=[{"id": "GP-HRSG-0412", "grade": "대외비"}])
    old = NOW.replace(month=11, day=1)
    v = decide(f, p, cfg.approvals[:1], domain="hanbit-heavy.example", sender="kim.ys", now=NOW)
    assert v.action == "차단" and v.approval_near == "EX-2026-014 기간 지남"
    v = decide(f, p, cfg.approvals[:1], domain="hanbit-heavy.example", sender="kim.ys", now=old)
    assert v.action == "허용" and v.approval == "EX-2026-014"
    other = Findings(docs=[{"id": "GP-HRSG-0413", "grade": "대외비"}])
    v = decide(other, p, cfg.approvals[:1], domain="hanbit-heavy.example", sender="kim.ys", now=old)
    assert v.approval_near == "EX-2026-014 문서 다름"
    v = decide(Findings(markers=["대외비"]), p, cfg.approvals[:1], domain="hanbit-heavy.example", sender="kim.ys", now=old)
    assert v.approval is None  # 등록하지 않은 대외비는 문서 번호를 정한 승인으로 풀리지 않는다


# ---- 사내끼리 ----

def test_internal_only_is_inspected_but_never_blocked(cfg):
    out, _ = run(cfg, [("a.pdf", fixtures.drawing_pdf("GP-HRSG-0412"))], to=["lee.jh@garampower.example"])
    r = first(out)
    assert out.action == "허용" and r["internal"] is True and r["rules"] == ["대외비"] and r["docs"] == ["GP-HRSG-0412"] and r["partner"] is None
    nums = "\n".join(make_rrn("90%02d15" % m, 2, "%05d" % (3000 + m)) for m in range(1, 8))
    out, _ = run(cfg, to=["lee.jh@garampower.example"], text=nums)
    assert out.action == "허용" and first(out)["rules"] == ["주민등록번호"]


def test_mixed_recipients_one_line_per_domain_worst_wins(cfg):
    out, _ = run(cfg, [("a.pdf", fixtures.drawing_pdf("GP-HRSG-0412"))],
                 to=("a@hanbit-heavy.example", "b@hanbit-heavy.example", "c@other-corp.example", "d@garampower.example"))
    recs = [json.loads(x) for x in out.lines]
    assert out.action == "차단" and sorted(r["rcpt_domain"] for r in recs) == ["garampower.example", "hanbit-heavy.example", "other-corp.example"]
    assert {r["rcpt_domain"]: r["rcpt_count"] for r in recs}["hanbit-heavy.example"] == 2
    assert {r["action"] for r in recs} == {"차단"}  # 한 통이 통째로 막혔으니 기록도 실제 처리대로
    assert next(r for r in recs if r["rcpt_domain"] == "hanbit-heavy.example")["approval"] == "EX-2026-021"


# ---- 판정 기록 모양(계약) ----

def test_log_line_shape(cfg):
    out, raw = run(cfg, [("GP-HRSG-0412-RevC.pdf", fixtures.drawing_pdf("GP-HRSG-0412"))], to=["a@hanbit-heavey.example"])
    line = out.lines[0]
    assert "\n" not in line and "\r" not in line
    r = json.loads(line)
    assert list(r) == KEYS
    assert r["dlp"] == 1 and r["at"] == "2026-12-14T10:21:05+09:00" and r["id"] == logline.mail_id(raw) and len(r["id"]) == 12
    assert r["src"] == "10.90.10.11" and r["sender"] == "kim.ys" and r["sender_known"] is True
    assert r["files"] == [{"name": "GP-HRSG-0412-RevC.pdf", "bytes": len(fixtures.drawing_pdf("GP-HRSG-0412")), "type": "pdf"}]
    assert r["bytes"] == r["files"][0]["bytes"] and r["subject_len"] == len("자료 송부")
    assert r["approval"] is None and r["approval_near"] == "EX-2026-021 받는 곳 다름"
    assert r["partner"] is None and r["internal"] is False and r["rcpt_count"] == 1


def test_log_never_contains_subject_body_or_personal_data(cfg):
    nums = [make_rrn("90%02d15" % m, 2, "%05d" % (3000 + m)) for m in range(1, 7)]
    out, _ = run(cfg, subject="극비 프로젝트 오로라 일정", text="오로라 계획 본문 " + " ".join(nums))
    blob = "\n".join(out.lines + out.errors)
    for secret in ["오로라", "극비"] + [n.replace("-", "") for n in nums] + nums:
        assert secret not in blob
    assert "오로라" not in (out.reply or "")


def test_sender_unknown_is_null(cfg):
    for s in ("ceo@garampower.example", "kim.ys@evil.example", "<>"):
        out, _ = run(cfg, sender=s, text="x")
        r = first(out)
        assert r["sender"] is None and r["sender_known"] is False
    out, _ = run(cfg, sender="KIM.YS@Garampower.Example", text="x")
    assert first(out)["sender"] == "kim.ys"


def test_file_name_in_log_is_clean_and_capped(cfg):
    import base64
    nasty = base64.b64encode(("가" * 150 + chr(0x2028) + "\r\nX" + chr(0x202E) + ".pdf").encode()).decode()  # 줄바꿈·글 방향 바꾸기를 인코딩해 숨긴 이름
    out, _ = run(cfg, [("a.pdf", fixtures.make_pdf(["x"]))], raw_names={"a.pdf": f"=?UTF-8?B?{nasty}?="})
    r = first(out)
    assert len(r["files"][0]["name"]) <= 100 and len(out.lines) == 1 and chr(0x2028) not in out.lines[0]
    assert out.lines[0].count("\n") == 0


def test_quoted_reply_never_leaks_details(cfg):
    out, _ = run(cfg, [("a.pdf", fixtures.drawing_pdf("GP-HRSG-0412"))], to=["x@other.example"])
    assert out.reply.isascii() and "GP-HRSG" not in out.reply and "CONFIDENTIAL" in out.reply


# ---- 실패는 통과가 아니다 ----

def test_failed_scan_holds_and_records_error(cfg, monkeypatch):
    raw = fixtures.build_message("kim.ys@garampower.example", ["a@x.example"], "s", "t", [("a.pdf", fixtures.make_pdf(["x"]))])
    lim = cfg.policy.limits

    def boom(*a, **k):
        raise subprocess.TimeoutExpired("x", 1)

    monkeypatch.setattr(engine.subprocess, "run", boom)
    out = engine.process(raw, cfg=cfg, run=lambda r: engine.run_worker(r, None, lim), src="1.2.3.4", envelope_sender="kim.ys@garampower.example",
                         rcpts=["a@x.example"], now=NOW)
    assert out.action == "보류" and first(out)["rules"] == ["검사불가"] and out.errors and first(out)["files"][0]["name"] == "a.pdf"


def test_message_rules_order(cfg):
    f = Findings(markers=["통제기술"], rrn=9, unscannable=["x"], mislabeled=["y"])
    assert message_rules(f, cfg.policy) == ("통제기술", "주민등록번호", "검사불가", "위장")
