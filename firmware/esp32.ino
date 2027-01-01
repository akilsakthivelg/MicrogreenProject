/*
   TEAM GREENWAVES
   IoT-Based Intelligent Microgreen Cultivation System

   ESP32 MQTT Controller
   ---------------------------------------------
   ESP32
       |
       | WiFi + MQTT/TLS
       v
   HiveMQ Cloud
       |
       v
   Python Backend / AI / Web UI

   Current stage:
   - Read DHT11
   - Read soil moisture
   - Publish sensor data
   - Receive MQTT commands
   - Control relays
   - Publish device status
   - Automatic timed device shutdown
   - WiFi reconnection
   - MQTT reconnection

   IMPORTANT:
   setInsecure() is being used ONLY for the initial
   connection test.

   Later we will replace it with proper CA certificate
   verification.
*/

#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <PubSubClient.h>
#include <DHT.h>
#include <ArduinoJson.h>

// =====================================================
// 1. WIFI SETTINGS
// =====================================================

const char* WIFI_SSID = "Galaxy M34 5G 72A9";
const char* WIFI_PASSWORD = "11111111";


// =====================================================
// 2. HIVEMQ CLOUD SETTINGS
// =====================================================

// Your HiveMQ Cloud hostname
const char* MQTT_HOST =
  "0bbc08321fac43df8921bef66ca65310.s1.eu.hivemq.cloud";

// Secure MQTT port
const int MQTT_PORT = 8883;

// HiveMQ credentials
const char* MQTT_USERNAME = "microgreen_esp32";
const char* MQTT_PASSWORD = "Microgreen@Greenwaves";


// =====================================================
// 3. MQTT TOPICS
// =====================================================

const char* TOPIC_SENSORS =
  "microgreen/box1/sensors";

const char* TOPIC_STATUS =
  "microgreen/box1/status";

const char* TOPIC_COMMANDS =
  "microgreen/box1/commands";

const char* TOPIC_EVENTS =
  "microgreen/box1/events";


// =====================================================
// 4. SENSOR PINS
// =====================================================

#define DHTPIN 4
#define DHTTYPE DHT11

#define SOIL_ANALOG 34


// =====================================================
// 5. RELAY PINS
// =====================================================

// Your relay modules are ACTIVE LOW.
// LOW  = ON
// HIGH = OFF

#define FAN               16
#define VENTILATION_FAN   17
#define PELTIER           18
#define WATER_PUMP        19
#define HUMIDIFIER        21
#define GROW_LIGHT        22


// =====================================================
// 6. OBJECTS
// =====================================================

DHT dht(DHTPIN, DHTTYPE);

WiFiClientSecure secureClient;
PubSubClient mqttClient(secureClient);


// =====================================================
// 7. SENSOR VARIABLES
// =====================================================

float temperature = 0.0;
float humidity = 0.0;

int soilRaw = 0;
int soilPercent = 0;


// =====================================================
// 8. TIMERS
// =====================================================

unsigned long lastSensorPublish = 0;
unsigned long lastStatusPublish = 0;

const unsigned long SENSOR_INTERVAL = 5000;
const unsigned long STATUS_INTERVAL = 10000;


// =====================================================
// 9. DEVICE TIMER STRUCTURE
// =====================================================

struct DeviceTimer
{
  bool active;
  unsigned long offTime;
};


// Timed control for each device

DeviceTimer fanTimer = {false, 0};
DeviceTimer ventilationTimer = {false, 0};
DeviceTimer peltierTimer = {false, 0};
DeviceTimer pumpTimer = {false, 0};
DeviceTimer humidifierTimer = {false, 0};
DeviceTimer lightTimer = {false, 0};


// =====================================================
// 10. HELPER FUNCTIONS
// =====================================================

bool isDeviceOn(int pin)
{
  return digitalRead(pin) == LOW;
}


void setDevice(int pin, bool state)
{
  if (state)
  {
    digitalWrite(pin, LOW);
  }
  else
  {
    digitalWrite(pin, HIGH);
  }
}


// =====================================================
// 11. DEVICE CONTROL
// =====================================================

