"""장비 망 안의 컴퓨터가 사내 중계(relay:587)로 도면 메일을 보낸다. 받는 곳·보낸 사람·문서는 여기 정해 두고 인자로 받지 않는다.

    python3 send.py mistake   # pc: 승인 EX-2026-021 의 받는 도메인을 한 글자 틀리게 세 통(차단), 15초 뒤 바른 주소로(허용)
    python3 send.py stolen    # desktop: choi.mj 이름으로 대외비 도면 네 통을 밖으로(모두 차단)

한 통마다 결과를 JSON 한 줄로 낸다. 기대와 다르면 종료 코드 1. 꾸민 문서는 netlab/dlp/fixtures.py 가 코드로 만든다.
"""

from __future__ import annotations

import json
import os
import smtplib
import sys
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fixtures  # noqa: E402

RELAY = (os.environ["GEAR_NET"] + ".40.25", 587)
D = "garampower.example"
WAIT_SEC = int(os.environ.get("MISTAKE_WAIT_SEC", "15"))


def send(sender: str, rcpt: str, subject: str, nos: list[str]) -> dict:
    files = [(fixtures.drawing_name(n), fixtures.drawing_pdf(n)) for n in nos]
    msg = fixtures.build_message(sender, [rcpt], subject, "자료입니다.", files)
    try:
        with smtplib.SMTP(*RELAY, timeout=60) as s:
            s.sendmail(sender, [rcpt], msg)
        out = {"result": "accepted"}
    except smtplib.SMTPRecipientsRefused as e:
        code, _ = next(iter(e.recipients.values()))
        out = {"result": "refused" if code >= 500 else "deferred", "code": code}
    except smtplib.SMTPResponseException as e:
        out = {"result": "refused" if e.smtp_code >= 500 else "deferred", "code": e.smtp_code}
    except OSError as e:
        out = {"result": "unreachable", "error": type(e).__name__}
    print(json.dumps({"rcpt_domain": rcpt.split("@")[1], "docs": nos, **out}, ensure_ascii=False), flush=True)
    return out


def blocked(r: dict) -> bool:
    return r["result"] == "refused" and r.get("code") == 550


def mistake() -> bool:
    t, ok = uuid.uuid4().hex[:6], True
    for i, nos in enumerate((["GP-HRSG-0412"], ["GP-HRSG-0413"], ["GP-HRSG-0412", "GP-HRSG-0413"])):
        ok &= blocked(send(f"kim.ys@{D}", "design@hanbit-heavey.example", f"한빛중공업 검토용 도면 {i + 1} {t}", nos))
    time.sleep(WAIT_SEC)
    ok &= send(f"kim.ys@{D}", "design@hanbit-heavy.example", f"한빛중공업 검토용 도면 {t}", ["GP-HRSG-0412", "GP-HRSG-0413"])["result"] == "accepted"
    return ok


def stolen() -> bool:
    t = uuid.uuid4().hex[:6]
    return all([blocked(send(f"choi.mj@{D}", "files@drop-share.example", f"도면 확인 부탁 {t}-{i}", [no]))
                for i, no in enumerate(("GP-HRSG-0405", "GP-HRSG-0406", "GP-HRSG-0407", "GP-HRSG-0408"))])


if __name__ == "__main__":
    acts = {"mistake": mistake, "stolen": stolen}
    if sys.argv[1:2] not in ([k] for k in acts):
        sys.exit(__doc__)
    sys.exit(0 if acts[sys.argv[1]]() else 1)
