"""결산 단계 처리와 체크 항목 등록을 앱 시작 때 불러온다(`codehelps/`는 자동 불러오기 폴더다).

등록 본문은 `close_prep.py`(탭 1)·`close_calc.py`(탭 2의 1·2)·`close_slip.py`(탭 2의 3, 05 원천 `COCLOSE` 등록)·`close_post.py`(탭 2의 4, 결산 후 체크)·
`check_services.py`(결산 전 체크)에 있다. 결산 실행 틀(`close_engine.execute`)도 실행 전에 `close_engine.HANDLER_MODULES`를 불러오지만,
05의 전표입력(자동전표) 창이 `COCLOSE` 원천을 열고 결산데이터체크조회가 결산 후 항목을 보이려면 앱 시작 때 불러와야 한다.
"""

from .. import check_services, close_calc, close_post, close_prep, close_slip  # noqa: F401
