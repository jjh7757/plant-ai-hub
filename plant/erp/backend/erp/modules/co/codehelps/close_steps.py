"""결산 단계 처리와 체크 항목 등록을 앱 시작 때 불러온다(`codehelps/`는 자동 불러오기 폴더다).

등록 본문은 `close_prep.py`(탭 1)·`close_calc.py`(탭 2)·`check_services.py`(7.10절 체크)에 있다. 결산 실행 틀(`close_engine.execute`)도
실행 전에 `close_engine.HANDLER_MODULES`를 불러오므로 이 파일이 없어도 등록은 된다.
"""

from .. import check_services, close_calc, close_prep  # noqa: F401
