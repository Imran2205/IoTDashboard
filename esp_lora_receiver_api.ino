#include <SPI.h>
#include <Wire.h>
#include <memory>
#include <FS.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include <SX126XLT.h>
#include <time.h>

#if defined(ESP8266)
#include <ESP8266WiFi.h>
#include <ESP8266HTTPClient.h>
#include <WiFiClientSecureBearSSL.h>
#include <LittleFS.h>
#else
#include <WiFi.h>
#include <HTTPClient.h>
#include <WiFiClientSecure.h>
#include <LittleFS.h>
#endif

SX126XLT LT;

// =======================
// WiFi + API settings
// =======================
const char* WIFI_SSID = "ERROR";
const char* WIFI_PASSWORD = "i19972204m";
// const char* API_URL = "http://172.17.82.93:8000/api/telemetry/ingest/";
const char* API_URL = "https://iot.machronics.com/api/telemetry/ingest/";
const char* COMPANY_NAME = "Fakir Apparels Ltd";
const char* COMPANY_URL_CODE = "fakir-q7k3p94x";
const char* COMPANY_LICENSE_CODE = "QXYY146DSGHNM9664GSDBAQXCZPEA573DD#8*FX";
const char* NTP_SERVER_1 = "pool.ntp.org";
const char* NTP_SERVER_2 = "time.nist.gov";

const char* QUEUE_FILE = "/telemetry_queue.jsonl";
const char* QUEUE_TEMP_FILE = "/telemetry_queue.tmp";
const size_t MAX_QUEUE_BYTES = 512 * 1024;
const bool CLEAR_TELEMETRY_QUEUE_ON_BOOT = false;

// =======================
// OLED Display
// =======================
#define SCREEN_WIDTH 128
#define SCREEN_HEIGHT 32
#define OLED_RESET -1
#define SCREEN_ADDRESS 0x3C

#define I2C_SDA D6
#define I2C_SCL D7

Adafruit_SSD1306 display(SCREEN_WIDTH, SCREEN_HEIGHT, &Wire, OLED_RESET);

// =======================
// LoRa Device pins - receiver board side
// =======================
#define NSS D4
#define NRESET D2
#define DIO1 D1
#define RFBUSY D3
#define LORA_DEVICE DEVICE_SX1262

// =======================
// SPI pins
// =======================
#define SCK D8
#define MISO D9
#define MOSI D10

// =======================
// LoRa settings
// Must match transmitter
// =======================
const uint32_t Frequency = 915000000;
const uint32_t Offset = 0;

const uint8_t SpreadingFactor = LORA_SF8;
const uint8_t Bandwidth = LORA_BW_125;
const uint8_t CodeRate = LORA_CR_4_5;
const uint8_t Optimisation = LDRO_AUTO;

const int8_t TXpower = 22;

// =======================
// Device code list
// Append new transmitter codes here later.
// =======================
const char* DEVICE_CODES[] = {
  "1001",
  "1002",
  "1003",
  "1004"
};

// Keep this aligned with DEVICE_CODES. These are server machine names,
// not LoRa communication IDs.
const char* DEVICE_NAMES[] = {
  "M01",
  "M02",
  "M03",
  "M04"
};

const int DEVICE_COUNT = sizeof(DEVICE_CODES) / sizeof(DEVICE_CODES[0]);
String LAST_DEVICE_NAMES[DEVICE_COUNT];

// =======================
// Timing
// =======================
const int CALL_REPEAT_COUNT = 5;
const unsigned long CALL_REPEAT_INTERVAL_MS = 200;
const unsigned long RESPONSE_TIMEOUT_MS = 5000;
const unsigned long AFTER_VALID_RESPONSE_GUARD_MS = 2200;
const unsigned long AFTER_NO_RESPONSE_GUARD_MS = 300;

// =======================
// RX buffer
// =======================
#define RXBUFFER_SIZE 80
uint8_t RXBUFFER[RXBUFFER_SIZE];

uint32_t packetsReceived = 0;
uint32_t errors = 0;

String jsonEscape(String value);
String companyCredentialsJson();
String ensureCompanyCredentials(String payload);