bool controlDevice(
  const char* device,
  bool state,
  unsigned long duration
)
{
  int pin = -1;

  DeviceTimer* timer = nullptr;


  // ---------------- FAN ----------------

  if (strcmp(device, "fan") == 0)
  {
    pin = FAN;
    timer = &fanTimer;
  }


  // ---------------- VENTILATION FAN ----------------

  else if (strcmp(device, "ventilation_fan") == 0)
  {
    pin = VENTILATION_FAN;
    timer = &ventilationTimer;
  }


  // ---------------- PELTIER ----------------

  else if (strcmp(device, "peltier") == 0)
  {
    pin = PELTIER;
    timer = &peltierTimer;
  }


  // ---------------- WATER PUMP ----------------

  else if (strcmp(device, "pump") == 0)
  {
    pin = WATER_PUMP;
    timer = &pumpTimer;
  }


  // ---------------- HUMIDIFIER ----------------

  else if (strcmp(device, "humidifier") == 0)
  {
    pin = HUMIDIFIER;
    timer = &humidifierTimer;
  }


  // ---------------- GROW LIGHT ----------------

  else if (strcmp(device, "grow_light") == 0)
  {
    pin = GROW_LIGHT;
    timer = &lightTimer;
  }


  // ---------------- UNKNOWN DEVICE ----------------

  else
  {
    Serial.print("Unknown device: ");
    Serial.println(device);

    return false;
  }


  // =================================================
  // SET DEVICE
  // =================================================

  setDevice(pin, state);


  // =================================================
  // HANDLE TIMER
  // =================================================

  if (state && duration > 0)
  {
    timer->active = true;
    timer->offTime = millis() + duration * 1000UL;

    Serial.print(device);
    Serial.print(" ON for ");
    Serial.print(duration);
    Serial.println(" seconds");
  }
  else
  {
    timer->active = false;
  }


  return true;
}


// =====================================================
// 12. TURN EVERYTHING OFF
// =====================================================

void allDevicesOff()
{
  digitalWrite(FAN, HIGH);
  digitalWrite(VENTILATION_FAN, HIGH);
  digitalWrite(PELTIER, HIGH);
  digitalWrite(WATER_PUMP, HIGH);
  digitalWrite(HUMIDIFIER, HIGH);
  digitalWrite(GROW_LIGHT, HIGH);

  fanTimer.active = false;
  ventilationTimer.active = false;
  peltierTimer.active = false;
  pumpTimer.active = false;
  humidifierTimer.active = false;
  lightTimer.active = false;

  Serial.println("ALL DEVICES OFF");
}


// =====================================================
// 13. CHECK TIMERS
// =====================================================

void checkTimers()
{
  unsigned long now = millis();


  if (fanTimer.active &&
      (long)(now - fanTimer.offTime) >= 0)
  {
    digitalWrite(FAN, HIGH);
    fanTimer.active = false;

    Serial.println("Fan timer finished");
  }


  if (ventilationTimer.active &&
      (long)(now - ventilationTimer.offTime) >= 0)
  {
    digitalWrite(VENTILATION_FAN, HIGH);
    ventilationTimer.active = false;

    Serial.println("Ventilation fan timer finished");
  }


  if (peltierTimer.active &&
      (long)(now - peltierTimer.offTime) >= 0)
  {
    digitalWrite(PELTIER, HIGH);
    peltierTimer.active = false;

    Serial.println("Peltier timer finished");
  }


  if (pumpTimer.active &&
      (long)(now - pumpTimer.offTime) >= 0)
  {
    digitalWrite(WATER_PUMP, HIGH);
    pumpTimer.active = false;

    Serial.println("Pump timer finished");
  }


  if (humidifierTimer.active &&
      (long)(now - humidifierTimer.offTime) >= 0)
  {
    digitalWrite(HUMIDIFIER, HIGH);
    humidifierTimer.active = false;

    Serial.println("Humidifier timer finished");
  }


  if (lightTimer.active &&
      (long)(now - lightTimer.offTime) >= 0)
  {
    digitalWrite(GROW_LIGHT, HIGH);
    lightTimer.active = false;

    Serial.println("Grow light timer finished");
  }
}


// =====================================================
// 14. PUBLISH STATUS
// =====================================================

void publishStatus()
{
  if (!mqttClient.connected())
    return;


  StaticJsonDocument<512> doc;


  doc["fan"] =
    isDeviceOn(FAN);

  doc["ventilation_fan"] =
    isDeviceOn(VENTILATION_FAN);

  doc["peltier"] =
    isDeviceOn(PELTIER);

  doc["pump"] =
    isDeviceOn(WATER_PUMP);

  doc["humidifier"] =
    isDeviceOn(HUMIDIFIER);

  doc["grow_light"] =
    isDeviceOn(GROW_LIGHT);

  doc["online"] = true;


  char payload[512];

  serializeJson(doc, payload);


  mqttClient.publish(
    TOPIC_STATUS,
    payload,
    true
  );


  Serial.print("STATUS -> ");
  Serial.println(payload);
}


// =====================================================
// 15. PUBLISH SENSOR DATA
// =====================================================

