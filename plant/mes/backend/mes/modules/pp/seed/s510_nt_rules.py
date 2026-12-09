"""03 POP 실적·자재의 알림 규칙 seed — 7.20절 표의 규칙 열 개 (`owner_doc` = `03`).

ORDER 510: 알림 규칙 도우미(`nt/seed/s170_rules.py`의 `add_nt_rule`, ORDER 170)와 03 기준 seed(`s500_base.py`) 뒤.

| 규칙 | 부르는 곳 |
|---|---|
| `PP-CALL`, `PP-CALL-ESC`, `PP-AUTO-CLOSED`, `PP-FORCE-CLOSED`, `PP-STOP-LONG`, `PP-UNCONFIRMED` | `pp`(실적·관리자호출) — 이 파일은 규칙 행만 넣는다 |
| `MT-ISSUE-RECV`, `MT-ISSUE-CANCELED` | `mt/receive.py`(IF-MES-09 받는 처리) |
| `MT-HEAT-MISMATCH` | `mt/tag_services.py`(용해번호 대조) |
| `MT-RECV-WAIT` | 일일. 대상 추출 `mt/jobs/extractors.py`의 `mt_ext_recv_wait`(01 `NT.DAILY` 06:30) |

시점·중요도·수신자·메일·화면·POP·필수는 7.20절 표 그대로다. 제목·줄·링크 틀은 표의 "줄 틀(예)"를 따랐고 제목과 링크는 이 파일이 정했다
(03 12절). 수신자 `반장`은 `crew_leader(작업반)`, `작업반`은 `('C', crew_seq)`(POP 띠), `생산관리`는 `PRODCTL`, `품질책임자`는 `QAMGR`, `검사원`은
`INSPECTOR` 그룹 구성원이다(공장별).
"""

from __future__ import annotations

import re

from mes.modules.nt.seed.s170_rules import add_nt_rule

ORDER = 510

DOC = "03"

# (규칙코드, 알림 이름, 시점, 중요도, 메일 묶음, 메일, 화면, POP, 필수, 수신자, 추출 처리, 제목 틀, 줄 틀, 링크 틀)
RULES = [
    ("PP-CALL", "관리자호출", "즉시", "긴급", "단독", 0, 1, 1, 1, "7.11절의 받는 사람(반장·검사원·생산관리)", None,
     "[MES] 관리자호출", "{crew} {term} {call_kind} 호출: {reason} {memo}", "#/s/03-04"),
    ("PP-CALL-ESC", "관리자호출 무응답", "즉시", "긴급", "단독", 1, 1, 0, 1, "생산관리, 반장", None,
     "[MES] 관리자호출 무응답", "{crew} {call_kind} 호출 {min}분 무응답", "#/s/03-04"),
    ("PP-AUTO-CLOSED", "열린 작업 자동 종료", "즉시", "보통", "단독", 0, 1, 1, 0, "반장, 작업반", None,
     "", "{result_no} {wo_no} 자동 종료 {end_at} — 확인·정정", "#/s/03-03"),
    ("PP-FORCE-CLOSED", "중단으로 강제 종료", "즉시", "높음", "단독", 0, 1, 1, 0, "반장, 작업반", None,
     "", "{wo_no} ERP 중단 — 열린 작업 {n}건 종료", "#/s/03-01"),
    ("PP-STOP-LONG", "긴 작업정지", "즉시", "보통", "단독", 0, 1, 1, 0, "반장, 작업반", None,
     "", "{result_no} {stop_reason} 정지 {min}분", "#/s/03-02"),
    ("PP-UNCONFIRMED", "미확인 실적", "일일", "보통", "일일 알림 메일", 1, 1, 0, 0, "반장", "pp_ext_unconfirmed",
     "", "{crew} {work_date} 미확인 실적 {n}건", "#/s/03-03"),
    ("MT-ISSUE-RECV", "자재 출고 통지", "즉시", "보통", "단독", 0, 1, 1, 0, "작업지시의 배분 작업반, 그 반장(없으면 생산관리)", None,
     "", "{out_no}-{serl} {item_name} {lot_no} {qty}{unit} 출고 — 수령·식별표", "#/s/03-06?erp_out_no={out_no}"),
    ("MT-ISSUE-CANCELED", "출고취소·출고 변경(식별·투입 뒤)", "즉시", "높음", "단독", 1, 1, 1, 1, "반장, 생산관리(투입 뒤면 품질책임자도)", None,
     "[MES] 출고취소·출고 변경", "{out_no}-{serl} {tag_no} 출고취소 — {action}", "#/s/03-06?erp_out_no={out_no}"),
    ("MT-HEAT-MISMATCH", "용해번호 불일치", "즉시", "높음", "단독", 1, 1, 0, 1, "품질책임자, 생산관리, 반장", None,
     "[MES] 용해번호 불일치", "{tag_no} 용해번호 불일치 ERP {erp} / 실물 {stamp} / 성적서 {cert}", "#/s/03-07?tag_no={tag_no}"),
    ("MT-RECV-WAIT", "수령 대기 오래됨", "일일", "보통", "일일 알림 메일", 1, 1, 0, 0, "생산관리", "mt_ext_recv_wait",
     "", "{out_no}-{serl} {item_name} 수령 대기 {hours}시간", "#/s/03-06?erp_out_no={out_no}"),
]

_PH = re.compile(r"\{(\w+)\}")


def _param_desc(*tpls: str) -> str:
    names: list[str] = []
    for t in tpls:
        for n in _PH.findall(t or ""):
            if n not in names:
                names.append(n)
    return ", ".join("{" + n + "}" for n in names)


def run(s) -> None:
    for i, (cd, name, timing, imp, mg, mail, screen, pop, mand, who, extractor, title, line, link) in enumerate(RULES, start=1):
        add_nt_rule(s, cd, name, DOC, timing=timing, importance=imp, mail_group=mg, mail_yn=bool(mail), screen_yn=bool(screen),
                    pop_yn=bool(pop), mandatory_yn=bool(mand), recipient_desc=who, extractor=extractor, title_tpl=title,
                    line_tpl=line, link_tpl=link, param_desc=_param_desc(title, line, link), sort_no=i * 10)
