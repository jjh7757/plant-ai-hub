-- 실습용 원격 접속 계정(시연 서버에만). Guacamole의 표 가운데 조치 서버가 쓰는 칸만 같은 이름으로 둔다(ops/responder devices.py의 RemoteAccounts).
-- 비밀번호는 없다. 이 DB로 로그인하는 프로그램도 없고, 컨테이너가 다시 뜨면 처음 상태로 돌아간다.
CREATE TABLE guacamole_entity (entity_id serial PRIMARY KEY, name varchar(128) NOT NULL, type varchar(16) NOT NULL DEFAULT 'USER', UNIQUE (type, name));
CREATE TABLE guacamole_user (user_id serial PRIMARY KEY, entity_id integer NOT NULL UNIQUE REFERENCES guacamole_entity, disabled boolean NOT NULL DEFAULT false);
CREATE TABLE guacamole_connection_history (history_id serial PRIMARY KEY, username varchar(128) NOT NULL, remote_host varchar(256), start_date timestamptz NOT NULL, end_date timestamptz);
INSERT INTO guacamole_entity (name) VALUES ('ext01'), ('ext02'), ('choi.mj'), ('kim.ys');
INSERT INTO guacamole_user (entity_id) SELECT entity_id FROM guacamole_entity;
