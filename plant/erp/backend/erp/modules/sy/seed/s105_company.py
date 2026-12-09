"""법인 한 줄과 사용자로그인정책 (ERP 01 5.1·5.33절).

회사 이름은 아직 정하지 않았다(전체 계획서 10절 3). 여기 한 곳에만 "(가칭)" 임시 값을 두고,
화면·응답은 모두 `sy_company.company_name`을 읽는다. 실제 회사 이름을 쓰지 않는다.
"""

from ..models import SyCompany, SyLoginPolicy

ORDER = 105

COMPANY_NAME = "(가칭) 발전기자재 주식회사"


def run(s):
    s.add(SyCompany(company_seq=1, company_name=COMPANY_NAME, company_name_en="(Tentative) Power Equipment Co.",
                    ceo_name="(가칭) 대표", base_currency="KRW", fiscal_start_month=1, base_lang="ko"))
    s.flush()
    # 5.33 seed: 9자리, 같은 문자 3번 연속 금지, 숫자·영문·특수문자 필수, 90일, 5회, 3회, 세션 30분, 화면잠금 15분,
    # 휴면 90일, 2단계 인증은 외부사원과 Administrator 구성원 필수(대상 ext_admin), 수단 E-mail
    from plant_common.codes import code

    s.add(SyLoginPolicy(company_seq=1, pw_min_len=9, pw_repeat_limit=3, req_digit=True, req_upper=False, req_lower=True,
                        req_special=True, pw_valid_days=90, fail_limit=5, reuse_limit=3, session_timeout_min=30,
                        lock_screen_min=15, dormant_days=90, mfa_use=True, mfa_target="ext_admin",
                        mfa_methods=code("1004", "E-mail", session=s), mfa_code_valid_min=5))