void publishSensors()
{
  if (!mqttClient.connected())
    return;


  // ---------------- DHT11 ----------------

  float newTemperature =
    dht.readTemperature();

  float newHumidity =
    dht.readHumidity();


  if (!isnan(newTemperature))
  {
    temperature = newTemperature;
  }

  if (!isnan(newHumidity))
  {
    humidity = newHumidity;
  }


  // ---------------- SOIL ----------------

  soilRaw = analogRead(SOIL_ANALOG);


  /*
     Existing calibration from your Blynk system:

     Raw 4095 -> 0%
     Raw 1200 -> 100%

     We can recalibrate this later after testing
     your actual sensor in dry/wet soil.
  */

  soilPercent =
    map(
      soilRaw,
      4095,
      1200,
      0,
      100
    );

  soilPercent =
    constrain(
      soilPercent,
      0,
      100
    );


  // =================================================
  // CREATE JSON
  // =================================================

  StaticJsonDocument<256> doc;

  doc["temperature"] = temperature;
  doc["humidity"] = humidity;
  doc["moisture"] = soilPercent;


  char payload[256];

  serializeJson(doc, payload);


  mqttClient.publish(
    TOPIC_SENSORS,
    payload
  );


  // =================================================
  // SERIAL OUTPUT
  // =================================================

  Serial.println();
  Serial.println("----- SENSOR DATA -----");

  Serial.print("Temperature : ");
  Serial.print(temperature);
  Serial.println(" °C");

  Serial.print("Humidity    : ");
  Serial.print(humidity);
  Serial.println(" %");

  Serial.print("Soil Raw    : ");
  Serial.println(soilRaw);

  Serial.print("Soil        : ");
  Serial.print(soilPercent);
  Serial.println(" %");

  Serial.print("MQTT -> ");
  Serial.println(payload);

  Serial.println("-----------------------");
}


// =====================================================
// 16. MQTT COMMAND CALLBACK
// =====================================================

void mqttCallback(
  char* topic,
  byte* payload,
  unsigned int length
)
{
  Serial.println();
  Serial.println("================================");
  Serial.println("MQTT COMMAND RECEIVED");

  Serial.print("Topic: ");
  Serial.println(topic);


  // Convert payload to String

  String message;

  for (unsigned int i = 0; i < length; i++)
  {
    message += (char)payload[i];
  }


  Serial.print("Message: ");
  Serial.println(message);


  // =================================================
  // JSON PARSING
  // =================================================

  StaticJsonDocument<256> doc;

  DeserializationError error =
    deserializeJson(doc, message);


  if (error)
  {
    Serial.print("JSON ERROR: ");
    Serial.println(error.c_str());

    return;
  }


  const char* device =
    doc["device"];

  const char* action =
    doc["action"];

  unsigned long duration =
    doc["duration"] | 0;


  if (device == nullptr ||
      action == nullptr)
  {
    Serial.println(
      "Invalid command: device/action missing"
    );

    return;
  }


  // =================================================
  // ALL OFF COMMAND
  // =================================================

  if (strcmp(device, "all") == 0)
  {
    if (strcmp(action, "OFF") == 0)
    {
      allDevicesOff();

      publishStatus();

      return;
    }
  }


  // =================================================
  // NORMAL DEVICE COMMAND
  // =================================================

  bool state = false;


  if (strcmp(action, "ON") == 0)
  {
    state = true;
  }
  else if (strcmp(action, "OFF") == 0)
  {
    state = false;
  }
  else
  {
    Serial.print("Unknown action: ");
    Serial.println(action);

    return;
  }


  bool success =
    controlDevice(
      device,
      state,
      duration
    );


  if (success)
  {
    publishStatus();
  }


  Serial.println("================================");
}


// =====================================================
// 17. CONNECT TO WIFI
// =====================================================

void connectWiFi()
{
  Serial.println();
  Serial.println("Connecting to WiFi...");


  WiFi.mode(WIFI_STA);

  WiFi.setSleep(false);

  WiFi.begin(
    WIFI_SSID,
    WIFI_PASSWORD
  );


  int attempts = 0;


  while (
    WiFi.status() != WL_CONNECTED &&
    attempts < 40
  )
  {
    delay(500);

    Serial.print(".");

    attempts++;
  }


  if (WiFi.status() == WL_CONNECTED)
  {
    Serial.println();
    Serial.println("WiFi Connected!");

    Serial.print("IP Address: ");
    Serial.println(WiFi.localIP());

    Serial.print("RSSI: ");
    Serial.println(WiFi.RSSI());
  }
  else
  {
    Serial.println();
    Serial.println("WiFi connection failed!");
  }
}


// =====================================================
// 18. CONNECT TO MQTT
// =====================================================

