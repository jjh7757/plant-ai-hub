"""도구 목록과 인자 형식 (AI 01 4.1절). `tl_tool` seed도 이 목록에서 만든다.

인자 형식은 작은 JSON 스키마 꼴이다: `{"type": "object", "properties": {...}, "required": [...]}`.
정의에 없는 인자는 받지 않는다(422 `invalid_args`). 사람(대상 사번)이 걸리는 도구의 사번 인자는 **없다**: 허브가 위임 토큰의
사번으로 채운다(01 3.3절). 에이전트가 `emp_no`를 넣으면 정의에 없는 인자라 거절된다.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from plant_common.errors import Invalid

from ...system import SYSTEMS
from ..lg import guidance

SEVERITIES = ("상", "중", "하", "정보")
SYMPTOMS = ("연동오류", "화면오류", "기타")


@dataclass(frozen=True)
class Tool:
    tool_cd: str
    description: str
    schema: dict
    need_delegation: bool
    source: str
    result_grade: str


def _obj(props: dict, required: tuple[str, ...] = ()) -> dict:
    return {"type": "object", "properties": props, "required": list(required), "additionalProperties": False}


_SYS = {"type": "string", "enum": list(SYSTEMS)}
_TIME = {"type": "string", "format": "date-time"}
_SPAN = {"since": _TIME, "until": _TIME}
_NAME = {"type": "string", "description": "서버·서비스의 이름이나 주소"}
# 단계별 조사에서 모델이 고를 수 있는 도구(설치 때 허용한 것만 보인다)
INVESTIGATE_TOOLS = ("rec.sources", "rec.flows", "rec.logins", "rec.logs", "rec.changes", "rec.processes", "rec.transfers", "rec.space", "ops.alerts", "ops.history", "ops.backups",
                     "sys.map", "sys.host", "sys.reach", "sys.where", "kb.search", "kb.related")

TOOLS: dict[str, Tool] = {t.tool_cd: t for t in [
    Tool("ops.summary", "운영 요약(연동·작업·로그인·열람 거부·메일·키 만료). system을 주지 않으면 네 시스템을 합친다",
         _obj({"system": _SYS, "since": _TIME, "until": _TIME}), False, "IF-AI-01", "항목마다"),
    Tool("account.status", "요청자 본인의 그 시스템 계정 상태(대상은 허브가 위임 토큰의 사번으로 채운다)",
         _obj({"system": _SYS}, ("system",)), True, "IF-AI-02", "사내"),
    Tool("ops.backups", "백업·복구 시험 결과(기본 24시간 + 마지막 복구 시험). 줄마다 대상 시스템(target)·종류(전체·로그 등)·결과(성공·경고·실패)·끝난 시각·크기. 그 기간에 줄이 없는 대상은 백업 보고가 오지 않았다는 뜻이지 성공했다는 뜻이 아니다",
         _obj({"since": _TIME}), False, "허브 op_backup_run", "사내"),
    Tool("ops.alerts", "운영 경보·점검(min_severity 기본 중)",
         _obj({"since": _TIME, "min_severity": {"type": "string", "enum": list(SEVERITIES)}}), False, "허브 op_alert", "항목마다"),
    Tool("ops.history", "점검 이력: 점검마다 기간 처음·지금 단계, 바뀐 시각, 숫자의 처음·최소·최대·마지막(48시간 이하, 정상이던 것도 준다). samples는 점검한 횟수라 1이면 변화를 알 수 없다",
         _obj({"since": _TIME, "until": _TIME}, ("since",)), False, "허브 op_check_log", "사내"),
    Tool("hub.status", "허브 자신: 작업 실패, 무결성 검사, 앵커와 수거, 차단 스위치, 게이트웨이 판정 집계",
         _obj({}), False, "허브 sy_job_run·au_*·lg_*", "사내"),
    Tool("ticket.forward", "처리하지 못한 증상을 IT-OPS 화면 알림으로 넘긴다(정해진 칸만. 직원 원문은 허브가 대화 기록에서 붙인다)",
         _obj({"system": {"type": "string", "enum": [*SYSTEMS, "hub"]},
               "symptom_kind": {"type": "string", "enum": list(SYMPTOMS)}, "occurred_at": _TIME},
              ("system", "symptom_kind")), True, "허브 알림", "사내"),
    # 단계별 조사의 기록 조회(AI 06 3절). 열린 조사 건에서만 쓴다
    Tool("rec.flows", "통신 기록: 방화벽이 버린(차단한) 연결만 있다. 허용된 통신은 기록에 남지 않는다. 어디서 어디로 어느 포트로 갔나. 최근 20건과 묶음별 건수",
         _obj({"src": _NAME, "dst": _NAME, "port": {"type": "integer"}, "action": {"type": "string", "enum": ["차단"]}, **_SPAN}),
         False, "허브 op_record", "사내"),
    Tool("rec.logins", "로그인 기록: 누가 어디서 어느 서버에 성공했나 실패했나. user는 가명 토큰(P001)만 받는다",
         _obj({"host": _NAME, "user": {"type": "string"}, "src": _NAME, "result": {"type": "string", "enum": ["성공", "실패"]}, **_SPAN}),
         False, "허브 op_record", "사내"),
    Tool("rec.logs", "서버·서비스 로그. contains는 글에 든 낱말",
         _obj({"host": _NAME, "service": _NAME, "level": {"type": "string", "enum": ["정보", "경고", "오류"]}, "contains": {"type": "string"}, **_SPAN}),
         False, "허브 op_record", "사내"),
    Tool("rec.changes", "변경 기록: 설정 파일에서 바뀐 줄, 서비스의 시작과 중지",
         _obj({"host": _NAME, "service": _NAME, "contains": {"type": "string"}, **_SPAN}), False, "허브 op_record", "사내"),
    Tool("rec.processes", "그 서버에서 가장 최근에 본 프로그램 목록(실행한 계정, 시작 시각, 명령줄). " + guidance.PROCESSES_DESC_ADD,
         _obj({"host": _NAME}, ("host",)), False, "허브 op_record", "사내"),
    Tool("rec.transfers", "반출 기록(메일 검사 판정): 누가 어느 컴퓨터에서 어느 받는 곳으로 무엇을 보내 허용·차단·보류됐나. `registered`는 첨부가 등록 문서와 일치했다는 뜻이고 승인이 아니다. 승인은 `승인` 칸(text)에 번호나 어긋난 까닭으로 적힌다. user는 가명 토큰(P001)만 받는다. contains는 파일 이름·규칙·문서 번호에 든 낱말",
         _obj({"user": {"type": "string"}, "src": _NAME, "dst": {"type": "string", "description": "받는 도메인이나 협력사 이름"},
               "action": {"type": "string", "enum": ["허용", "차단", "보류"]}, "contains": {"type": "string"}, **_SPAN}),
         False, "허브 op_record", "사내"),
    Tool("rec.space", "용량 기록: DB 로그·디스크 폴더가 왜 찼나. host는 경보의 DB 이름이나 디스크 라벨. db-log는 사용률과 비우지 못하는 이유"
                      "(values.wait로 본다. LOG_BACKUP은 로그 백업이 안 와서, ACTIVE_TRANSACTION은 끝나지 않은 작업이 붙잡아서이고 이때는 로그 백업만으로 안 비워진다. "
                      "wait_raw는 늦은 값이라 근거로 삼지 않는다), db-tran은 끝나지 않은 작업, folder는 크기·늘어난 양·보관 기간이 지난 파일. 최근 20건과 묶음별 건수",
         _obj({"host": _NAME, "service": {"type": "string", "enum": ["db-log", "db-tran", "folder"]},
               "level": {"type": "string", "enum": ["정보", "경고", "오류"]}, **_SPAN}), False, "허브 op_record", "사내"),
    Tool("rec.sources", "서버와 기록 종류마다 건수와 마지막 시각. 기록이 없는 것인지 아무 일도 없던 것인지 가른다",
         _obj({}), False, "허브 op_record", "사내"),
    # 시스템 그래프 조회(AI 10 6절). 열린 조사 건에서만 쓴다. 기록이 아니라 정의 파일에서 만든 설계(의도)다
    Tool("sys.map", "시스템 구성 자료(설계): 구역과 서버·업무 시스템의 목록. 이름·구역·주소·종류·모으는 기록 종류. 포트와 흐름은 없다",
         _obj({}), False, "허브 sg_graph", "대외비"),
    Tool("sys.host", "시스템 구성 자료(설계): 서버 하나의 카드. 구역·주소·종류·포트·평소 프로세스 꼴·기록 종류마다 수집 여부·들어오고 나가는 허용 흐름 ID. 이름·주소·`이름(주소)` 꼴을 받는다",
         _obj({"name": {"type": "string", "description": "서버·업무 시스템의 이름이나 주소, 또는 경보에 적힌 이름(주소) 꼴"}}, ("name",)),
         False, "허브 sg_graph", "대외비"),
    Tool("sys.reach", "시스템 구성 자료(설계): 방화벽의 허용 흐름. src와 dst를 모두 주면 직접 가는 허용 흐름이 있는지와 흐름을 세 단계까지 이은 길이 있는지를 판정한다. 허용 흐름이 없다는 것은 길이 설계에 없다는 뜻이지 안전하다는 뜻이 아니다",
         _obj({"src": _NAME, "dst": _NAME, "port": {"type": "integer"}}), False, "허브 sg_graph", "대외비"),
    Tool("sys.where", "시스템 구성 자료(설계): 어떤 자료의 원본이 어디에 있나. 맡은 서버·서비스, 설정 이름, 단일 원본 여부, 변경이 들어오는 기록",
         _obj({"topic": {"type": "string", "description": guidance.WHERE_TOPIC_DESC_NEW}}, ("topic",)), False, "허브 sg_graph", "대외비"),
    # 지식 검색(AI 16 4.2절). 열린 조사 건에서 모델이 고른 조회로만 쓴다. 기록이 아니라 공개 문서의 일반 설명이다
    Tool("kb.search", "공개 보안 지식(ATT&CK 공격 기법)과 제품 문서(SQL Server, Guacamole)의 글을 찾는다. 일어난 일의 기록이 아니다. 카드 다섯 장까지",
         _obj({"query": {"type": "string", "description": "찾을 핵심 낱말. 영어로 쓰고 기법 번호(T1110)·오류 번호(9002)는 그대로"},
               "area": {"type": "string", "enum": ["보안", "운영"], "description": "보안(공격 기법)·운영(제품 문서). 모르면 비운다"}}, ("query",)),
         False, "허브 kb_doc", "공개"),
    # 지식 검색 2단계(AI 16 5.5절). kb.search가 보여 준 기법의 확인 방법. host를 주면 구성 정보의 수집 상태가 붙어 대외비다
    Tool("kb.related", "kb_search가 보여 준 기법을 그 서버에서 확인하려면 우리 기록 가운데 무엇을 봐야 하는지(기록 종류와 부를 도구)와, "
                       "host를 주면 그 서버에서 그 기록을 모으고 있는지(수집·차단만·수집안함·해당없음·모름). 완화책 이름도 준다. "
                       "method는 그 기록 종류를 그 방법으로 모을 때만 보인다는 조건이고, configs는 그 서버에서 바뀐 줄을 모으는 설정 파일의 전부다",
         _obj({"id": {"type": "string", "description": "이 조사에서 kb_search가 보여 준 카드의 기법 번호(T1046)"}, "host": _NAME}, ("id",)),
         False, "허브 kb_edge", "항목마다"),
    Tool("llm.investigate", "단계별 조사의 모델 호출(AI 06 4절). 모델이 다음에 볼 기록이나 결론을 고른다. 대화 기록은 허브가 보관한다",
         {"type": "object", "properties": {"data_refs": {"type": "array"}, "note": {"type": "string"}}, "required": [], "additionalProperties": False},
         False, "게이트웨이", "—"),
    Tool("llm.converse", "모델 호출(게이트웨이 01 4.2절). purpose·template_id·messages·data_refs·max_tokens",
         {"type": "object", "properties": {"purpose": {"type": "string"}, "template_id": {"type": "string"},
                                           "messages": {"type": "array"}, "data_refs": {"type": "array"},
                                           "max_tokens": {"type": "integer"}},
          "required": ["purpose"], "additionalProperties": False}, False, "게이트웨이", "—"),
]}


def validate_args(tool: Tool, args: Any) -> dict:
    if args is None:
        args = {}
    if not isinstance(args, dict):
        raise Invalid("args는 JSON 객체입니다.", code="invalid_args")
    props = tool.schema.get("properties", {})
    extra = [k for k in args if k not in props]
    if extra:
        raise Invalid(f"정의에 없는 인자: {', '.join(extra)}", code="invalid_args")
    for k in tool.schema.get("required", []):
        if args.get(k) in (None, ""):
            raise Invalid(f"{k}이(가) 없습니다.", code="invalid_args")
    for k, v in args.items():
        p = props[k]
        t = p.get("type")
        if v is None:
            continue
        if t == "string":
            if not isinstance(v, str) or len(v) > 200:
                raise Invalid(f"{k}은(는) 글이어야 합니다.", code="invalid_args")
            if "enum" in p and v not in p["enum"]:
                raise Invalid(f"{k}은(는) {', '.join(p['enum'])} 중 하나입니다.", code="invalid_args")
            if p.get("format") == "date-time":
                try:
                    datetime.fromisoformat(v.replace("Z", "+00:00"))
                except ValueError:
                    raise Invalid(f"{k}은(는) ISO 시각입니다.", code="invalid_args") from None
        elif t == "integer" and (not isinstance(v, int) or isinstance(v, bool)):
            raise Invalid(f"{k}은(는) 정수입니다.", code="invalid_args")
        elif t == "array" and not isinstance(v, list):
            raise Invalid(f"{k}은(는) 목록입니다.", code="invalid_args")
    return args


def describe(tool: Tool) -> dict:
    return {"tool_cd": tool.tool_cd, "description": tool.description, "args": tool.schema,
            "need_delegation": tool.need_delegation, "result_grade": tool.result_grade}