// =======================
// Display helpers
// =======================
void showStatus(const char* line1, const char* line2 = "")
{
  display.clearDisplay();
  display.setTextColor(SSD1306_WHITE);

  display.setTextSize(1);
  display.setCursor(0, 0);
  display.println(line1);

  display.setCursor(0, 14);
  display.println(line2);

  display.display();
}


void showReceivedData(String code, String name, String rpm, String temp, int8_t rssi)
{
  display.clearDisplay();
  display.setTextColor(SSD1306_WHITE);

  display.setTextSize(1);
  display.setCursor(0, 0);
  display.print("ID:");
  display.print(code);
  display.print(" RSSI:");
  display.print(rssi);

  display.setTextSize(1);
  display.setCursor(0, 12);
  display.print("Name: ");
  display.print(name);

  display.setTextSize(1);
  display.setCursor(0, 24);
  display.print("RPM: ");
  display.print(rpm);

  display.print("  Temp: ");
  display.print(temp);
  display.print(" C");

  display.display();
}


void connectWiFi()
{
  if (WiFi.status() == WL_CONNECTED) {
    return;
  }

  Serial.print(F("Connecting WiFi: "));
  Serial.println(WIFI_SSID);
  showStatus("Connecting WiFi");

  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

  unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 20000) {
    delay(500);
    Serial.print(".");
  }
  Serial.println();

  if (WiFi.status() == WL_CONNECTED) {
    Serial.print(F("WiFi connected. IP: "));
    Serial.println(WiFi.localIP());
    showStatus("WiFi connected", WiFi.localIP().toString().c_str());
  } else {
    Serial.println(F("WiFi connect failed"));
    showStatus("WiFi failed");
  }
}


void initStorage()
{
#if defined(ESP8266)
  bool ok = LittleFS.begin();
#else
  bool ok = LittleFS.begin(true);
#endif

  if (ok) {
    Serial.println(F("LittleFS ready"));
    if (CLEAR_TELEMETRY_QUEUE_ON_BOOT) {
      LittleFS.remove(QUEUE_FILE);
      LittleFS.remove(QUEUE_TEMP_FILE);
      Serial.println(F("Telemetry queue cleared"));
    }
  } else {
    Serial.println(F("LittleFS failed"));
  }
}


bool hasValidTime()
{
  time_t now = time(nullptr);
  return now > 1700000000;
}


void syncDeviceTime()
{
  if (WiFi.status() != WL_CONNECTED || hasValidTime()) {
    return;
  }

  Serial.println(F("Syncing time with NTP..."));
  configTime(0, 0, NTP_SERVER_1, NTP_SERVER_2);

  unsigned long start = millis();
  while (!hasValidTime() && millis() - start < 10000) {
    delay(250);
  }

  if (hasValidTime()) {
    Serial.print(F("Time synced. Epoch: "));
    Serial.println((long)time(nullptr));
  } else {
    Serial.println(F("Time sync failed; payload will omit device timestamp"));
  }
}


String currentTimestampJson()
{
  if (!hasValidTime()) {
    return "";
  }

  return "\"device_timestamp\":" + String((long)time(nullptr)) + ",";
}


String companyCredentialsJson()
{
  String credentials = "";
  credentials += "\"company_name\":\"" + jsonEscape(String(COMPANY_NAME)) + "\",";
  credentials += "\"company_url_code\":\"" + jsonEscape(String(COMPANY_URL_CODE)) + "\",";
  credentials += "\"license_code\":\"" + jsonEscape(String(COMPANY_LICENSE_CODE)) + "\",";
  return credentials;
}


String ensureCompanyCredentials(String payload)
{
  int start = payload.indexOf('{');
  int end = payload.lastIndexOf('}');
  if (start < 0 || end <= start) {
    return payload;
  }

  String body = payload.substring(start + 1, end);
  int machineIndex = body.indexOf("\"machine_id\"");
  if (machineIndex >= 0) {
    body = body.substring(machineIndex);
  }

  return "{" + companyCredentialsJson() + body + "}";
}


String jsonEscape(String value)
{
  value.replace("\\", "\\\\");
  value.replace("\"", "\\\"");
  value.replace("\n", "\\n");
  value.replace("\r", "\\r");
  return value;
}


