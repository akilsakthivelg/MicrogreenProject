#include "esp_camera.h"
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <ArduinoJson.h>

// Keep firmware secrets and CA certificates in the ignored local header.
#include "camera_secrets.h"

// The backend's MQTT command and status topics must stay in sync with mqtt_client.py.
static const char* CAMERA_COMMAND_TOPIC = "microgreen/box1/camera/commands";
static const char* CAMERA_STATUS_TOPIC = "microgreen/box1/camera/status";
static const char* SERVER_PATH = "/camera/upload";
static const uint16_t SERVER_PORT = 443;
static const char* CAMERA_ID = "esp32-cam-1";

#define PWDN_GPIO_NUM     32
#define RESET_GPIO_NUM    -1
#define XCLK_GPIO_NUM      0
#define SIOD_GPIO_NUM     26
#define SIOC_GPIO_NUM     27
#define Y9_GPIO_NUM       35
#define Y8_GPIO_NUM       34
#define Y7_GPIO_NUM       39
#define Y6_GPIO_NUM       36
#define Y5_GPIO_NUM       21
#define Y4_GPIO_NUM       19
#define Y3_GPIO_NUM       18
#define Y2_GPIO_NUM        5
#define VSYNC_GPIO_NUM    25
#define HREF_GPIO_NUM     23
#define PCLK_GPIO_NUM     22

WiFiClientSecure mqttTlsClient;
WiFiClientSecure uploadTlsClient;
PubSubClient mqttClient(mqttTlsClient);
bool captureInProgress = false;

bool configurationReady() {
  return strcmp(WIFI_SSID, "REPLACE_WITH_WIFI_SSID") != 0 &&
         strcmp(WIFI_PASSWORD, "REPLACE_WITH_WIFI_PASSWORD") != 0 &&
         strcmp(MQTT_USERNAME, "REPLACE_WITH_MQTT_USERNAME") != 0 &&
         strcmp(MQTT_PASSWORD, "REPLACE_WITH_MQTT_PASSWORD") != 0 &&
         strcmp(MQTT_HOST, "REPLACE_WITH_HIVEMQ_HOSTNAME") != 0 &&
         strcmp(SERVER_HOST, "REPLACE_WITH_RENDER_HOSTNAME") != 0 &&
         strcmp(CAMERA_UPLOAD_TOKEN, "REPLACE_WITH_CAMERA_UPLOAD_TOKEN") != 0 &&
         strlen(CAMERA_UPLOAD_TOKEN) >= 43 &&
         strstr(MQTT_ROOT_CA, "REPLACE_WITH") == nullptr &&
         strstr(BACKEND_ROOT_CA, "REPLACE_WITH") == nullptr;
}

void setupCamera() {
  camera_config_t config;
  config.ledc_channel = LEDC_CHANNEL_0;
  config.ledc_timer = LEDC_TIMER_0;
  config.pin_d0 = Y2_GPIO_NUM;
  config.pin_d1 = Y3_GPIO_NUM;
  config.pin_d2 = Y4_GPIO_NUM;
  config.pin_d3 = Y5_GPIO_NUM;
  config.pin_d4 = Y6_GPIO_NUM;
  config.pin_d5 = Y7_GPIO_NUM;
  config.pin_d6 = Y8_GPIO_NUM;
  config.pin_d7 = Y9_GPIO_NUM;
  config.pin_xclk = XCLK_GPIO_NUM;
  config.pin_pclk = PCLK_GPIO_NUM;
  config.pin_vsync = VSYNC_GPIO_NUM;
  config.pin_href = HREF_GPIO_NUM;
  config.pin_sscb_sda = SIOD_GPIO_NUM;
  config.pin_sscb_scl = SIOC_GPIO_NUM;
  config.pin_pwdn = PWDN_GPIO_NUM;
  config.pin_reset = RESET_GPIO_NUM;
  config.xclk_freq_hz = 20000000;
  config.pixel_format = PIXFORMAT_JPEG;

  if (psramFound()) {
    config.frame_size = FRAMESIZE_UXGA;
    config.jpeg_quality = 10;
    config.fb_count = 2;
  } else {
    config.frame_size = FRAMESIZE_SVGA;
    config.jpeg_quality = 12;
    config.fb_count = 1;
  }

  const esp_err_t result = esp_camera_init(&config);
  if (result != ESP_OK) {
    Serial.printf("Camera initialization failed: 0x%x\n", result);
    while (true) delay(1000);
  }
  Serial.println("Camera initialized");
}

