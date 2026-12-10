"""02 작업지시의 알림 규칙 seed — 7.12절 표의 규칙 열한 개 (`owner_doc` = `02`).

ORDER 410: 알림 규칙 도우미(`nt/seed/s170_rules.py`의 `add_nt_rule`, ORDER 170)와 02 기준 seed(`s400_base.py`) 뒤.
이 파일은 규칙 행만 넣는다. 알림을 실제로 부르는 것(`nt_put`·`@nt_extractor`)은 02의 수신·배분·배정·배치 처리가 한다.

| 규칙 | 부르는 곳(뒤에 만든다) |
|---|---|
| `WO-RECEIVED`, `WO-CHANGED`, `WO-STOPPED`, `WO-CANCELED`, `WO-CANCEL-REJECTED`, `WO-REWORK` | IF-MES-02·08 받는 처리(`wo_receive`, `wo_receive_rework`, 7.1~7.4절) |
| `WO-DISPATCHED`, `WO-ASSIGN-BLOCKED` | 배분·배정 처리(`wo_dispatch`, 배정, 7.6·7.8절) |
| `WO-NOT-DISPATCHED` | 일일. 대상 추출 `wo_ext_not_dispatched`(상태 `접수`이고 ERP 작업예정일 − `wo.dispatch_lead_days` ≤ 기준일, dedup 작업지시번호) |
| `WO-LATE` | 일일. 대상 추출 `wo_ext_late`(7.10절 늦음이 정상이 아닌 것, dedup 작업지시번호 + 늦음구분. 중요도는 규칙 값 `보통`, 7일 이상이면 추출 처리가 `높음`을 넘긴다) |
| `WO-ASSIGN-QUAL` | 일일. 대상 추출 `wo_ext_assign_qual`(그날 `WO.DAILY`의 `매일재확인` 줄 중 결과 차단·경고, dedup 작업지시번호 + 사번) |

시점·중요도·수신자·메일·화면·POP·필수는 7.12절 표 그대로다. 제목·링크 틀은 이 파일이 정했다(02 12절). 줄 틀은 표의 "줄 틀(예)"이다.
수신자 `생산관리`는 `group_members('PRODCTL', 공장)`, `반장`은 `crew_leader(작업반)`, `작업반`은 `('C', crew_seq)`(POP 띠), `품질책임자`는 `QAMGR`,
`용접관리`는 `WELDENG`이다. `WO-REWORK`의 `merge_key`는 `NCR:{ncr_no}`, `WO-RECEIVED`는 `PLAN:{plan_no}`로 `nt_put`을 부르는 쪽이 넘긴다.
"""

from __future__ import annotations

import re

from mes.modules.nt.seed.s170_rules import add_nt_rule

ORDER = 410

DOC = "02"
_S, _D = "단독", "일일 알림 메일"

