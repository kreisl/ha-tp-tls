"""Constants for the Triple Solar TLS integration."""

from datetime import timedelta

DOMAIN = "triplesolar_tls"
CONF_HOSTNAME = "hostname"
CONF_PORT = "port"
CONF_CA = "root_ca_pem"
CONF_CERT = "client_cert_pem"
CONF_KEY = "client_key_pem"
POLL_INTERVAL = timedelta(seconds=10)
CONF_MAX_GAP = "max_gap"
