"""실습망 안에서 도는 SMTP 시험 한 건. 인수: 서버 포트 봉투발신 받는이 머리글발신 제목. 결과를 JSON 한 줄로 낸다."""

import json
import smtplib
import sys
from email.message import EmailMessage
from email.utils import formatdate, make_msgid

host, port, mail_from, rcpt, header_from, subject = sys.argv[1:7]
msg = EmailMessage()
msg["From"], msg["To"], msg["Subject"] = header_from, rcpt, subject
msg["Date"], msg["Message-ID"] = formatdate(localtime=True), make_msgid(domain=header_from.split("@")[1])
msg.set_content("실습망 메일 인증 시험입니다.\n")
try:
    with smtplib.SMTP(host, int(port), timeout=20) as s:
        s.send_message(msg, from_addr=mail_from, to_addrs=[rcpt])
    out = {"result": "accepted"}
except smtplib.SMTPRecipientsRefused as e:
    code, text = next(iter(e.recipients.values()))
    out = {"result": "refused", "code": code, "text": text.decode(errors="replace")}
except smtplib.SMTPResponseException as e:
    out = {"result": "refused", "code": e.smtp_code, "text": e.smtp_error.decode(errors="replace")}
except OSError as e:
    out = {"result": "unreachable", "text": type(e).__name__}
out["id"] = msg["Message-ID"].strip("<>")
print(json.dumps(out, ensure_ascii=False))
