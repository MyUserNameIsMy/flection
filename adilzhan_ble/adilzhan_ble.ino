/*
 * COMBINED FIRMWARE: ESP32-S3 (Single TakkTile Sensor)
 * 1. Single TakkTile Sensor on Wire (SDA=7, SCL=6)
 * 2. 9-DOF IMU + Haptic on Wire1 (SDA=41, SCL=40)
 * 3. BLE Notification of all data
 */

#include <Wire.h>
#include <Adafruit_NeoPixel.h>
#include <Adafruit_DRV2605.h>
#include <Adafruit_LSM6DSOX.h>
#include <Adafruit_LIS3MDL.h>
#include <BLEDevice.h>
#include <BLEServer.h>
#include <BLEUtils.h>
#include <BLE2902.h>

// ==========================================
// 1. PIN DEFINITIONS
// ==========================================

// --- Status LED ---
#define NEOPIXEL_PIN     39
#define NUMPIXELS        1

// --- TakkTile (Bus 0) ---
#define TAKK_SDA_PIN     7
#define TAKK_SCL_PIN     6
#define TAKK_ACT_PIN     1   
#define MAX_SENSORS      1   // <--- CHANGED TO 1 SENSOR

// --- IMU & Haptic (Bus 1) ---
#define IMU_SDA_PIN      41
#define IMU_SCL_PIN      40

// --- Logic Threshold ---
#define HAPTIC_TRIGGER_VAL 200 // Motor ON if pressure < 200

// ==========================================
// 2. TakkTile CONSTANTS & GLOBALS
// ==========================================
#define FREESCALE_ADDRESS 0xC0
#define SENSOR_ALL_ON     0x0C

float a0[MAX_SENSORS];
float b1[MAX_SENSORS];
float b2[MAX_SENSORS];
float c12[MAX_SENSORS];
byte addressArray[MAX_SENSORS]; 

// ==========================================
// 3. OBJECTS & DATA STRUCTURES
// ==========================================

Adafruit_NeoPixel pixels(NUMPIXELS, NEOPIXEL_PIN, NEO_GRB + NEO_KHZ800);
Adafruit_DRV2605 drv;
Adafruit_LSM6DSOX lsm6;
Adafruit_LIS3MDL lis;

// PACKET STRUCTURE
// 1 Float (Pressure) + 9 Floats (IMU) = 10 Floats * 4 bytes = 40 Bytes
struct SensorData {
  float pressure; // <--- Changed from array to single float
  float accX;
  float accY;
  float accZ;
  float gyroX;
  float gyroY;
  float gyroZ;
  float magX;
  float magY;
  float magZ;
};
SensorData dataPacket;

// --- BLE Globals ---
BLEServer* pServer = NULL;
BLECharacteristic* pDataCharacteristic = NULL;
bool deviceConnected = false;

#define SERVICE_UUID        "4fafc201-1fb5-459e-8fcc-c5c9c331914b"
#define ALL_DATA_CHAR_UUID  "beb5483e-36e1-4688-b7f5-ea07361b26a9"

// ==========================================
// 4. HELPER FUNCTIONS (TakkTile)
// ==========================================

void takktile_init_transmission() {
  Wire.beginTransmission(SENSOR_ALL_ON >> 1);
  Wire.endTransmission();
  
  Wire.beginTransmission(FREESCALE_ADDRESS >> 1);
  Wire.write(0x12); 
  Wire.write(0x01);
  Wire.endTransmission();
  
  delay(6); 
}

void takktile_readCoeffs(byte addressSensor, byte num) {
  Wire.beginTransmission(addressSensor >> 1);
  Wire.endTransmission();
  
  Wire.beginTransmission(FREESCALE_ADDRESS >> 1);
  Wire.write(0x04);
  Wire.endTransmission();
  
  Wire.requestFrom(FREESCALE_ADDRESS >> 1, 8);
  if (Wire.available() < 8) return;

  int16_t a0coeff = (( (uint16_t) Wire.read() << 8) | Wire.read());
  int16_t b1coeff = (( (uint16_t) Wire.read() << 8) | Wire.read());
  int16_t b2coeff = (( (uint16_t) Wire.read() << 8) | Wire.read());
  int16_t c12coeff = (( (uint16_t) (Wire.read() << 8) | Wire.read())) >> 2;
  
  Wire.requestFrom(addressSensor >> 1, 1);
  
  a0[num] = (float)a0coeff / 8;
  b1[num] = (float)b1coeff / 8192;
  b2[num] = (float)b2coeff / 16384;
  c12[num] = (float)c12coeff / 4194304.0;
}

void takktile_readData(byte addressSensor, float* oTemp, float* oPressure) {
  Wire.beginTransmission(addressSensor >> 1);
  Wire.endTransmission();

  Wire.beginTransmission(FREESCALE_ADDRESS >> 1);
  Wire.write((byte)0x00);
  Wire.endTransmission();

  Wire.requestFrom(FREESCALE_ADDRESS >> 1, 4);
  if (Wire.available() < 4) return;

  uint16_t raw_pressure = (( (uint16_t) Wire.read() << 8) | Wire.read()) >> 6;
  uint16_t raw_temp = (( (uint16_t) Wire.read() << 8) | Wire.read()) >> 6;
  
  Wire.requestFrom(addressSensor >> 1, 1);

  *oPressure = (float)raw_pressure;
  *oTemp = (float)raw_temp;
}

