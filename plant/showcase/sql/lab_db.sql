-- 실습용 DB erp_hist(시연 서버에만). 경보 조사 화면의 "로그 백업 실행"을 방문자가 실제로 눌러 볼 자리다(lab/lab.py가 로그를 채운다).
-- 업무 DB 다섯과는 상관이 없다. 로그 파일은 128MB로 고정해 서버 디스크를 채우지 못한다. 다시 돌려도 안전하다(mssql-init이 켤 때마다 돌린다).
-- 로그인 lab_op: 이 DB의 백업과 채우기, 서버 상태 읽기(로그 사용률)만. 업무 DB에는 사용자가 아니라 읽지도 백업하지도 못한다.

SET NOCOUNT ON;

IF DB_ID(N'erp_hist') IS NULL
BEGIN
    CREATE DATABASE erp_hist COLLATE Korean_Wansung_CI_AS;
    ALTER DATABASE erp_hist SET RECOVERY FULL;
    ALTER DATABASE erp_hist MODIFY FILE (NAME = N'erp_hist_log', SIZE = 128MB, MAXSIZE = 128MB, FILEGROWTH = 0);
    ALTER DATABASE erp_hist MODIFY FILE (NAME = N'erp_hist', MAXSIZE = 512MB);
END
GO

USE master;
IF SUSER_ID(N'lab_op') IS NULL CREATE LOGIN lab_op WITH PASSWORD = N'$(LAB_OP_DB_PASSWORD)', DEFAULT_DATABASE = master, CHECK_POLICY = ON;
IF USER_ID(N'lab_op') IS NULL CREATE USER lab_op FOR LOGIN lab_op;
GRANT VIEW SERVER STATE TO lab_op;
GRANT VIEW DEFINITION ON CERTIFICATE::plant_backup_cert TO lab_op;
GO
USE msdb;
IF USER_ID(N'lab_op') IS NULL CREATE USER lab_op FOR LOGIN lab_op;
GRANT SELECT ON OBJECT::dbo.backupset TO lab_op;
GO
USE erp_hist;
IF OBJECT_ID(N'dbo.hist_row') IS NULL CREATE TABLE dbo.hist_row (id int IDENTITY PRIMARY KEY, pad char(4000) NOT NULL);
IF USER_ID(N'lab_op') IS NULL CREATE USER lab_op FOR LOGIN lab_op;
ALTER ROLE db_backupoperator ADD MEMBER lab_op;
GRANT VIEW DEFINITION TO lab_op;
GRANT VIEW DATABASE STATE TO lab_op;
GRANT SELECT, INSERT, ALTER ON OBJECT::dbo.hist_row TO lab_op;  -- ALTER는 비우기(TRUNCATE)에 쓴다
GO
