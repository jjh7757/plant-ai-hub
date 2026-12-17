-- 조사 체험 `dblog`가 쓰는 자리(시연 서버에만). 업무 DB erp 안에 대량 입력용 표 하나와 그 표만 쓰는 로그인 lab_op를 둔다(lab/lab.py가 이 표에 자료를 넣어 로그를 채운다).
-- 다시 돌려도 안전하다(mssql-init이 켤 때마다 돌린다). 옛 실습용 DB erp_hist가 남아 있으면 지운다.
--
-- erp의 로그 파일은 256MB로 고정한다(86%는 약 220MB). 시드와 ERP의 평소 일이 쓰는 로그는 70MB 안팎이라 넉넉하고, 체험이 채워도 서버 디스크는 차지 않는다.
-- 고정하지 않으면 로그가 2TB까지 자란다. 가득 차면 ERP의 저장이 모두 실패하므로 lab.py는 90%에서 입력을 멈추고 로그 백업을 부탁한다.
--
-- 로그인 lab_op: lab.bulk_in에 넣고 비우기, 서버 상태 읽기(로그 사용률·열린 작업·마지막 백업 시각)만. erp의 다른 표는 읽지도 쓰지도 못하고 백업 권한도 없다
-- (로그 백업은 백업 서비스가 한다. 조치 서버에는 업무 백업의 비밀번호와 저장소를 주지 않는다).

SET NOCOUNT ON;

USE master;
IF DB_ID(N'erp_hist') IS NOT NULL
BEGIN
    ALTER DATABASE erp_hist SET SINGLE_USER WITH ROLLBACK IMMEDIATE;
    DROP DATABASE erp_hist;
END
IF EXISTS (SELECT 1 FROM msdb.dbo.backupset WHERE database_name = N'erp_hist') EXEC msdb.dbo.sp_delete_database_backuphistory @database_name = N'erp_hist';
GO

-- 256MB보다 작으면 256MB로 키우고 고정한다. 이미 256MB 이상이면 지금 크기를 상한으로 정하고 자동 증가만 끈다(크기를 줄이지는 않는다).
DECLARE @log sysname = (SELECT name FROM sys.master_files WHERE database_id = DB_ID(N'erp') AND type = 1);
DECLARE @pages bigint = (SELECT size FROM sys.master_files WHERE database_id = DB_ID(N'erp') AND type = 1);
DECLARE @sql nvarchar(400);
IF @log IS NOT NULL AND @pages < 256 * 128
    SET @sql = N'ALTER DATABASE erp MODIFY FILE (NAME = ' + QUOTENAME(@log) + N', SIZE = 256MB, MAXSIZE = 256MB, FILEGROWTH = 0)';
ELSE IF @log IS NOT NULL
    SET @sql = N'ALTER DATABASE erp MODIFY FILE (NAME = ' + QUOTENAME(@log) + N', MAXSIZE = ' + CAST(@pages * 8 AS nvarchar(20)) + N'KB, FILEGROWTH = 0)';
IF @sql IS NOT NULL EXEC (@sql);
GO

IF SUSER_ID(N'lab_op') IS NULL CREATE LOGIN lab_op WITH PASSWORD = N'$(LAB_OP_DB_PASSWORD)', DEFAULT_DATABASE = master, CHECK_POLICY = ON;
IF USER_ID(N'lab_op') IS NULL CREATE USER lab_op FOR LOGIN lab_op;
GRANT VIEW SERVER STATE TO lab_op;
IF EXISTS (SELECT 1 FROM sys.certificates WHERE name = N'plant_backup_cert') REVOKE VIEW DEFINITION ON CERTIFICATE::plant_backup_cert FROM lab_op;  -- 옛 판의 백업 권한
GO
USE msdb;
IF USER_ID(N'lab_op') IS NULL CREATE USER lab_op FOR LOGIN lab_op;
GRANT SELECT ON OBJECT::dbo.backupset TO lab_op;
GO
USE erp;
IF SCHEMA_ID(N'lab') IS NULL EXEC (N'CREATE SCHEMA lab');
IF OBJECT_ID(N'lab.bulk_in') IS NULL CREATE TABLE lab.bulk_in (id int IDENTITY PRIMARY KEY, pad char(4000) NOT NULL);
IF USER_ID(N'lab_op') IS NULL CREATE USER lab_op FOR LOGIN lab_op;
IF IS_ROLEMEMBER(N'db_backupoperator', N'lab_op') = 1 ALTER ROLE db_backupoperator DROP MEMBER lab_op;  -- 옛 판의 백업 권한
GRANT INSERT, ALTER ON OBJECT::lab.bulk_in TO lab_op;  -- ALTER는 비우기(TRUNCATE)에 쓴다
GO
