"""실습망 안에서 도는 SMTP 전송 한 건(완성된 메일 파일을 그대로 보낸다). 인수: 서버 포트 봉투발신 받는이(쉼표로 여럿) 파일.
결과를 JSON 한 줄로 낸다: accepted(받아 감) / refused(5xx 거절) / deferred(4xx 일시 거절) / unreachable."""

import json
import smtplib
import sys

host, port, mail_from, rcpts, path = sys.argv[1:6]
data = open(path, "rb").read()
to = rcpts.split(",")
try:
    with smtplib.SMTP(host, int(port), timeout=60) as s:
        s.sendmail(mail_from, to, data)
    out = {"result": "accepted"}
except smtplib.SMTPRecipientsRefused as e:
    code, text = next(iter(e.recipients.values()))
    out = {"result": "refused" if code >= 500 else "deferred", "code": code, "text": text.decode(errors="replace")}
except (smtplib.SMTPResponseException, smtplib.SMTPSenderRefused) as e:
    code = e.smtp_code
    out = {"result": "refused" if code >= 500 else "deferred", "code": code, "text": e.smtp_error.decode(errors="replace") if isinstance(e.smtp_error, bytes) else str(e.smtp_error)}
except smtplib.SMTPServerDisconnected as e:
    out = {"result": "deferred", "code": 421, "text": f"서버가 연결을 끊음 {e}"[:200]}
except OSError as e:
    out = {"result": "unreachable", "text": type(e).__name__}
print(json.dumps(out, ensure_ascii=False))
