"""04 시스템 설정 (PMS 04 3.2절 표 전부). 키는 설계서 글자 그대로, `owner_doc`은 `04`.

`dv.store_root`(첨부 저장 위치)는 비워 둔다. 비면 첨부 저장소가 `pms.config.DATA_DIR / "files"`를 쓴다(7.13절, 04 12절).
`dv.allow_ext`는 설계서의 `doc·docx` 같은 묶음 표기를 쉼표로 풀어 적었다.
"""

from __future__ import annotations

from pms.modules.sy.seed.s130_config import add_config

ORDER = 401

# (키, 묶음, 설정명, 형식, seed 값, 최소, 최대, 설명)
CONFIGS = [
    ("rk.attention_score", "리스크", "리스크 주의 필요 문턱", "숫자", 6, 1, 9, "상태 `관리`이고 위험도가 이 값 이상이면 주의 필요(7.6절)"),
    ("gr.due_soon_days", "게이트", "게이트 심사 임박 일 수", "숫자", 7, 0, 90, "04-01 카드 표시, 종합 대시보드 `심사 임박 · 지연`, 알림"),
    ("gr.delay_issue_auto", "게이트", "게이트 지연 이슈 자동 등록", "예아니오", True, None, None, "7.4절"),
    ("is.delay_high_days", "이슈", "지연 이슈 심각도를 H로 올리는 지연 일 수", "숫자", 14, 1, 365, "작업 지연·게이트 지연 이슈에 함께 쓴다(7.7절)"),
    ("gr.cond_notice_days", "게이트", "조건 기한 알림(기한 n일 전)", "숫자", 3, 0, 30, "기한 n일 전과 기한 다음 날 알린다(7.3절)"),
    ("is.want_days", "이슈", "이슈 조치희망일 기본값(등록일 + n일)", "숫자", 7, 0, 365, "04-09, 이슈 생성 처리"),
    ("is.blocker_clear_status", "이슈", "GR 블로커 해소 상태", "글", "종료,취소", None, None, "쉼표로 이은 이슈 상태 이름(7.5절)"),
    ("is.ncr_gr_blocker", "이슈", "NCR 이슈의 GR 블로커 기본값", "예아니오", True, None, None,
     "05가 NCR 이슈를 만들 때 읽는다(7.5절). 05의 `MF_NCR_GR_BLOCKER`를 대신한다"),
    ("dv.store_root", "산출물·첨부", "첨부 저장 위치", "글", None, None, None,
     "서버 디스크 폴더 경로. 비우면 데이터 폴더 아래 `files`(7.13절)"),
    ("dv.file_max_mb", "산출물·첨부", "첨부 한 파일 최대 크기(MB)", "숫자", 200, 1, 2048, "첨부 저장소"),
    ("dv.allow_ext", "산출물·첨부", "첨부 허용 확장자", "글",
     "pdf,doc,docx,xls,xlsx,ppt,pptx,dwg,dxf,step,stp,jpg,png,zip,txt", None, None, "쉼표로 이은 확장자. 산출물 종류가 따로 정하면 그것을 쓴다"),
    ("dv.bulk_max_cnt", "산출물·첨부", "일괄 다운로드 최대 건수", "숫자", 200, 1, 5000, "04-13"),
    ("dv.bulk_max_gb", "산출물·첨부", "일괄 다운로드 합계 최대(GB)", "숫자", 2, 1, 50, "04-13"),
    ("dv.download_log_years", "산출물·첨부", "내려받기 기록 보관(년)", "숫자", 5, 1, 30, "`dv_download_log`. 01의 `@purge`가 지운다"),
]


def run(s):
    for key, group, name, vtype, value, lo, hi, desc in CONFIGS:
        add_config(s, key, group, name, vtype, value, min_val=lo, max_val=hi, description=desc, owner_doc="04")