void connectWiFi() {
  if (WiFi.status() == WL_CONNECTED) return;
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  Serial.print("Connecting to Wi-Fi");
  while (WiFi.status() != WL_CONNECTED) {
    delay(500);
    Serial.print('.');
  }
  Serial.println(" connected");
}

void publishStatus(const char* status, const char* requestId = nullptr) {
  if (!mqttClient.connected()) return;
  StaticJsonDocument<192> doc;
  doc["online"] = true;
  doc["status"] = status;
  if (requestId != nullptr) doc["request_id"] = requestId;
  char payload[192];
  const size_t length = serializeJson(doc, payload, sizeof(payload));
  if (length > 0) mqttClient.publish(CAMERA_STATUS_TOPIC, payload, true);
}

bool writeAll(WiFiClientSecure& client, const uint8_t* data, size_t length) {
  size_t sent = 0;
  while (sent < length) {
    const size_t written = client.write(data + sent, length - sent);
    if (written == 0) return false;
    sent += written;
    delay(0);
  }
  return true;
}

bool writeText(WiFiClientSecure& client, const String& text) {
  return writeAll(client,
                  reinterpret_cast<const uint8_t*>(text.c_str()),
                  text.length());
}

bool uploadJpeg(const camera_fb_t* frame, const char* requestId) {
  if (frame == nullptr || frame->format != PIXFORMAT_JPEG || requestId == nullptr) {
    return false;
  }

  uploadTlsClient.stop();
  if (!uploadTlsClient.connect(SERVER_HOST, SERVER_PORT)) {
    Serial.println("HTTPS connection to backend failed");
    return false;
  }

  const String boundary = "----GreenWavesESP32CAMBoundary7MA4YWxkTrZu0gW";
  const String requestPart =
      "--" + boundary + "\r\n"
      "Content-Disposition: form-data; name=\"request_id\"\r\n\r\n" +
      String(requestId) + "\r\n";
  const String cameraPart =
      "--" + boundary + "\r\n"
      "Content-Disposition: form-data; name=\"camera_id\"\r\n\r\n" +
      String(CAMERA_ID) + "\r\n";
  const String filePart =
      "--" + boundary + "\r\n"
      "Content-Disposition: form-data; name=\"file\"; filename=\"camera.jpg\"\r\n"
      "Content-Type: image/jpeg\r\n\r\n";
  const String footer = "\r\n--" + boundary + "--\r\n";
  const size_t contentLength = requestPart.length() + cameraPart.length() +
                               filePart.length() + frame->len + footer.length();

  String httpHeaders;
  httpHeaders.reserve(512);
  httpHeaders += "POST ";
  httpHeaders += SERVER_PATH;
  httpHeaders += " HTTP/1.1\r\nHost: ";
  httpHeaders += SERVER_HOST;
  httpHeaders += "\r\nX-Camera-Upload-Token: ";
  httpHeaders += CAMERA_UPLOAD_TOKEN;
  httpHeaders += "\r\nContent-Type: multipart/form-data; boundary=";
  httpHeaders += boundary;
  httpHeaders += "\r\nContent-Length: ";
  httpHeaders += String(contentLength);
  httpHeaders += "\r\nConnection: close\r\n\r\n";

  bool sent = writeText(uploadTlsClient, httpHeaders) &&
              writeText(uploadTlsClient, requestPart) &&
              writeText(uploadTlsClient, cameraPart) &&
              writeText(uploadTlsClient, filePart) &&
              writeAll(uploadTlsClient, frame->buf, frame->len) &&
              writeText(uploadTlsClient, footer);
  if (!sent) {
    uploadTlsClient.stop();
    Serial.println("Camera upload write failed");
    return false;
  }

  uploadTlsClient.setTimeout(15000);
  const String statusLine = uploadTlsClient.readStringUntil('\n');
  uploadTlsClient.stop();
  const int firstSpace = statusLine.indexOf(' ');
  const int statusCode = firstSpace >= 0 ? statusLine.substring(firstSpace + 1).toInt() : 0;
  if (statusCode != 200) {
    Serial.printf("Camera upload returned HTTP %d\n", statusCode);
    return false;
  }
  return true;
}