void connectMQTT()
{
  if (WiFi.status() != WL_CONNECTED)
    return;


  while (!mqttClient.connected())
  {
    Serial.println();
    Serial.println("Connecting to HiveMQ Cloud...");


    // Unique MQTT client ID

    String clientId =
      "microgreen-esp32-" +
      String((uint32_t)ESP.getEfuseMac(), HEX);


    Serial.print("Client ID: ");
    Serial.println(clientId);


    /*
       Connect with:
       - username
       - password
       - Last Will message

       If ESP32 unexpectedly disconnects,
       HiveMQ can publish:

       {"online":false}
    */

    bool connected =
      mqttClient.connect(
        clientId.c_str(),
        MQTT_USERNAME,
        MQTT_PASSWORD,
        TOPIC_STATUS,
        0,
        true,
        "{\"online\":false}"
      );


    if (connected)
    {
      Serial.println();
      Serial.println("================================");
      Serial.println("MQTT CONNECTED!");
      Serial.println("================================");


      // Subscribe to commands

      if (
        mqttClient.subscribe(
          TOPIC_COMMANDS
        )
      )
      {
        Serial.println(
          "Subscribed to command topic"
        );
      }
      else
      {
        Serial.println(
          "Command subscription FAILED"
        );
      }


      // Publish online status

      publishStatus();


      // Publish event

      mqttClient.publish(
        TOPIC_EVENTS,
        "ESP32 connected"
      );
    }
    else
    {
      Serial.print(
        "MQTT connection failed. State = "
      );

      Serial.println(
        mqttClient.state()
      );

      Serial.println(
        "Retrying in 5 seconds..."
      );

      delay(5000);
    }
  }
}


// =====================================================
// 19. SETUP
// =====================================================

void setup()
{
  Serial.begin(115200);

  delay(1000);


  Serial.println();
  Serial.println("======================================");
  Serial.println(" TEAM GREENWAVES");
  Serial.println(" MICROGREEN CULTIVATION SYSTEM");
  Serial.println(" ESP32 MQTT CONTROLLER");
  Serial.println("======================================");


  // =================================================
  // SENSOR
  // =================================================

  dht.begin();


  // =================================================
  // RELAYS
  // =================================================

  pinMode(FAN, OUTPUT);
  pinMode(VENTILATION_FAN, OUTPUT);
  pinMode(PELTIER, OUTPUT);
  pinMode(WATER_PUMP, OUTPUT);
  pinMode(HUMIDIFIER, OUTPUT);
  pinMode(GROW_LIGHT, OUTPUT);


  // =================================================
  // SAFETY:
  // EVERYTHING OFF AT STARTUP
  // =================================================

  allDevicesOff();


  // =================================================
  // WIFI
  // =================================================

  connectWiFi();


  // =================================================
  // TLS
  // =================================================

  /*
     TEMPORARY TEST MODE

     HiveMQ uses TLS on port 8883.

     setInsecure() means:
       - traffic is encrypted
       - server certificate is NOT verified

     We will replace this with the proper
     HiveMQ CA certificate after the first
     successful MQTT test.
  */

  secureClient.setInsecure();


  // =================================================
  // MQTT
  // =================================================

  mqttClient.setServer(
    MQTT_HOST,
    MQTT_PORT
  );


  mqttClient.setCallback(
    mqttCallback
  );


  // Allow larger MQTT packets

  mqttClient.setBufferSize(512);


  // Connect MQTT

  connectMQTT();


  Serial.println();
  Serial.println("SYSTEM READY");
}


// =====================================================
// 20. LOOP
// =====================================================

void loop()
{
  // =================================================
  // WIFI RECONNECTION
  // =================================================

  if (WiFi.status() != WL_CONNECTED)
  {
    Serial.println(
      "WiFi disconnected!"
    );

    connectWiFi();
  }


  // =================================================
  // MQTT RECONNECTION
  // =================================================

  if (
    WiFi.status() == WL_CONNECTED &&
    !mqttClient.connected()
  )
  {
    connectMQTT();
  }


  // =================================================
  // MQTT LOOP
  // =================================================

  if (mqttClient.connected())
  {
    mqttClient.loop();
  }


  // =================================================
  // DEVICE TIMERS
  // =================================================

  checkTimers();


  // =================================================
  // SENSOR PUBLISH
  // =================================================

  if (
    millis() - lastSensorPublish >=
    SENSOR_INTERVAL
  )
  {
    lastSensorPublish = millis();

    publishSensors();
  }


  // =================================================
  // STATUS PUBLISH
  // =================================================

  if (
    millis() - lastStatusPublish >=
    STATUS_INTERVAL
  )
  {
    lastStatusPublish = millis();

    publishStatus();
  }


  delay(10);
}