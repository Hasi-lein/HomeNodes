#pragma once

// Copy to secrets.h and keep the local file and private key out of Git.
#define WIFI_SSID "your-wifi-ssid"
#define WIFI_PASSWORD "replace-with-your-wifi-password"

// This hostname must match the certificate's Subject Alternative Name.
#define CLIENT_ID "homenodes-ir-relay-env-01"
#define NTP_SERVER "pool.ntp.org"

#define ESP_API_USER "HomeNodes"
#define ESP_API_PASSWORD "replace-with-a-unique-api-password"

static const char ESP_SERVER_CERTIFICATE_PEM[] = R"PEM(
-----BEGIN CERTIFICATE-----
replace with this device's public server certificate
-----END CERTIFICATE-----
)PEM";

static const char ESP_SERVER_PRIVATE_KEY_PEM[] = R"PEM(
-----BEGIN PRIVATE KEY-----
replace with this device's private server key
-----END PRIVATE KEY-----
)PEM";
