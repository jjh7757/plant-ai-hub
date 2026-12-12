-- 복구 시험 인스턴스 plant-mssql-rt (AI 03 5.2·5.3절). 운영 인스턴스와 다른 서버다.
--  - 마스터 키(백업 인증서를 들여올 때 개인키를 보호한다)
--  - 로그인 restore_rt: 이 인스턴스에서만 sysadmin(복원·검사·삭제). 운영 인스턴스에는 없는 로그인이라 운영 DB에 닿지 않는다.
--    설계(AI 03 5.2절)는 dbcreator였는데, 복원한 DB의 소유자 SID가 백업 원본의 것(sa)으로 남아 dbcreator 로그인은
--    복원한 DB 안에 들어가지 못했다(CHECKDB·행 수 대조 불가, 확인함). 그래서 복구 시험 인스턴스 안에서만 sysadmin으로 올렸다.
--  - 백업 인증서 plant_backup_cert는 `plantbackup cert-import`가 봉인 사본에서 들여오고 restore_rt에 VIEW DEFINITION을 준다(ⓞ단계).
SET NOCOUNT ON;
USE master;
IF NOT EXISTS (SELECT 1 FROM sys.symmetric_keys WHERE name = N'##MS_DatabaseMasterKey##')
    CREATE MASTER KEY ENCRYPTION BY PASSWORD = N'$(RT_DMK_PASSWORD)';
IF SUSER_ID(N'restore_rt') IS NULL CREATE LOGIN restore_rt WITH PASSWORD = N'$(RESTORE_RT_DB_PASSWORD)', DEFAULT_DATABASE = master, CHECK_POLICY = ON;
ALTER SERVER ROLE dbcreator ADD MEMBER restore_rt;
ALTER SERVER ROLE sysadmin ADD MEMBER restore_rt;
IF USER_ID(N'restore_rt') IS NULL CREATE USER restore_rt FOR LOGIN restore_rt;
GO