bool postJsonPayload(String payload)
{
  payload = ensureCompanyCredentials(payload);

  connectWiFi();
  syncDeviceTime();

  if (WiFi.status() != WL_CONNECTED) {
    Serial.println(F("POST skipped: WiFi not connected"));
    return false;
  }

  Serial.print(F("POST telemetry: "));
  Serial.println(payload);

  HTTPClient http;
  bool isHttps = String(API_URL).startsWith("https://");

#if defined(ESP8266)
  WiFiClient plainClient;
  std::unique_ptr<BearSSL::WiFiClientSecure> secureClient(new BearSSL::WiFiClientSecure);
  if (isHttps) {
    secureClient->setInsecure();
    if (!http.begin(*secureClient, API_URL)) {
      Serial.println(F("HTTPS begin failed"));
      return false;
    }
  } else {
    if (!http.begin(plainClient, API_URL)) {
      Serial.println(F("HTTP begin failed"));
      return false;
    }
  }
#else
  WiFiClient plainClient;
  WiFiClientSecure secureClient;
  if (isHttps) {
    secureClient.setInsecure();
    if (!http.begin(secureClient, API_URL)) {
      Serial.println(F("HTTPS begin failed"));
      return false;
    }
  } else {
    if (!http.begin(plainClient, API_URL)) {
      Serial.println(F("HTTP begin failed"));
      return false;
    }
  }
#endif

  http.addHeader("Content-Type", "application/json");
  http.addHeader("ngrok-skip-browser-warning", "true");

  int statusCode = http.POST(payload);
  String response = http.getString();

  Serial.print(F("API status: "));
  Serial.println(statusCode);
  Serial.print(F("API response: "));
  Serial.println(response);

  http.end();

  return statusCode >= 200 && statusCode < 300;
}


String buildTelemetryPayload(String machineId, String rpm, String temp, String code, int8_t rssi, int8_t snr, bool online)
{
  int rpmValue = rpm.toInt();
  bool stopped = false;

  String payload = "{";
  payload += currentTimestampJson();
  payload += "\"machine_id\":\"" + jsonEscape(machineId) + "\",";
  payload += "\"rpm\":" + String(rpmValue) + ",";
  payload += "\"online\":";
  payload += online ? "true" : "false";
  payload += ",";
  payload += "\"stopped\":";
  payload += stopped ? "true" : "false";
  payload += ",";
  payload += "\"extra_data\":{";
  if (temp.length() > 0) {
    payload += "\"temp\":" + String(temp.toFloat(), 2) + ",";
  }
  payload += "\"device_code\":\"" + jsonEscape(code) + "\",";
  payload += "\"rssi\":" + String(rssi) + ",";
  payload += "\"snr\":" + String(snr) + ",";
  payload += "\"event\":\"";
  payload += online ? "data_received" : "lora_timeout";
  payload += "\"";
  payload += "}}";

  return payload;
}


void queuePayload(String payload)
{
  if (LittleFS.exists(QUEUE_FILE)) {
    File existing = LittleFS.open(QUEUE_FILE, "r");
    if (existing && existing.size() > MAX_QUEUE_BYTES) {
      existing.close();
      Serial.println(F("Queue full; dropping oldest queued payloads"));
      LittleFS.remove(QUEUE_FILE);
    } else if (existing) {
      existing.close();
    }
  }

  File file = LittleFS.open(QUEUE_FILE, "a");
  if (!file) {
    Serial.println(F("Queue open failed"));
    return;
  }

  file.println(payload);
  file.close();
  Serial.println(F("Payload queued to flash"));
}


bool sendOrQueuePayload(String payload)
{
  if (postJsonPayload(payload)) {
    return true;
  }

  queuePayload(payload);
  return false;
}


bool postTelemetry(String machineId, String rpm, String temp, String code, int8_t rssi, int8_t snr, bool online)
{
  if (!hasValidTime()) {
    connectWiFi();
    syncDeviceTime();
  }

  String payload = buildTelemetryPayload(machineId, rpm, temp, code, rssi, snr, online);
  return sendOrQueuePayload(payload);
}


