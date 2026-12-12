-- 복구 시험 인스턴스에 백업 인증서를 들여온다(plantbackup cert-import와 같은 SQL). 이미 있으면 건너뛴다. restore_rt에 쓸 권한을 준다.
SET NOCOUNT ON;
USE master;
IF NOT EXISTS (SELECT 1 FROM sys.certificates WHERE name = N'plant_backup_cert')
    CREATE CERTIFICATE plant_backup_cert FROM FILE = N'/var/opt/mssql/certxfer/plant_backup_cert.cer'
        WITH PRIVATE KEY (FILE = N'/var/opt/mssql/certxfer/plant_backup_cert.pvk', DECRYPTION BY PASSWORD = N'$(CERT_KEY_PASSWORD)');
GRANT VIEW DEFINITION ON CERTIFICATE::plant_backup_cert TO restore_rt;
GO
