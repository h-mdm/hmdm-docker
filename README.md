# Headwind MDM 7 container

This branch of [hmdm-docker](https://github.com/h-mdm/hmdm-docker) packages
Headwind MDM Community 7.05.2 with Android launcher 6.40. It runs Tomcat 10.1
and Java 17 as UID/GID `10001`. The [7.05.2 native installer](https://h-mdm.com/download/)
uses Tomcat 11 and supplies a WAR plus a separate set of shared JARs. This image
takes both from the same SHA-256-verified installer and installs the JARs under
Tomcat's `lib/`. The installer includes Guice 7.0.0, Jackson 2.19.2, Jersey
3.1.11, PostgreSQL JDBC 42.7.7 and Liquibase 4.8.0 alongside its other runtime
dependencies. List all 106 JAR filenames and versions with
`unzip -Z1 hmdm-7.05-install-ubuntu.zip 'hmdm-install/lib/*.jar'`.
[artifacts.sha256](artifacts.sha256) pins the installer and the six APKs used
by the initialization SQL. The image uses a Tomcat base digest and the
Ubuntu package snapshot dated 2026-12-03. The public Git tags currently
end at v5.41.4 and the Jakarta development branch has different build
dependencies. The installer is the release artifact for this build.

The image bakes in the WAR. This removes the runtime WAR download and any
dependency on a previous WAR cache. The entrypoint regenerates the Tomcat
context and initialization SQL on each start and installs the APKs that are
missing from the files volume via atomic placement. An empty database gets
its schema from Liquibase. The entrypoint uses the native application startup
signal, then seeds the defaults in one SQL transaction and restarts Tomcat.
An initialized database retains its existing data and receives Liquibase
migrations on startup. Fresh configurations use long polling when MQTT is
disabled. Existing configurations retain their notification settings.
Tomcat treats `${...}` in context values as property expressions, so the
entrypoint rejects that sequence in values written to the context.

## Local smoke test

Use Docker Compose v2 with a disposable project and database. PostgreSQL 17
stays on the Compose network. The application is published on loopback.
Generate the fixture passwords locally.

```sh
export TEST_SQL_PASSWORD="$(openssl rand -hex 24)"
export TEST_SHARED_SECRET="$(openssl rand -hex 24)"
export TEST_ADMIN_PASSWORD="$(openssl rand -hex 24)Aa9!"
docker compose -p hmdm-v7-test up -d --build
python3 tests/check-api.py fresh
docker compose -p hmdm-v7-test exec -T app id
docker compose -p hmdm-v7-test restart app
python3 tests/check-api.py restart
```

The check logs in with the vendor's initial admin credentials, resets the
password through the API, verifies an authenticated session, and calls the
sync and long-polling endpoints for an enrolled fixture. It queues an app
settings notification and expects the poll to deliver it. Add
`--check-idle-poll` to verify the vendor's idle timeout, which returns HTTP
500 after about one minute. [Launcher 6.40](https://github.com/h-mdm/hmdm-android/blob/b57503762d64b56214919b1207d505870b727cf8/app/src/main/java/com/hmdm/launcher/service/PushLongPollingService.java)
handles that timeout and keeps polling. To override the published port, set `TEST_PORT` and pass
`--url http://127.0.0.1:<port>` to the script. Use
`docker compose -p hmdm-v7-test down` when done. Add `--volumes` only if you
intend to discard this project's fixture data.

## Runtime settings

| Variable | Meaning and default |
| --- | --- |
| `SQL_HOST`, `SQL_PORT`, `SQL_BASE`, `SQL_USER`, `SQL_PASS` | PostgreSQL endpoint and credentials. Host `localhost`, port `5432`, database and user `hmdm`. Supply the password from a secret. |
| `BASE_DOMAIN`, `PROTOCOL` | Public host with optional port, and `http` or `https`. Defaults to `http://localhost:8080`. Set `PROTOCOL=https` behind a TLS-terminating reverse proxy. |
| `ADMIN_EMAIL`, `INSTALL_LANGUAGE` | Seed admin email and initial data language. Set an email for deployment. Languages `en` (default) and `ru`. |
| `SHARED_SECRET` | Required Headwind request-signature secret. Preserve the existing value for an upgrade. |
| `HMDM_VARIANT`, `CLIENT_VERSION` | Accepts `os` and `6.40`, respectively. Update the image inputs when changing the bundled release. |
| `FORCE_RECONFIGURE` | Legacy compatibility. Context and SQL are regenerated on every start. |
| `MQTT_SERVER_URI`, `MQTT_EXTERNAL` | Empty URI disables MQTT. If enabled, set `MQTT_EXTERNAL=1` for an external broker. The default `0` selects the embedded broker when the URI is configured. |
| `DB_WAIT_TIMEOUT_SECONDS`, `INIT_TIMEOUT_SECONDS` | Wait for PostgreSQL (default `120`) and the native first-boot signal (default `180`). |
| `TLS_ENABLED`, `HTTPS_CERT_PATH` | Optional Tomcat TLS on 8443, disabled by default. When enabled, mount the certificate directory as readable by UID 10001. Override filenames with `HTTPS_CERT`, `HTTPS_FULLCHAIN`, `HTTPS_PRIVKEY` (defaults `cert.pem`, `fullchain.pem`, `privkey.pem`). Reverse-proxy deployments use HTTP 8080. |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_SSL`, `SMTP_STARTTLS`, `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM` | Optional native email settings. |

Mount durable storage at `/usr/local/tomcat/work/files`, `work/plugins` and
`work/cache` under that Tomcat home. Files and plugins hold application
data. The legacy cache mount remains compatible with existing layouts. The v7 entrypoint does not use it to cache the WAR. Give UID 10001
write access through the volume group. Tomcat writes ephemeral configuration,
logs, unpacked web content and temporary files to the container filesystem.

## Upgrade from 5.41.4

The upstream native `migrate.sh` stops Tomcat 9, installs Tomcat 11 and its
libraries, copies the legacy work directory and context, then deploys the
v7 WAR. The running application applies the Liquibase changes. For containers,
replace the image and reconstruct the context from environment variables.
Keep the same public URL, shared secret, PostgreSQL credentials, uploaded files
and compatible plugin data. Keep the legacy writer stopped until validation
passes. Preserve a matching, restorable database and files backup for rollback.
Roll back by restoring that pre-upgrade backup and running the matching v5 image.

For a local rehearsal, use
`headwindmdm/hmdm:0.1.9@sha256:3550b48408407fca8ce692017e8e1be7bbf3442629d33de4072eb73b6188325e`
with `HMDM_URL=https://h-mdm.com/files/hmdm-5.41.4-os.war` and launcher 6.40 on
PostgreSQL 17. The legacy WAR SHA-256 is
`dea940610d211309325858ae2158f9632d72e33f15bb9b57a11c0dd5e9949bff`.
Run `tests/check-api.py legacy --device migration-fixture` against it with a
locally generated `TEST_ADMIN_PASSWORD`. For the disposable fixture, set
configuration 1 to polling through the panel, or run
`UPDATE configurations SET pushoptions='polling' WHERE id=1;` in its database.
Stop the legacy application, take a
`pg_dump -Fc`, restore it into a fresh database using
`pg_restore --exit-on-error --no-owner --no-acl` as its owner, and start this
v7 image against the restored database. Mount the matching legacy files and
plugins with group write access. Run
`tests/check-api.py migrated --device migration-fixture` against v7 with the
same password. Compare the fixture, application counts and Liquibase history.

## Kubernetes Pod Security

Use this fragment in the Deployment's pod template. Port 8080 needs no
privileged bind capability. The image starts as UID/GID 10001, so the startup
script can use group-writable data volumes without root, a privileged init
container or ownership changes at startup.

```yaml
spec:
  automountServiceAccountToken: false
  securityContext:
    runAsNonRoot: true
    runAsUser: 10001
    runAsGroup: 10001
    fsGroup: 10001
    seccompProfile:
      type: RuntimeDefault
  containers:
    - name: hmdm
      securityContext:
        allowPrivilegeEscalation: false
        capabilities:
          drop: ["ALL"]
```

Dropping all capabilities removes elevated Linux operations from the process.
Disabling privilege escalation blocks acquisition of new privileges on exec.
`RuntimeDefault` applies the container runtime's syscall filter. The service
account token can stay unmounted because the panel uses PostgreSQL and has
no Kubernetes API dependency. `fsGroup` gives the application group access
to data volumes when the storage driver supports it. Verify ownership and
permissions on any existing subpaths before upgrading.

This is a starting point for the
[Kubernetes Restricted Pod Security Standard](https://kubernetes.io/docs/concepts/security/pod-security-standards/#restricted).
Validate the complete workload at admission, including all containers and
volumes. A read-only root filesystem is a separate hardening control. The
default setup needs writable `conf/`, `webapps/`, `work/`, `temp/` and
`logs/` under `/usr/local/tomcat`. For a read-only root filesystem, populate
writable volumes for `conf/` and `webapps/` from the image first, including
`ROOT.war`. Provide writable ephemeral volumes for `work/`, `temp/` and
`logs/`, and retain the three data mounts under `work/`. This layout was tested
locally with a fresh PostgreSQL 17 database and the API smoke test. If Tomcat
terminates TLS, it also needs to write the generated keystore under `ssl/`.

Behind an ingress with TLS termination, use `PROTOCOL=https` for the public
URL and route to HTTP port 8080. Remove the legacy `HMDM_URL` override and
pin the image digest. Allow more than 60 seconds for polling responses at the
reverse proxy and size the startup probe for migration. Rehearse the upgrade
with restored data and launcher 6.40 before rollout.