String machineNameForCode(const char* code)
{
  for (int i = 0; i < DEVICE_COUNT; i++) {
    if (String(DEVICE_CODES[i]) == String(code)) {
      return LAST_DEVICE_NAMES[i];
    }
  }

  return "";
}


void rememberMachineName(const char* code, String machineName)
{
  for (int i = 0; i < DEVICE_COUNT; i++) {
    if (String(DEVICE_CODES[i]) == String(code)) {
      LAST_DEVICE_NAMES[i] = machineName;
      return;
    }
  }
}


bool postOfflineTelemetry(const char* code)
{
  String machineId = machineNameForCode(code);
  machineId.trim();
  if (machineId.length() == 0) {
    Serial.print(F("Offline POST skipped; machine name missing for code "));
    Serial.println(code);
    return false;
  }

  return postTelemetry(machineId, "0", "", String(code), 0, 0, false);
}


void flushTelemetryQueue()
{
  if (!LittleFS.exists(QUEUE_FILE)) {
    return;
  }

  connectWiFi();
  syncDeviceTime();

  if (WiFi.status() != WL_CONNECTED) {
    return;
  }

  File input = LittleFS.open(QUEUE_FILE, "r");
  if (!input) {
    Serial.println(F("Queue read failed"));
    return;
  }

  File output = LittleFS.open(QUEUE_TEMP_FILE, "w");
  if (!output) {
    input.close();
    Serial.println(F("Queue temp write failed"));
    return;
  }

  int sent = 0;
  int kept = 0;

  while (input.available()) {
    String line = input.readStringUntil('\n');
    line.trim();
    if (line.length() == 0) {
      continue;
    }

    if (postJsonPayload(line)) {
      sent++;
      delay(50);
    } else {
      output.println(line);
      kept++;
    }
  }

  input.close();
  output.close();

  LittleFS.remove(QUEUE_FILE);
  if (kept > 0) {
    LittleFS.rename(QUEUE_TEMP_FILE, QUEUE_FILE);
  } else {
    LittleFS.remove(QUEUE_TEMP_FILE);
  }

  Serial.print(F("Queue flush sent="));
  Serial.print(sent);
  Serial.print(F(" kept="));
  Serial.println(kept);
}


// =======================
// Send call packet
// Format:
// C,1001
// =======================
void sendCallPacket(const char* code)
{
  String payload = "C,";
  payload += code;

  uint8_t buff[32];

  int len = payload.length();
  if (len >= sizeof(buff)) {
    len = sizeof(buff) - 1;
  }

  payload.getBytes(buff, sizeof(buff));

  Serial.print(F("CALL TX: "));
  Serial.println(payload);

  LT.transmit(buff, len, 10000, TXpower, WAIT_TX);
}


void callDevice(const char* code)
{
  String msg = "Calling ";
  msg += code;
  showStatus("Polling device", msg.c_str());

  for (int i = 0; i < CALL_REPEAT_COUNT; i++)
  {
    sendCallPacket(code);
    delay(CALL_REPEAT_INTERVAL_MS);
  }
}


String receivedBufferToString(uint8_t length)
{
  char text[RXBUFFER_SIZE + 1];

  if (length >= RXBUFFER_SIZE) {
    length = RXBUFFER_SIZE - 1;
  }

  memcpy(text, RXBUFFER, length);
  text[length] = '\0';

  return String(text);
}


// =======================
// Parse data
// Expected:
// D,1001,Machine-A,123,29.5
// =======================
bool parseDataPacket(String msg, const char* expectedCode, String &code, String &name, String &rpm, String &temp)
{
  msg.trim();

  if (!msg.startsWith("D,")) {
    return false;
  }

  int comma1 = msg.indexOf(',');
  int comma2 = msg.indexOf(',', comma1 + 1);
  int comma3 = msg.indexOf(',', comma2 + 1);
  int comma4 = msg.indexOf(',', comma3 + 1);

  if (comma1 < 0 || comma2 < 0 || comma3 < 0 || comma4 < 0) {
    return false;
  }

  code = msg.substring(comma1 + 1, comma2);
  name = msg.substring(comma2 + 1, comma3);
  rpm = msg.substring(comma3 + 1, comma4);
  temp = msg.substring(comma4 + 1);

  if (code != String(expectedCode)) {
    return false;
  }

  return true;
}