bool captureAndUpload(const char* requestId) {
  if (captureInProgress || requestId == nullptr || strlen(requestId) < 36) {
    return false;
  }
  captureInProgress = true;
  publishStatus("capturing", requestId);

  // Discard one buffered frame, then take the requested fresh image.
  camera_fb_t* oldFrame = esp_camera_fb_get();
  if (oldFrame != nullptr) esp_camera_fb_return(oldFrame);
  delay(200);

  camera_fb_t* frame = esp_camera_fb_get();
  if (frame == nullptr) {
    publishStatus("failed", requestId);
    captureInProgress = false;
    return false;
  }

  const bool success = uploadJpeg(frame, requestId);
  esp_camera_fb_return(frame);
  publishStatus(success ? "uploaded" : "failed", requestId);
  captureInProgress = false;
  Serial.println(success ? "Camera upload succeeded" : "Camera upload failed");
  return success;
}

void mqttCallback(char* topic, byte* payload, unsigned int length) {
  if (strcmp(topic, CAMERA_COMMAND_TOPIC) != 0 || length == 0 || length > 512) return;

  StaticJsonDocument<256> doc;
  const DeserializationError error = deserializeJson(doc, payload, length);
  if (error) {
    Serial.println("Rejected invalid camera command JSON");
    return;
  }

  const char* action = doc["action"] | "";
  const char* requestId = doc["request_id"] | "";
  if (strcmp(action, "CAPTURE") != 0 || strlen(requestId) != 36) {
    Serial.println("Rejected unsupported or uncorrelated camera command");
    return;
  }
  captureAndUpload(requestId);
}

void connectMQTT() {
  while (!mqttClient.connected()) {
    String clientId = "microgreen-camera-" + String((uint32_t)ESP.getEfuseMac(), HEX);
    Serial.print("Connecting to MQTT broker...");
    if (mqttClient.connect(clientId.c_str(), MQTT_USERNAME, MQTT_PASSWORD)) {
      Serial.println(" connected");
      mqttClient.subscribe(CAMERA_COMMAND_TOPIC, 1);
      publishStatus("online");
    } else {
      Serial.printf(" failed (state %d); retrying\n", mqttClient.state());
      delay(3000);
    }
  }
}

void setup() {
  Serial.begin(115200);
  delay(1000);

  if (!configurationReady()) {
    Serial.println("Configure firmware credentials, host, token, and CA certificates first");
    while (true) delay(1000);
  }

  mqttTlsClient.setCACert(MQTT_ROOT_CA);
  uploadTlsClient.setCACert(BACKEND_ROOT_CA);
  mqttClient.setServer(MQTT_HOST, MQTT_PORT);
  mqttClient.setCallback(mqttCallback);
  mqttClient.setBufferSize(512);

  setupCamera();
  connectWiFi();
  connectMQTT();
  Serial.println("Camera ready; waiting for a manual CAPTURE command");
}

void loop() {
  if (WiFi.status() != WL_CONNECTED) connectWiFi();
  if (!mqttClient.connected()) connectMQTT();
  mqttClient.loop();
  delay(10);
}
