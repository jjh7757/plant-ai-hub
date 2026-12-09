"""네 시스템(ERP·PMS·MES·그룹웨어 결재)이 같이 쓰는 공용 패키지.

공용 패키지는 특정 시스템의 테이블 이름을 모른다. 시스템은 시작할 때
`plant_common.system.configure()`로 자기 모델과 컬럼 이름의 대응(`Binding`)을 넘긴다.
"""