bool waitForDeviceResponse(const char* code)
{
  unsigned long startTime = millis();

  while (millis() - startTime < RESPONSE_TIMEOUT_MS)
  {
    unsigned long remaining = RESPONSE_TIMEOUT_MS - (millis() - startTime);

    unsigned long rxTimeout = remaining;
    if (rxTimeout > 1000) {
      rxTimeout = 1000;
    }

    uint8_t packetLength = LT.receive(RXBUFFER, RXBUFFER_SIZE, rxTimeout, WAIT_RX);

    if (packetLength > 0)
    {
      int8_t rssi = LT.readPacketRSSI();
      int8_t snr = LT.readPacketSNR();

      String msg = receivedBufferToString(packetLength);

      Serial.print(F("RX: "));
      Serial.print(msg);
      Serial.print(F(" RSSI: "));
      Serial.print(rssi);
      Serial.print(F(" SNR: "));
      Serial.println(snr);

      String rxCode, device_name, rpm, temp;

      if (parseDataPacket(msg, code, rxCode, device_name, rpm, temp))
      {
        packetsReceived++;

        Serial.print(F("VALID DATA from "));
        Serial.print(rxCode);
        Serial.print(F(" Device name: "));
        Serial.print(device_name);
        Serial.print(F(" RPM="));
        Serial.print(rpm);
        Serial.print(F(" TEMP="));
        Serial.println(temp);

        showReceivedData(rxCode, device_name, rpm, temp, rssi);
        rememberMachineName(code, device_name);
        postTelemetry(device_name, rpm, temp, rxCode, rssi, snr, true);

        return true;
      }
      else
      {
        Serial.println(F("Packet ignored: wrong format or wrong code"));
      }
    }
  }

  return false;
}


void loop()
{
  for (int i = 0; i < DEVICE_COUNT; i++)
  {
    const char* code = DEVICE_CODES[i];

    flushTelemetryQueue();

    Serial.println();
    Serial.print(F("========== Polling device "));
    Serial.print(code);
    Serial.println(F(" =========="));

    callDevice(code);

    bool gotData = waitForDeviceResponse(code);

    if (gotData)
    {
      Serial.println(F("Got valid data. Guard wait before next device..."));
      delay(AFTER_VALID_RESPONSE_GUARD_MS);
    }
    else
    {
      Serial.print(F("No response from "));
      Serial.println(code);

      String msg = "No response ";
      msg += code;
      showStatus("Timeout", msg.c_str());
      postOfflineTelemetry(code);

      delay(AFTER_NO_RESPONSE_GUARD_MS);
    }
  }
}


void setup()
{
  Serial.begin(9600);
  delay(1000);

  Serial.println();
  Serial.println(F("Polled LoRa Receiver Starting"));
  Serial.println();

  for (int i = 0; i < DEVICE_COUNT; i++) {
    LAST_DEVICE_NAMES[i] = String(DEVICE_NAMES[i]);
  }

  Wire.begin(I2C_SDA, I2C_SCL);

  if (!display.begin(SSD1306_SWITCHCAPVCC, SCREEN_ADDRESS))
  {
    Serial.println(F("SSD1306 allocation failed"));
    while (1);
  }

  initStorage();
  connectWiFi();
  syncDeviceTime();
  flushTelemetryQueue();
  showStatus("Starting LoRa...");

  SPI.begin(SCK, MISO, MOSI);

  if (LT.begin(NSS, NRESET, RFBUSY, DIO1, LORA_DEVICE))
  {
    Serial.println(F("LoRa device found"));
    showStatus("LoRa found");
    delay(1000);
  }
  else
  {
    Serial.println(F("No LoRa device responding"));
    showStatus("LoRa failed");
    while (1);
  }

  LT.setRegulatorMode(USE_DCDC);
  LT.setPaConfig(0x04, PAAUTO, LORA_DEVICE);

  LT.setupLoRa(
    Frequency,
    Offset,
    SpreadingFactor,
    Bandwidth,
    CodeRate,
    Optimisation
  );

  Serial.print(F("Receiver ready. Device count: "));
  Serial.println(DEVICE_COUNT);

  showStatus("Receiver ready");
}
