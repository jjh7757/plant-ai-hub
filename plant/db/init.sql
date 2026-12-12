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
--   hub_exec:  승인 실행기 `hub executor`. 권한은 `hub reset`이 준다: 실행 계정 보기(v_exec_account) 읽기, 승인 건 읽기와 상태·실행 칸 갱신, au_event 추가, if_log 기록, 코드 읽기(`hub/cli.py` MSSQL_PERMISSIONS).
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

-- ---------------------------------------------------------------------------------------------
-- 백업(AI 03 5절). plantbackup이 쓴다.
--  1) 다섯 DB의 복구 모델 FULL(로그 백업·시점 복구). 전체 백업이 한 번 있어야 로그가 쌓이기 시작한다.
--  2) 백업 인증서 plant_backup_cert: .bak을 AES_256으로 암호화한다(BACKUP … ENCRYPTION). 마스터 키는 master에 만든다.
--     인증서와 개인키는 `plantbackup cert-export`가 파일로 내보내 백업과 다른 곳(저장소에서 무시되는 로컬 경로)에 둔다.
--     봉인 보관 절차는 plant/ops/README.md. 인증서가 없으면 백업을 풀 수 없다.
--  3) 로그인 backup_op: 각 DB의 db_backupoperator만(BACKUP DATABASE·BACKUP LOG). dbcreator를 주지 않는다 —
--     dbcreator는 모든 DB를 만들고 지우고 복원할 수 있다. 데이터는 읽지 못한다(db_datareader 없음).
--     예외로 목록(manifest)의 행 수를 위해 VIEW DEFINITION·VIEW DATABASE STATE(메타데이터·상태 뷰만, 데이터 아님)를 준다.
-- ---------------------------------------------------------------------------------------------
ALTER DATABASE erp SET RECOVERY FULL;
ALTER DATABASE pms SET RECOVERY FULL;
ALTER DATABASE mes SET RECOVERY FULL;
ALTER DATABASE gw  SET RECOVERY FULL;
ALTER DATABASE hub SET RECOVERY FULL;
GO

USE master;
IF NOT EXISTS (SELECT 1 FROM sys.symmetric_keys WHERE name = N'##MS_DatabaseMasterKey##')
    CREATE MASTER KEY ENCRYPTION BY PASSWORD = N'$(MSSQL_DMK_PASSWORD)';
IF NOT EXISTS (SELECT 1 FROM sys.certificates WHERE name = N'plant_backup_cert')
    CREATE CERTIFICATE plant_backup_cert WITH SUBJECT = N'plant backup encryption', EXPIRY_DATE = '20291231';
IF SUSER_ID(N'backup_op') IS NULL CREATE LOGIN backup_op WITH PASSWORD = N'$(BACKUP_OP_DB_PASSWORD)', DEFAULT_DATABASE = master, CHECK_POLICY = ON;
IF USER_ID(N'backup_op') IS NULL CREATE USER backup_op FOR LOGIN backup_op;
GRANT VIEW DEFINITION ON CERTIFICATE::plant_backup_cert TO backup_op;
GO
USE erp;
IF USER_ID(N'backup_op') IS NULL CREATE USER backup_op FOR LOGIN backup_op;
ALTER ROLE db_backupoperator ADD MEMBER backup_op;
GRANT VIEW DEFINITION TO backup_op;
GRANT VIEW DATABASE STATE TO backup_op;
GO
USE pms;
IF USER_ID(N'backup_op') IS NULL CREATE USER backup_op FOR LOGIN backup_op;
ALTER ROLE db_backupoperator ADD MEMBER backup_op;
GRANT VIEW DEFINITION TO backup_op;
GRANT VIEW DATABASE STATE TO backup_op;
GO
USE mes;
IF USER_ID(N'backup_op') IS NULL CREATE USER backup_op FOR LOGIN backup_op;
ALTER ROLE db_backupoperator ADD MEMBER backup_op;
GRANT VIEW DEFINITION TO backup_op;
GRANT VIEW DATABASE STATE TO backup_op;
GO
USE gw;
IF USER_ID(N'backup_op') IS NULL CREATE USER backup_op FOR LOGIN backup_op;
ALTER ROLE db_backupoperator ADD MEMBER backup_op;
GRANT VIEW DEFINITION TO backup_op;
GRANT VIEW DATABASE STATE TO backup_op;
GO
USE hub;
IF USER_ID(N'backup_op') IS NULL CREATE USER backup_op FOR LOGIN backup_op;
ALTER ROLE db_backupoperator ADD MEMBER backup_op;
GRANT VIEW DEFINITION TO backup_op;
GRANT VIEW DATABASE STATE TO backup_op;
GO