# (규칙코드, 알림 이름, 시점, 중요도, 메일 묶음, 메일, 화면, POP, 필수, 수신자, 추출 처리, 제목 틀, 줄 틀, 링크 틀)
RULES = [
    ("WO-RECEIVED", "작업지시 접수", "즉시", "보통", _S, 0, 1, 0, 0, "생산관리", None,
     "", "{wo_no} {item_name} {proc_name} 접수 (생산계획 {plan_no})", "#/s/02-02?wo_no={wo_no}"),
    ("WO-DISPATCHED", "작업지시 배분·변경", "즉시", "보통", _S, 0, 1, 1, 0, "작업반(POP 띠), 반장", None,
     "", "{wo_no} {proc_name} {action} {plan_start}~{plan_end} {shift}", "#/s/02-03?wo_no={wo_no}"),
    ("WO-CHANGED", "ERP 작업지시 변경·완료 되돌림(배분 뒤)", "즉시", "보통", _S, 0, 1, 0, 0, "생산관리, 반장", None,
     "", "{wo_no} ERP 변경: {changed_cols}", "#/s/02-03?wo_no={wo_no}"),
    ("WO-STOPPED", "작업지시 중단·중단취소", "즉시", "높음", _S, 1, 1, 1, 1, "작업반(POP 띠), 반장, 생산관리", None,
     "[MES] 작업지시 {wo_no} ERP {action}", "{wo_no} ERP {action}", "#/s/02-03?wo_no={wo_no}"),
    ("WO-CANCELED", "작업지시 취소", "즉시", "보통", _S, 0, 1, 1, 0, "생산관리, (배분이었으면) 작업반(POP 띠)·반장", None,
     "", "{wo_no} ERP 취소", "#/s/02-04?erp_wo_no={wo_no}"),
    ("WO-CANCEL-REJECTED", "작업지시 취소 거부(실적 있음)", "즉시", "높음", _S, 1, 1, 0, 1, "생산관리", None,
     "[MES] 작업지시 {wo_no} 취소 거부", "{wo_no} 취소 거부: 실적 있음 {result_no}", "#/s/02-04?erp_wo_no={wo_no}"),
    ("WO-REWORK", "재작업지시 접수", "즉시", "높음", _S, 1, 1, 0, 0, "생산관리, 품질책임자(QAMGR), 원작업지시 작업반 반장", None,
     "[MES] 재작업지시 {wo_no} 접수", "{wo_no} 재작업지시 접수 — 원부적합 {ncr_no}, 원작업지시 {orig_wo_no}", "#/s/02-02?wo_no={wo_no}"),
    ("WO-ASSIGN-BLOCKED", "용접사 배정 차단", "즉시", "높음", _S, 1, 1, 0, 1, "배정한 사람, 반장, 용접관리(WELDENG)", None,
     "[MES] 용접사 배정 차단 {wo_no}", "{wo_no} {worker_name} 배정 차단: {process} {welder_result} {expire_date}", "#/s/02-02?wo_no={wo_no}"),
    ("WO-NOT-DISPATCHED", "미배분 작업지시", "일일", "보통", _D, 1, 1, 0, 0, "생산관리", "wo_ext_not_dispatched",
     "", "{wo_no} 미배분 — ERP 작업예정일 {work_date}", "#/s/02-02?wo_no={wo_no}"),
    ("WO-LATE", "작업지시 늦음", "일일", "보통", _D, 1, 1, 0, 0, "생산관리, 반장", "wo_ext_late",
     "", "{wo_no} {late_kind} {days}일 (예정 {plan_start}~{plan_end})", "#/s/02-03?wo_no={wo_no}"),
    ("WO-ASSIGN-QUAL", "배정 용접사 자격 재확인", "일일", "높음", _D, 1, 1, 0, 1, "반장, 생산관리, 용접관리(WELDENG)", "wo_ext_assign_qual",
     "", "{wo_no} {worker_name} {result}: {message}", "#/s/02-02?wo_no={wo_no}"),
]

# 줄·제목·링크 틀의 `{이름}` 설명(알림 설정 화면 01-24의 자리표시자 목록)
PARAMS = {
    "wo_no": "작업지시번호", "item_name": "품명", "proc_name": "공정 이름", "plan_no": "생산계획번호", "plan_start": "예정 시작일",
    "plan_end": "예정 종료일", "shift": "조업", "changed_cols": "바뀐 칸(이전 → 이후)", "result_no": "실적번호", "ncr_no": "원부적합번호",
    "orig_wo_no": "원작업지시번호", "worker_name": "성명", "process": "용접 프로세스", "welder_result": "04 판정",
    "expire_date": "만료일", "work_date": "ERP 작업예정일", "late_kind": "늦음구분", "days": "늦음 일수", "result": "자격확인결과",
    "message": "자격 확인 내용",
    "action": "동작(배분·배분변경·배분취소·다른 반으로 옮김 / 중단 — 시작·실적 불가·중단취소 — 다시 시작할 수 있음)",
}

_PH = re.compile(r"\{(\w+)\}")


def _param_desc(*tpls: str) -> str:
    names: list[str] = []
    for t in tpls:
        for n in _PH.findall(t or ""):
            if n not in names:
                names.append(n)
    return ", ".join("{" + n + "} " + PARAMS.get(n, "") for n in names).strip()


def run(s) -> None:
    for i, (cd, name, timing, imp, mg, mail, screen, pop, mand, who, extractor, title, line, link) in enumerate(RULES, start=1):
        add_nt_rule(s, cd, name, DOC, timing=timing, importance=imp, mail_group=mg, mail_yn=bool(mail), screen_yn=bool(screen),
                    pop_yn=bool(pop), mandatory_yn=bool(mand), recipient_desc=who, extractor=extractor, title_tpl=title,
                    line_tpl=line, link_tpl=link, param_desc=_param_desc(title, line, link), sort_no=i * 10)
