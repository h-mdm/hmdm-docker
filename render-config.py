#!/usr/bin/env python3
"""Render the native installer templates with XML and SQL-safe values."""
import os
import re
from pathlib import Path
from xml.etree import ElementTree
from xml.sax.saxutils import escape

base = Path('/usr/local/tomcat/work')
templates = Path('/opt/hmdm/templates')
get = os.environ.get
protocol = get('PROTOCOL', 'http')
host = get('BASE_DOMAIN', 'localhost:8080')
if protocol not in ('http', 'https') or not re.fullmatch(r'[A-Za-z0-9.\-:\[\]]+', host):
    raise SystemExit('Invalid PROTOCOL or BASE_DOMAIN')
if get('CLIENT_VERSION', '6.40') != '6.40' or get('HMDM_VARIANT', 'os') != 'os':
    raise SystemExit('This image contains only the verified 6.40 community APK')

def xml(s):
    return escape(s, {'"': '&quot;', "'": '&apos;', '\t': '&#9;', '\n': '&#10;', '\r': '&#13;'})

def render(template, values):
    pattern = '|'.join(f'_{key}_' for key in values)
    return re.sub(pattern, lambda match: values[match.group()[1:-1]], template)

values = {
    'SQL_HOST': get('SQL_HOST', 'localhost'), 'SQL_PORT': get('SQL_PORT', '5432'),
    'SQL_BASE': get('SQL_BASE', 'hmdm'), 'SQL_USER': get('SQL_USER', 'hmdm'),
    'SQL_PASS': get('SQL_PASS', ''), 'BASE_DIRECTORY': str(base), 'PROTOCOL': protocol,
    'BASE_HOST': host, 'BASE_PATH': '',
    'INSTALL_FLAG': str(base / 'initialization.signal'), 'SMTP_HOST': get('SMTP_HOST', ''),
    'SMTP_PORT': get('SMTP_PORT', ''), 'SMTP_SSL': get('SMTP_SSL', '0'),
    'SMTP_STARTTLS': get('SMTP_STARTTLS', '0'), 'SMTP_USERNAME': get('SMTP_USERNAME', ''),
    'SMTP_PASSWORD': get('SMTP_PASSWORD', ''), 'SMTP_FROM': get('SMTP_FROM', ''),
}
context = (templates / 'conf/context_template.xml').read_text()
values.update(SHARED_SECRET=os.environ['SHARED_SECRET'],
              MQTT_SERVER_URI=get('MQTT_SERVER_URI', ''), MQTT_EXTERNAL=get('MQTT_EXTERNAL', '0'))
for key, value in values.items():
    if '${' in value:
        raise SystemExit(f'{key} contains a Tomcat property expression')
context = render(context, {k: xml(v) for k, v in values.items()})
Path('/usr/local/tomcat/conf/Catalina/localhost/ROOT.xml').write_text(context)
log = (templates / 'conf/log4j_template.xml').read_text().replace('_BASE_DIRECTORY_', xml(str(base)))
(base / 'log4j-hmdm.xml').write_text(log)
lang = get('INSTALL_LANGUAGE', 'en')
if lang not in ('en', 'ru'):
    raise SystemExit('INSTALL_LANGUAGE must be en or ru')
sql = (templates / f'sql/hmdm_init.{lang}.sql').read_text()
sql = render(sql, {'ADMIN_EMAIL': get('ADMIN_EMAIL', '').replace("'", "''"), 'HMDM_BASE': str(base),
                   'HMDM_VERSION': '6.40', 'HMDM_APK': 'hmdm-6.40-os.apk'})
sql = sql.replace('https://h-mdm.com/files/', protocol + '://' + host + '/files/')
if not values['MQTT_SERVER_URI']:
    sql = sql.replace("'mqttAlarm'", "'polling'")
(base / 'init.sql').write_text(sql)

server = ElementTree.parse('/opt/hmdm/server.xml')
server.getroot().set('port', '-1')
services = server.findall('Service')
tls_enabled = get('TLS_ENABLED', 'false')
if tls_enabled == 'true':
    connector = ElementTree.SubElement(services[0], 'Connector', {
        'port': '8443',
        'protocol': 'org.apache.coyote.http11.Http11NioProtocol',
        'SSLEnabled': 'true',
    })
    ssl_host = ElementTree.SubElement(connector, 'SSLHostConfig')
    ElementTree.SubElement(ssl_host, 'Certificate', {
        'certificateKeystoreFile': '/usr/local/tomcat/ssl/hmdm.p12',
        'certificateKeystorePassword': os.environ['HMDM_TLS_KEYSTORE_PASSWORD'],
        'certificateKeystoreType': 'PKCS12',
    })
elif tls_enabled != 'false':
    raise SystemExit('TLS_ENABLED must be true or false')
for service in services:
    for connector in service.findall('Connector'):
        connector.set('bindOnInit', 'false')
server_config = Path('/usr/local/tomcat/conf/server.xml')
server.write(server_config, encoding='utf-8')
server_config.chmod(0o600)

# The initial schema and seed are installed with the HTTP connectors disabled.
for service in services:
    for connector in service.findall('Connector'):
        service.remove(connector)
server.write(base / 'server-bootstrap.xml', encoding='utf-8')
