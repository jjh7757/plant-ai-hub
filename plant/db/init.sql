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