// ==========================================
// 5. BLE CALLBACKS
// ==========================================

class MyServerCallbacks: public BLEServerCallbacks {
    void onConnect(BLEServer* pServer) {
      deviceConnected = true;
      Serial.println("BLE Client Connected");
      pixels.setPixelColor(0, pixels.Color(0, 0, 50)); 
      pixels.show();
    }

    void onDisconnect(BLEServer* pServer) {
      deviceConnected = false;
      Serial.println("BLE Client Disconnected");
      pixels.setPixelColor(0, pixels.Color(50, 0, 0)); 
      pixels.show();
      pServer->getAdvertising()->start();
    }
};

// ==========================================
// 6. SETUP
// ==========================================

void setup() {
  Serial.begin(115200);
  delay(1000);
  Serial.println("--- ESP32 Single TakkTile + IMU + Haptic ---");

  // --- NeoPixel Init ---
  pixels.begin();
  pixels.clear();
  pixels.setPixelColor(0, pixels.Color(50, 0, 0)); 
  pixels.show();

  // --- 1. TakkTile Setup (Wire - Bus 0) ---
  pinMode(TAKK_ACT_PIN, OUTPUT);
  digitalWrite(TAKK_ACT_PIN, LOW); delay(100);
  digitalWrite(TAKK_ACT_PIN, HIGH); delay(500); 

  Wire.begin(TAKK_SDA_PIN, TAKK_SCL_PIN);
  Wire.setClock(100000); 

  // Initialize ONLY the first TakkTile Address (0)
  addressArray[0] = 0; 
  takktile_readCoeffs(0, 0); 
  
  Serial.println("TakkTile (Single) Configured.");

  // --- 2. IMU & Haptic Setup (Wire1 - Bus 1) ---
  Wire1.begin(IMU_SDA_PIN, IMU_SCL_PIN);
  
  if (!drv.begin(&Wire1)) {
    Serial.println("Error: DRV2605 not found on Wire1");
    pixels.setPixelColor(0, pixels.Color(50, 50, 0)); pixels.show();
    while (1);
  }
  drv.setMode(DRV2605_MODE_REALTIME);
  Serial.println("Haptic Driver Configured.");

  if (!lsm6.begin_I2C(0x6A, &Wire1)) {
    if (!lsm6.begin_I2C(0x6B, &Wire1)) {
      Serial.println("Error: LSM6DSOX not found");
      while (1);
    }
  }
  if (!lis.begin_I2C(0x1C, &Wire1)) {
    if (!lis.begin_I2C(0x1E, &Wire1)) {
      Serial.println("Error: LIS3MDL not found");
      while (1);
    }
  }
  lsm6.setAccelRange(LSM6DS_ACCEL_RANGE_2_G);
  lsm6.setGyroRange(LSM6DS_GYRO_RANGE_250_DPS);
  Serial.println("IMU Sensors Configured.");

  // --- 3. BLE Setup ---
  BLEDevice::init("ESP32-9DOF-SingleTakk");
  pServer = BLEDevice::createServer();
  pServer->setCallbacks(new MyServerCallbacks());
  BLEService *pService = pServer->createService(SERVICE_UUID);
  pDataCharacteristic = pService->createCharacteristic(
                           ALL_DATA_CHAR_UUID,
                           BLECharacteristic::PROPERTY_NOTIFY
                         );
  pDataCharacteristic->addDescriptor(new BLE2902());
  pService->start();
  BLEAdvertising *pAdvertising = BLEDevice::getAdvertising();
  pAdvertising->addServiceUUID(SERVICE_UUID);
  pAdvertising->setScanResponse(true);
  pAdvertising->setMinPreferred(0x06);
  BLEDevice::startAdvertising();
  Serial.println("BLE Ready.");
}

// ==========================================
// 7. LOOP
// ==========================================

void loop() {
  // --- A. Read TakkTile Sensor ---
  takktile_init_transmission(); 
  
  float temp = 0;
  float press = 0;
    
  // Read sensor at address 0
  takktile_readData(addressArray[0], &temp, &press);
  dataPacket.pressure = press;

  // --- B. Control Motor ---
  if (press < HAPTIC_TRIGGER_VAL) {
    drv.setRealtimeValue(150); // Vibrate
  } else {
    drv.setRealtimeValue(0);   // Stop
  }

  // --- C. Read IMU Data ---
  sensors_event_t accel, gyro, tempIMU, mag;
  lsm6.getEvent(&accel, &gyro, &tempIMU);
  lis.getEvent(&mag);

  dataPacket.accX = accel.acceleration.x;
  dataPacket.accY = accel.acceleration.y;
  dataPacket.accZ = accel.acceleration.z;
  dataPacket.gyroX = gyro.gyro.x;
  dataPacket.gyroY = gyro.gyro.y;
  dataPacket.gyroZ = gyro.gyro.z;
  dataPacket.magX = mag.magnetic.x;
  dataPacket.magY = mag.magnetic.y;
  dataPacket.magZ = mag.magnetic.z;

  // --- D. Send via BLE ---
  if (deviceConnected) {
    pDataCharacteristic->setValue((uint8_t*)&dataPacket, sizeof(dataPacket));
    pDataCharacteristic->notify();
  }

  // --- E. Debug Print ---
  Serial.print("Press: "); Serial.print(dataPacket.pressure);
  Serial.print(" | AccX: "); Serial.println(dataPacket.accX);

  delay(50); 
}