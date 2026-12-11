-- 시스템마다 DB 하나와 전용 로그인 하나 (전체 계획서 7절).
-- 각 로그인은 자기 DB에만 사용자로 있고 db_owner다(create_all·reset이 스키마를 만든다). 다른 DB에는 권한이 없다.
-- 비밀번호는 sqlcmd -v 로 넘긴다(docker-compose.yml의 mssql-init).

SET NOCOUNT ON;

IF DB_ID(N'erp') IS NULL CREATE DATABASE erp COLLATE Korean_Wansung_CI_AS;
IF DB_ID(N'pms') IS NULL CREATE DATABASE pms COLLATE Korean_Wansung_CI_AS;
IF DB_ID(N'mes') IS NULL CREATE DATABASE mes COLLATE Korean_Wansung_CI_AS;
IF DB_ID(N'gw')  IS NULL CREATE DATABASE gw  COLLATE Korean_Wansung_CI_AS;
GO

IF SUSER_ID(N'erp_app') IS NULL CREATE LOGIN erp_app WITH PASSWORD = N'$(ERP_DB_PASSWORD)', DEFAULT_DATABASE = erp, CHECK_POLICY = ON;
IF SUSER_ID(N'pms_app') IS NULL CREATE LOGIN pms_app WITH PASSWORD = N'$(PMS_DB_PASSWORD)', DEFAULT_DATABASE = pms, CHECK_POLICY = ON;
IF SUSER_ID(N'mes_app') IS NULL CREATE LOGIN mes_app WITH PASSWORD = N'$(MES_DB_PASSWORD)', DEFAULT_DATABASE = mes, CHECK_POLICY = ON;
IF SUSER_ID(N'gw_app')  IS NULL CREATE LOGIN gw_app  WITH PASSWORD = N'$(GW_DB_PASSWORD)',  DEFAULT_DATABASE = gw,  CHECK_POLICY = ON;
GO

USE erp;
IF USER_ID(N'erp_app') IS NULL CREATE USER erp_app FOR LOGIN erp_app;
ALTER ROLE db_owner ADD MEMBER erp_app;
GO
USE pms;
IF USER_ID(N'pms_app') IS NULL CREATE USER pms_app FOR LOGIN pms_app;
ALTER ROLE db_owner ADD MEMBER pms_app;
GO
USE mes;
IF USER_ID(N'mes_app') IS NULL CREATE USER mes_app FOR LOGIN mes_app;
ALTER ROLE db_owner ADD MEMBER mes_app;
GO
USE gw;
IF USER_ID(N'gw_app') IS NULL CREATE USER gw_app FOR LOGIN gw_app;
ALTER ROLE db_owner ADD MEMBER gw_app;
GO

-- AI 허브(AI 01 6.2절·5.3절, 00 8절). 다른 시스템과 달리 로그인을 셋으로 나눈다.
--   hub_owner: db_owner. 스키마 생성·마이그레이션(`hub reset`이 HUB_OWNER_DATABASE_URL로 쓴다).
--   hub_app:   런타임. 읽기·쓰기·실행만, DDL 없음. au_event·au_anchor의 UPDATE·DELETE DENY는 표가 생긴 뒤
--              `hub reset`이 건다(표가 없으면 DENY를 걸 수 없다).
--   hub_exec:  승인 실행기(순서 5) 자리. 권한은 `hub reset`이 실행 계정 보기(v_exec_account)와 감사 기록 추가만 준다.
IF DB_ID(N'hub') IS NULL CREATE DATABASE hub COLLATE Korean_Wansung_CI_AS;
GO

IF SUSER_ID(N'hub_owner') IS NULL CREATE LOGIN hub_owner WITH PASSWORD = N'$(HUB_OWNER_DB_PASSWORD)', DEFAULT_DATABASE = hub, CHECK_POLICY = ON;
IF SUSER_ID(N'hub_app')   IS NULL CREATE LOGIN hub_app   WITH PASSWORD = N'$(HUB_APP_DB_PASSWORD)',   DEFAULT_DATABASE = hub, CHECK_POLICY = ON;
IF SUSER_ID(N'hub_exec')  IS NULL CREATE LOGIN hub_exec  WITH PASSWORD = N'$(HUB_EXEC_DB_PASSWORD)',  DEFAULT_DATABASE = hub, CHECK_POLICY = ON;
GO

USE hub;
IF USER_ID(N'hub_owner') IS NULL CREATE USER hub_owner FOR LOGIN hub_owner;
ALTER ROLE db_owner ADD MEMBER hub_owner;
IF USER_ID(N'hub_app') IS NULL CREATE USER hub_app FOR LOGIN hub_app;
ALTER ROLE db_datareader ADD MEMBER hub_app;
ALTER ROLE db_datawriter ADD MEMBER hub_app;
GRANT EXECUTE TO hub_app;
IF USER_ID(N'hub_exec') IS NULL CREATE USER hub_exec FOR LOGIN hub_exec;
GO

-- 운영 수집기(plantcollect)의 점검 로그인 monitor_op (AI 03 5.2절, AI 02 4.4절).
-- 서버 상태(VIEW SERVER STATE: 성능 카운터로 로그 사용률·파일 크기)와 msdb의 백업 이력(backupset) 읽기만 준다.
-- 앱 DB에는 사용자로 넣지 않는다(데이터를 읽지 못한다). 로그 사용률·파일 크기·복구 모델은 서버 수준 보기로 읽는다.
USE master;
IF SUSER_ID(N'monitor_op') IS NULL CREATE LOGIN monitor_op WITH PASSWORD = N'$(MONITOR_OP_DB_PASSWORD)', DEFAULT_DATABASE = master, CHECK_POLICY = ON;
GRANT VIEW SERVER STATE TO monitor_op;
GO
USE msdb;
IF USER_ID(N'monitor_op') IS NULL CREATE USER monitor_op FOR LOGIN monitor_op;
GRANT SELECT ON OBJECT::dbo.backupset TO monitor_op;
GO
