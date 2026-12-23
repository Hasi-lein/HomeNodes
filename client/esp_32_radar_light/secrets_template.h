#pragma once

// Copy this file to secrets.h. Keep secrets.h and private keys out of Git.
#define WIFI_SSID "kaeschtle"
#define WIFI_PASSWORD "replace-with-your-wifi-password"

// Use only letters, digits, and hyphens; this is also the HTTPS certificate SAN.
#define CLIENT_ID "replace"
#define NTP_SERVER "192.168.178.1"

// Use a unique API password for this device.
#define ESP_API_USER "replace"
#define ESP_API_PASSWORD "replace"

// Generate a server certificate whose SAN contains <CLIENT_ID>.local.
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
