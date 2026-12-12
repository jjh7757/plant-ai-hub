-- 백업 인증서(plant_backup_cert, plant/db/init.sql이 운영 인스턴스 master에 만든다)를 복구 시험 인스턴스로 넘길 사본으로 내보낸다.
-- 시연 서버(plant/showcase)에서만 쓴다: 로컬의 `plantbackup cert-export`는 `docker exec`로 하는데, 시연 서버에는 docker 소켓을 컨테이너에 주지 않는다.
-- 개인키는 BACKUP_CERT_KEY_PASSWORD로 암호화된다. 사본은 mssql-rt-init이 들여온 직후 지운다(docker-compose.yml).
SET NOCOUNT ON;
USE master;
BACKUP CERTIFICATE plant_backup_cert TO FILE = N'/var/opt/mssql/certxfer/plant_backup_cert.cer'
    WITH PRIVATE KEY (FILE = N'/var/opt/mssql/certxfer/plant_backup_cert.pvk', ENCRYPTION BY PASSWORD = N'$(CERT_KEY_PASSWORD)');
GO
