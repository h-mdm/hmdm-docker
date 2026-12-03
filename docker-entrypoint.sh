#!/bin/sh
set -eu
trap 'exit 143' TERM
trap 'exit 130' INT
umask 077
TOMCAT_DIR=/usr/local/tomcat
BASE_DIR=$TOMCAT_DIR/work
: "${SHARED_SECRET:?Supply the Headwind shared secret}"
export CATALINA_OPTS="${CATALINA_OPTS:+$CATALINA_OPTS }-Djava.security.egd=file:/dev/./urandom"
for dir in files plugins cache logs; do mkdir -p "$BASE_DIR/$dir"; done
mkdir -p "$BASE_DIR/emails"
cp -R /opt/hmdm/templates/emails/. "$BASE_DIR/emails/"
if [ "${TLS_ENABLED:-false}" = true ]; then
    : "${HTTPS_CERT_PATH:?HTTPS_CERT_PATH is required when TLS is enabled}"
    HMDM_TLS_KEYSTORE_PASSWORD=$(openssl rand -hex 24)
    export HMDM_TLS_KEYSTORE_PASSWORD
    openssl pkcs12 -export -out "$TOMCAT_DIR/ssl/hmdm.p12" \
        -inkey "$HTTPS_CERT_PATH/${HTTPS_PRIVKEY:-privkey.pem}" \
        -in "$HTTPS_CERT_PATH/${HTTPS_CERT:-cert.pem}" \
        -certfile "$HTTPS_CERT_PATH/${HTTPS_FULLCHAIN:-fullchain.pem}" \
        -passout env:HMDM_TLS_KEYSTORE_PASSWORD
fi
python3 /opt/hmdm/render-config.py
unset HMDM_TLS_KEYSTORE_PASSWORD
for src in /opt/hmdm/apks/*.apk; do
    dest="$BASE_DIR/files/${src##*/}"
    if [ ! -e "$dest" ]; then
        tmp=$(mktemp "$BASE_DIR/files/.apk.XXXXXX")
        cp "$src" "$tmp"
        mv -n "$tmp" "$dest"
        rm -f "$tmp"
    fi
done
export PGCONNECT_TIMEOUT=3 PGPASSWORD="$SQL_PASS" PGHOST="$SQL_HOST" PGPORT="$SQL_PORT" PGDATABASE="$SQL_BASE" PGUSER="$SQL_USER"
db_timeout=${DB_WAIT_TIMEOUT_SECONDS:-120}
init_timeout=${INIT_TIMEOUT_SECONDS:-180}
for timeout in "$db_timeout" "$init_timeout"; do
    case "$timeout" in
        0*|*[!0-9]*) echo 'Startup timeouts must be positive decimal seconds' >&2; exit 1 ;;
    esac
done
deadline=$(($(date +%s) + db_timeout))
until psql -X -w -v ON_ERROR_STOP=1 -c 'SELECT 1' >/dev/null 2>&1; do
    if [ "$(date +%s)" -ge "$deadline" ]; then
        echo 'PostgreSQL connection timed out. Check its address and credentials.' >&2
        exit 1
    fi
    echo 'Waiting for PostgreSQL...'
    sleep 5
done
# Existing installations, including restored v5 databases, are never seeded again.
seed_state=$(psql -XAt -v ON_ERROR_STOP=1 -c "SELECT CASE WHEN to_regclass('public.settings') IS NULL THEN 'missing' ELSE 'present' END")
if [ "$seed_state" = present ]; then
    seed_state=$(psql -XAt -v ON_ERROR_STOP=1 -c "SELECT CASE WHEN EXISTS (SELECT 1 FROM settings) THEN 'seeded' ELSE 'missing' END")
fi
if [ "$seed_state" = missing ]; then
    rm -f "$BASE_DIR/initialization.signal"
    catalina.sh run -config "$BASE_DIR/server-bootstrap.xml" & app_pid=$!
    trap 'kill "$app_pid" 2>/dev/null || true; wait "$app_pid" 2>/dev/null || true' EXIT
    elapsed=0
    while [ ! -s "$BASE_DIR/initialization.signal" ]; do
        kill -0 "$app_pid" 2>/dev/null || { echo 'Tomcat exited during initialization' >&2; exit 1; }
        [ "$elapsed" -lt "$init_timeout" ] || { echo 'Timed out waiting for application initialization' >&2; exit 1; }
        sleep 1; elapsed=$((elapsed + 1))
    done
    [ "$(cat "$BASE_DIR/initialization.signal")" = OK ] || { echo 'Application initialization failed' >&2; exit 1; }
    kill "$app_pid"; wait "$app_pid" || true
    trap - EXIT
    # Serialize the emptiness check with the seed transaction. Refuse ambiguous data.
    psql -X -v ON_ERROR_STOP=1 <<'SQL'
BEGIN;
SET LOCAL standard_conforming_strings=on;
SET LOCAL search_path=public,pg_catalog;
SELECT pg_advisory_xact_lock(6840620752);
DO $$ BEGIN
 IF EXISTS (SELECT 1 FROM settings) THEN RETURN; END IF;
 IF EXISTS (SELECT 1 FROM applications) OR EXISTS (SELECT 1 FROM applicationversions)
    OR EXISTS (SELECT 1 FROM devices)
    OR (SELECT count(*) FROM configurations) <> 1
    OR NOT EXISTS (SELECT 1 FROM configurations WHERE id=1 AND customerid=1
                   AND name='По умолчанию' AND description='Базовая конфигурация для всех устройств')
    OR (SELECT count(*) FROM users) <> 1 OR NOT EXISTS (SELECT 1 FROM users WHERE id=1 AND login='admin')
    OR (SELECT count(*) FROM customers) <> 1 THEN
   RAISE EXCEPTION 'Database is not an empty Liquibase installation; refusing automatic seed';
 END IF;
END $$;
SELECT NOT EXISTS (SELECT 1 FROM settings) AS needs_seed \gset
\if :needs_seed
\i /usr/local/tomcat/work/init.sql
\endif
COMMIT;
SQL
fi
exec catalina.sh run
