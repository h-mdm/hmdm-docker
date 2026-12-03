FROM docker.io/library/tomcat:10.1-jdk17-temurin-jammy@sha256:26c744fd4e97a0f3474fa142e84764f2097a1e7b4cbadf7c0466c3e004613ade AS base
RUN sed -Ei 's@^deb https?://[^/]+/(ubuntu(-ports)?)/? @deb [check-valid-until=no] https://snapshot.ubuntu.com/\1/20261203T000000Z/ @' /etc/apt/sources.list \
    && grep -q '^deb .*https://snapshot.ubuntu.com/' /etc/apt/sources.list \
    && ! grep -E '^deb ' /etc/apt/sources.list | grep -qv ' https://snapshot.ubuntu.com/' \
    && echo 'Dir::Etc::sourceparts "-";' > /etc/apt/apt.conf.d/99hmdm-snapshot

FROM base AS artifacts
RUN apt-get update && apt-get install -y --no-install-recommends curl unzip ca-certificates && rm -rf /var/lib/apt/lists/*
WORKDIR /artifacts
COPY artifacts.sha256 .
RUN set -eux; while read -r hash file; do curl -fsSL --retry 3 "https://h-mdm.com/files/$file" -o "$file"; echo "$hash  $file" | sha256sum -c -; done < artifacts.sha256; \
    unzip -q hmdm-7.05-install-ubuntu.zip 'hmdm-install/lib/*' 'hmdm-install/hmdm-7.05.2-os.war'

FROM base
RUN apt-get update && apt-get install -y --no-install-recommends aapt postgresql-client python3 openssl ca-certificates && rm -rf /var/lib/apt/lists/* \
    && groupadd -g 10001 hmdm && useradd -u 10001 -g 10001 -M -s /usr/sbin/nologin hmdm \
    && rm -rf webapps/* && mkdir -p conf/Catalina/localhost work/files work/plugins work/cache work/logs ssl /opt/hmdm/apks \
    && cp conf/server.xml /opt/hmdm/server.xml \
    && chown -R 10001:10001 webapps work temp logs conf/Catalina conf/server.xml ssl
COPY --from=artifacts /artifacts/hmdm-install/lib/ /usr/local/tomcat/lib/
COPY --from=artifacts /artifacts/hmdm-install/hmdm-7.05.2-os.war /usr/local/tomcat/webapps/ROOT.war
COPY --from=artifacts /artifacts/*.apk /opt/hmdm/apks/
COPY templates/ /opt/hmdm/templates/
COPY docker-entrypoint.sh render-config.py /opt/hmdm/
ENV SQL_HOST=localhost SQL_PORT=5432 SQL_BASE=hmdm SQL_USER=hmdm SQL_PASS= \
    INSTALL_LANGUAGE=en CLIENT_VERSION=6.40 HMDM_VARIANT=os PROTOCOL=http \
    BASE_DOMAIN=localhost:8080 MQTT_SERVER_URI= MQTT_EXTERNAL=0 TLS_ENABLED=false
USER 10001:10001
EXPOSE 8080
ENTRYPOINT ["/opt/hmdm/docker-entrypoint.sh"]
