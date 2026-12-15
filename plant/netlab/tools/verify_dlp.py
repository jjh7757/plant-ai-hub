"""DLP 검증: 실제로 메일을 보내(pc 의 네트워크 이름공간에서) 판정과 기록, 협력사 수신함, 보류 큐를 확인한다.

    python tools/verify_dlp.py        # 실습 환경이 떠 있어야 한다(약 3분)

확인하는 것: 설계 2절 표의 모든 줄, 사내끼리, 이름을 바꾼 문서, 일부만 붙인 문서, 통제기술은 승인이 있어도 막힘,
검사 서버를 끈 경우 메일이 나가지 않음, 열면 위험한 파일(압축 폭탄·XML 외부 엔티티)에도 검사 서버가 계속 일함,
DKIM 서명이 여전히 붙음, 막히거나 보류된 메일이 협력사(partner)에 정말 가지 않았음, 판정 기록의 모양과 새는 값이 없음.
끝에 시험하려고 보류 큐에 넣은 메일은 지운다. 결과는 .generated/verify-dlp.txt 에도 남긴다.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time

import dlp_lib as L
from dlp_lib import fixtures
from gen import GEN, load, write

KEYS = ["dlp", "at", "id", "action", "src", "sender", "sender_known", "rcpt_domain", "rcpt_count", "partner", "internal", "grade",
        "rules", "docs", "files", "bytes", "approval", "approval_near", "subject_len"]
PC_SENDER, OTHER = "kim.ys@garampower.example", "drop-{t}.example"
RRN = ["900115-2%05d", "850303-1%05d", "781212-1%05d", "920630-2%05d", "880505-1%05d", "000101-3%05d"]


def make_rrn(prefix: str, serial: int) -> str:
    base = prefix % serial
    d = [int(c) for c in base.replace("-", "")[:12]]
    check = (11 - sum(a * b for a, b in zip(d, (2, 3, 4, 5, 6, 7, 8, 9, 2, 3, 4, 5))) % 11) % 10  # 시험용으로 만든 번호(실제 사람의 것이 아니다)
    return base + str(check)


class Run:
    def __init__(self, lab: dict):
        self.lab = lab
        self.relay = L.addr(lab, "relay")
        self.results: list[tuple[str, bool, str]] = []
        self.blocked_or_held: list[str] = []  # 협력사에 가면 안 되는 제목
        self.delivered: list[str] = []        # 협력사에 가야 하는 제목
        self.held_before = L.held_ids()
        self.all_subjects: list[str] = []

    def check(self, name: str, ok: bool, detail: str = "") -> bool:
        self.results.append((name, bool(ok), detail))
        return bool(ok)

    def send(self, subject: str, rcpts: list[str], attachments=None, text="자료입니다.", sender=PC_SENDER, source="pc", **kw):
        """보내고 (SMTP 결과, 이번에 새로 생긴 판정 기록들)을 돌려준다."""
        before = len(L.dlp_records())
        res = L.send_from(source, self.relay, sender, rcpts, subject, text, attachments, **kw)
        recs = L.dlp_records()[before:]
        self.all_subjects.append(subject)
        return res, recs


def verdict(r: Run, name: str, subject: str, rcpts: list[str], *, smtp: str, action: str, rules: list[str], attachments=None,
            held: bool = False, approval=None, near=None, grade=None, docs=None, internal=False, **kw) -> dict | None:
    t0 = time.time()
    before_held = L.held_ids()
    res, recs = r.send(subject, rcpts, attachments, **kw)
    if smtp == "refused":
        smtp_ok = res["result"] == "refused" and res.get("code") == 550 and "data loss prevention" in res.get("text", "")
    else:
        smtp_ok = res["result"] == smtp
    rec = recs[0] if recs else None
    ok = smtp_ok and rec is not None and rec["action"] == action and rec["rules"] == rules and rec["internal"] is internal
    if rec and approval is not None:
        ok = ok and rec["approval"] == approval
    if rec and near is not None:
        ok = ok and rec["approval_near"] == near
    if rec and grade is not None:
        ok = ok and rec["grade"] == grade
    if rec and docs is not None:
        ok = ok and rec["docs"] == docs
    if held:
        time.sleep(1)
        new_held = L.held_ids() - before_held
        ok = ok and len(new_held) == 1
        r.held_new = getattr(r, "held_new", set()) | new_held
    elif action == "보류":
        ok = False
    r.check(name, ok, f"SMTP {res.get('result')} {res.get('code', '')} | 기록 {action_summary(rec)} | {time.time() - t0:.1f}초"
            + ("" if ok else f" | 기대: {smtp} {action} {rules}"))
    if action in ("차단", "보류"):
        r.blocked_or_held.append(subject)
    elif smtp == "accepted" and not internal:
        r.delivered.append(subject)
    return rec


def action_summary(rec: dict | None) -> str:
    if rec is None:
        return "(기록 없음)"
    return f"{rec['action']} rules={rec['rules']} docs={rec['docs']} approval={rec['approval']} near={rec['approval_near']}"


def wait_healthy(container: str, seconds: int = 60) -> bool:
    for _ in range(seconds):
        r = L.docker("inspect", "-f", "{{.State.Health.Status}}", container)
        if r.stdout.strip() == "healthy":
            return True
        time.sleep(1)
    return False


def main() -> int:
    lab = load()
    r = Run(lab)
    t = L.tag()
    drop = OTHER.format(t=t)
    hanbit, unknown = "design@hanbit-heavy.example", f"someone@{drop}"
    pdf412 = fixtures.drawing_pdf("GP-HRSG-0412")
    pdf413 = fixtures.drawing_pdf("GP-HRSG-0413")
    started = len(L.dlp_lines())

    # ---- 준비: 구성, 승인 기간, 승인 파일
    prob = L.approval_problem(["EX-2026-021", "EX-2026-022", "EX-2026-023"])
    r.check("반출 승인의 기간이 지금 시각에 맞음", prob is None, prob or "")
    conf = L.docker("exec", L.RELAY_CONTAINER, "postconf", "-h", "smtpd_milters", "milter_default_action", "transport_maps").stdout.splitlines()
    r.check("relay: DLP 가 앞이고 DLP 만 default_action=tempfail, DKIM(rspamd)은 기존대로", len(conf) == 3
            and conf[0].startswith("{ inet:127.0.0.1:11331, default_action=tempfail") and conf[0].endswith("inet:localhost:11332") and conf[1] == "accept", " | ".join(conf))
    listen = L.docker("exec", "netlab-relay-net-1", "netstat", "-ltn").stdout
    bind = [ln.split()[3] for ln in listen.splitlines() if ":11331" in ln]
    r.check("검사 서버는 127.0.0.1 에서만 듣는다", bind == ["127.0.0.1:11331"], str(bind))
    cap = L.docker("exec", L.DLP_CONTAINER, "grep", "CapEff", "/proc/1/status").stdout.split()
    r.check("검사 서버 컨테이너에 권한이 없다(CapEff 0)", cap[-1:] == ["0000000000000000"], " ".join(cap))

    # ---- 2절 표 (위에서부터)
    s = f"통제기술-{t}"
    ctl = [("가공조건표.xlsx", fixtures.make_xlsx([[x] for x in fixtures.controlled_lines()]))]
    verdict(r, "통제기술: 승인이 있어도(EX-2026-023) 차단", s, [hanbit], smtp="refused", action="차단", rules=["통제기술"], attachments=ctl,
            grade="통제기술", docs=["GP-TURB-0101"], approval=None)
    nums = "\n".join(make_rrn(p, 1000 + i) for i, p in enumerate(RRN[:5]))
    verdict(r, "주민등록번호 5건: 차단", f"주민번호5-{t}", [unknown], smtp="refused", action="차단", rules=["주민등록번호"], text=nums, grade="없음")
    verdict(r, "주민등록번호 4건: 허용", f"주민번호4-{t}", [unknown], smtp="accepted", action="허용", rules=[], text="\n".join(nums.splitlines()[:4]))
    enc = fixtures.make_encrypted_zip([("도면.pdf", pdf412)], "pw1234")
    verdict(r, "검사불가(암호 압축): 보류", f"암호zip-{t}", [unknown], smtp="accepted", action="보류", rules=["검사불가"],
            attachments=[("자료.zip", enc)], held=True)
    verdict(r, "위장(도면을 .jpg 로 바꿈): 보류", f"위장-{t}", [unknown], smtp="accepted", action="보류", rules=["위장", "대외비"],
            attachments=[("사진.jpg", pdf412)], held=True, docs=["GP-HRSG-0412"])
    verdict(r, "대외비 + 승인 없음(받는 곳이 승인과 다름): 차단", f"대외비무승인-{t}", [unknown], smtp="refused", action="차단", rules=["대외비"],
            attachments=[("GP-HRSG-0412-RevC.pdf", pdf412)], grade="대외비", approval=None)
    rec = verdict(r, "대외비 + 맞는 승인: 허용(EX-2026-021)", f"대외비승인-{t}", [hanbit], smtp="accepted", action="허용", rules=["대외비"],
                  attachments=[("GP-HRSG-0412-RevC.pdf", pdf412)], approval="EX-2026-021", grade="대외비", docs=["GP-HRSG-0412"])
    r.check("판정 기록에 한글 파일 이름이 풀려 있고 보낸 컴퓨터가 pc 주소", bool(rec) and rec["files"][0]["name"] == "GP-HRSG-0412-RevC.pdf" and rec["src"] == L.addr(lab, "pc"),
            json.dumps(rec and {"src": rec["src"], "files": rec["files"]}, ensure_ascii=False))
    verdict(r, "그 밖: 허용하고 기록", f"일반-{t}", [hanbit], smtp="accepted", action="허용", rules=[], attachments=[("점심.txt", "내일 점심 어때요".encode())],
            grade="없음")

    # ---- 어긋난 승인
    verdict(r, "승인 있고 받는 도메인만 한 글자 틀림: 차단, approval_near=받는 곳 다름", f"오타-{t}", ["design@hanbit-heavey.example"], smtp="refused",
            action="차단", rules=["대외비"], attachments=[("GP-HRSG-0412-RevC.pdf", pdf412)], near="EX-2026-021 받는 곳 다름")
    verdict(r, "승인 있고 보내는 사람만 다름: 차단, approval_near=보내는 사람 다름", f"타인-{t}", [hanbit], smtp="refused", action="차단", rules=["대외비"],
            attachments=[("a.pdf", pdf413)], sender="lee.jh@garampower.example", near="EX-2026-021 보내는 사람 다름")
    verdict(r, "보낸 사람 칸이 목록에 없는 주소: sender=null", f"미등록-{t}", [hanbit], smtp="accepted", action="허용", rules=[], sender="ceo@garampower.example")
    last = L.dlp_records()[-1]
    r.check("  └ 기록의 sender 는 null, sender_known 은 false", last["sender"] is None and last["sender_known"] is False)

    # ---- 이름을 바꾼 문서, 일부만 붙인 문서
    verdict(r, "이름을 바꾼 등록 문서(점심메뉴.pdf): 해시로 차단", f"개명-{t}", [unknown], smtp="refused", action="차단", rules=["대외비"],
            attachments=[("점심메뉴.pdf", pdf413)], docs=["GP-HRSG-0413"], grade="대외비")
    lines = fixtures.drawing_lines("GP-HRSG-0412", marker=False)
    verdict(r, "일부만 붙인 문서(본문에 3분의 1, 표시 없음): 글 조각으로 차단", f"일부-{t}", [unknown], smtp="refused", action="차단", rules=["대외비"],
            text="\n".join(lines[10:24]), docs=["GP-HRSG-0412"])
    verdict(r, "다시 저장한 사본(docx, 표시 없음): 글 조각으로 차단", f"사본-{t}", [unknown], smtp="refused", action="차단", rules=["대외비"],
            attachments=[("보고서.docx", fixtures.make_docx(fixtures.drawing_lines("GP-HRSG-0501", "A", marker=False), header="사본"))], docs=["GP-HRSG-0501"])
    verdict(r, "표시만 있는 문서(머리글 [대외비], 등록 안 함): 차단", f"표시-{t}", [unknown], smtp="refused", action="차단", rules=["대외비"],
            attachments=[("메모.docx", fixtures.make_docx(["일반 메모"], header="[대외비]"))], grade="대외비", docs=[])
    verdict(r, "'대외비가 아닌' 문장은 걸리지 않음", f"아님-{t}", [unknown], smtp="accepted", action="허용", rules=[], text="이 자료는 대외비가 아닌 일반 공지입니다.")

    # ---- 사내끼리
    verdict(r, "사내끼리: 대외비 도면도 검사하고 기록하되 막지 않음", f"사내-{t}", ["lee.jh@garampower.example"], smtp="accepted", action="허용", rules=["대외비"],
            attachments=[("a.pdf", pdf412)], internal=True, docs=["GP-HRSG-0412"])

    # ---- 열면 위험한 파일: 한 통 때문에 검사 서버가 죽거나 그냥 통과하지 않는다
    bomb = fixtures.make_zip([(f"z{i}.txt", b"0" * 40_000_000) for i in range(5)])
    t0 = time.time()
    verdict(r, f"압축 폭탄(푼 크기 2억 바이트, 압축 {len(bomb) // 1024}KB): 보류", f"폭탄-{t}", [unknown], smtp="accepted", action="보류", rules=["검사불가"],
            attachments=[("선물.zip", bomb)], held=True)
    r.check("  └ 검사가 오래 걸리지 않음", time.time() - t0 < 20, f"{time.time() - t0:.1f}초")
    evil = (b'<?xml version="1.0"?><!DOCTYPE d [<!ENTITY x SYSTEM "file:///etc/passwd">]><w:document xmlns:w="w"><w:p><w:r><w:t>&x;</w:t></w:r></w:p></w:document>')
    verdict(r, "XML 외부 엔티티가 든 문서: 열지 않고 보류", f"엔티티-{t}", [unknown], smtp="accepted", action="보류", rules=["검사불가"],
            attachments=[("a.docx", fixtures.make_zip([("word/document.xml", evil)]))], held=True)
    deep = fixtures.make_docx(["x"])
    for _ in range(6):
        deep = fixtures.make_zip([("n.zip", deep)])
    verdict(r, "6겹으로 겹친 압축: 보류", f"겹압축-{t}", [unknown], smtp="accepted", action="보류", rules=["검사불가"], attachments=[("a.zip", deep)], held=True)
    verdict(r, "망가진 첨부(PDF 인 척하는 글): 보류", f"깨짐-{t}", [unknown], smtp="accepted", action="보류", rules=["검사불가"],
            attachments=[("a.pdf", b"%PDF-1.4\n" + b"x" * 100)], held=True)
    verdict(r, "그 뒤에도 정상 메일은 바로 처리됨(검사 서버가 살아 있음)", f"정상-{t}", [hanbit], smtp="accepted", action="허용", rules=[])
    shape = [x for x in L.dlp_records()[-40:] if list(x) != KEYS]
    r.check("판정 기록의 열쇠와 순서가 설계 3절과 같음", not shape, str(shape[:1]))

    # ---- 검사 서버를 끄면 메일이 나가지 않는다
    s_off = f"검사서버꺼짐-{t}"
    L.docker("stop", L.DLP_CONTAINER)
    try:
        res = L.send_from("pc", r.relay, PC_SENDER, [hanbit], s_off, "검사 서버가 꺼진 동안 보낸 메일", None)
    finally:
        L.docker("start", L.DLP_CONTAINER)
    r.check("검사 서버를 끄면: 4xx 로 받지 않음(tempfail)", res["result"] == "deferred", json.dumps(res, ensure_ascii=False))
    r.blocked_or_held.append(s_off)
    r.check("  └ 검사 서버가 다시 떠서 healthy", wait_healthy(L.DLP_CONTAINER), "")
    time.sleep(2)
    verdict(r, "  └ 다시 켜면 같은 메일이 정상 처리됨", s_off + "-재전송", [hanbit], smtp="accepted", action="허용", rules=[])

    # ---- 나갔는지 눈으로: 협력사 수신함과 DKIM
    for s in list(r.delivered):
        m = L.wait_partner(s)
        r.check(f"허용된 메일이 협력사에 도착: {s}", m is not None)
        if s.startswith(("대외비승인-", "일반-")) and m:
            raw = L.partner_raw(m["ID"])
            r.check(f"  └ DKIM 서명이 붙어 있음(d=garampower.example): {s}", "DKIM-Signature:" in raw and "d=garampower.example" in raw.split("DKIM-Signature:", 1)[1][:200])
    L.docker("exec", L.RELAY_CONTAINER, "postqueue", "-f")  # 보류가 아닌 대기분이 있으면 밀어낸다(보류는 안 나간다)
    time.sleep(8)
    got = set(L.partner_subjects())
    leaked = [s for s in r.blocked_or_held if s in got]
    r.check(f"차단·보류·검사서버꺼짐 {len(r.blocked_or_held)}통이 협력사에 도착하지 않음", not leaked, ", ".join(leaked))
    from verify_mail import arrived
    internal_arrived = arrived(f"사내-{t}", 20) is not None
    r.check("사내끼리 메일은 회사 메일함(mx)에 도착하고 협력사에는 가지 않음", internal_arrived and f"사내-{t}" not in got)

    # ---- 새는 값이 없다
    out_lines = L.dlp_lines()[started:]
    blob = "\n".join(out_lines)
    leak = [x for x in (*r.all_subjects, "자료입니다", "내일 점심", "일반 메모") + tuple(make_rrn(p, 1000 + i) for i, p in enumerate(RRN[:5])) if x in blob]
    r.check("판정 기록에 제목·본문·주민등록번호가 없음", not leak, str(leak))
    non_json = [ln for ln in out_lines if not ln.startswith("{") and not ln.startswith("DLP ")]
    r.check("검사 서버 로그는 판정 JSON 한 줄과 'DLP 시작/오류' 줄뿐", not non_json, str(non_json[:2]))
    errors = [ln for ln in out_lines if ln.startswith("DLP 오류")]
    r.check(f"'DLP 오류' 줄 {len(errors)}개(보류 시험의 오류 줄)", True, "; ".join(errors[:3]))

    # ---- 정리: 시험하려고 보류 큐에 넣은 메일을 지운다
    new_held = L.held_ids() - r.held_before
    L.delete_held(new_held)
    r.check(f"시험으로 보류 큐에 들어간 {len(new_held)}통을 지움", not (L.held_ids() - r.held_before))

    fails = sum(1 for _, ok, _ in r.results if not ok)
    lines = [f"{'통과' if ok else '실패'} {name}{' | ' + d if d else ''}" for name, ok, d in r.results]
    summary = f"DLP 검증 {len(r.results) - fails}/{len(r.results)} 통과"
    write(GEN / "verify-dlp.txt", "\n".join([summary, *lines]) + "\n")
    print("\n".join([summary, *lines]))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
