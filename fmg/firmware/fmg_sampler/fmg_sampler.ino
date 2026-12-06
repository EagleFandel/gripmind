// fmg_sampler.ino — 8-channel FMG armband sampler for ESP32-S3 (Arduino core)
//
// Wiring, per channel:   3.3V ── FSR ──┬── GPIOn      (GPIO1..8 are ADC1; never use ADC2)
//                                      └── 47kΩ ── GND   (47k gave ~4x the signal of 10k on skin)
//
// Arduino IDE: Board "ESP32S3 Dev Module". If nothing shows up on the port, flip
// Tools > USB CDC On Boot, or plug into the board's other USB-C port.
//
// Send one letter from the Serial Monitor to switch mode:
//   p  plot   : "ch1:..,ch2:.." at 50 Hz on USB  -> Tools > Serial Plotter   (default)
//   c  csv    : "frame,mv1..mv8" at 200 Hz on USB -> log to a file on a laptop
//               (use the native USB port; a 115200-baud bridge port is near its limit here)
//   b  binary : 20-byte frames at 200 Hz on UART1 (460800 8N1) -> RDK X5 /dev/ttyS1
//   u  usb binary : the same 20-byte frames on USB -> tools/live/fmg_live.py web view
//   s  print timing stats once (worst sampling time per frame, overruns, Bluetooth)
//
// Bluetooth LE, always on, alongside any mode above: advertises as "FMG-Band". A client that
// subscribes to the frames characteristic gets the same 20-byte frames, 200 a second, packed
// up to 5 per notification (as many as fit in the link's MTU). See docs/PROTOCOL.md.
//
// Binary frame (whitepaper §10.3):
//   AA 55 | seq u8 | 8 x int16 little-endian millivolts | CRC-8 (poly 0x07, init 0) over seq+payload

#include <Arduino.h>
#include <BLE.h>

// ---------- config ----------
static const int     N_CH = 8;
// Bench override: build with -DCH1_PIN=16 to read a sensor wired to another pin as channel 1.
// Keep the real band on GPIO1..8 (ADC1): ADC2 pins (GPIO11..20) stop working when Wi-Fi is on.
#ifndef CH1_PIN
#define CH1_PIN 1
#endif
static const uint8_t FSR_PIN[N_CH] = {CH1_PIN, 2, 3, 4, 5, 6, 7, 8};  // channel i+1 -> GPIO
// Write the muscle under each channel here once the band is built, and keep the
// same table on the RDK side:  ch1 = FCR, ch2 = FDS/FDP, ch3 = FCU, ch4 = ED, ch5..8 = ?

static const int      OVERSAMPLE = 8;     // reads averaged per channel per frame; try 16 if 's' shows headroom
static const uint32_t PERIOD_US  = 5000;  // 200 Hz
static const int      PLOT_EVERY = 4;     // plot mode prints every 4th frame (50 Hz)
static const int      UART_TX    = 17;    // -> RDK 40-pin header pin 10 (RX)
static const int      UART_RX    = 18;    // <- RDK 40-pin header pin 8 (TX). Connect the GNDs too.
static const uint32_t UART_BAUD  = 460800;

static const char *BLE_NAME = "FMG-Band";
static const BLEUUID FMG_SERVICE("7fa40001-fa32-4c6a-99b4-599d4fe322ef");
static const BLEUUID FMG_FRAMES ("7fa40002-fa32-4c6a-99b4-599d4fe322ef");  // notify: N x 20-byte frames
static const int     BLE_MAX_BATCH = 5;  // frames per notification: 25 ms of data at most

enum Mode : char { PLOT = 'p', CSV = 'c', BINARY = 'b', USB_BINARY = 'u' };
static Mode     mode = PLOT;
static uint32_t frame = 0, nextTick = 0, maxSampleUs = 0, overruns = 0;

static uint8_t crc8(const uint8_t *d, size_t n) {
  uint8_t c = 0;
  while (n--) {
    c ^= *d++;
    for (int i = 0; i < 8; i++) c = (c & 0x80) ? (uint8_t)((c << 1) ^ 0x07) : (uint8_t)(c << 1);
  }
  return c;
}

static void readAll(int16_t mv[N_CH]) {
  for (int ch = 0; ch < N_CH; ch++) {
    analogReadMilliVolts(FSR_PIN[ch]);  // discard: first read after switching channel is unsettled
    uint32_t acc = 0;
    for (int k = 0; k < OVERSAMPLE; k++) acc += analogReadMilliVolts(FSR_PIN[ch]);
    mv[ch] = (int16_t)(acc / OVERSAMPLE);
  }
}

static void makeFrame(uint8_t f[20], const int16_t mv[N_CH]) {
  f[0] = 0xAA;
  f[1] = 0x55;
  f[2] = (uint8_t)frame;
  for (int ch = 0; ch < N_CH; ch++) {
    f[3 + 2 * ch] = (uint8_t)(mv[ch] & 0xFF);
    f[4 + 2 * ch] = (uint8_t)((uint16_t)mv[ch] >> 8);
  }
  f[19] = crc8(&f[2], 17);
}

// ---------- Bluetooth LE ----------
static BLEServer         bleServer;
static BLECharacteristic bleFrames;
static volatile bool     bleUp = false;
static volatile uint16_t bleConn = 0xFFFF, bleMtu = 23;
static uint8_t  bleBuf[20 * BLE_MAX_BATCH];
static int      bleN = 0;
static uint32_t bleSent = 0, bleFail = 0, bleMaxUs = 0;
static String   bleErr = "not started";  // why Bluetooth is off, for the 's' report

static void bleBegin() {
  BTStatus st = BLE.begin(BLE_NAME);  // on failure: no Bluetooth, USB and UART still work
  if (!st) { bleErr = String("begin: ") + st.toString(); return; }
  BLE.setMTU(247);
  bleServer = BLE.createServer();
  if (!bleServer) { bleErr = "createServer failed"; return; }
  bleServer.onConnect([](BLEServer s, const BLEConnInfo &c) {
    bleConn = c.getHandle();
    bleMtu = c.getMTU();
    BLEConnParams p{6, 12, 0, 400};  // ask for a 7.5-15 ms interval, no slave latency, 4 s timeout
    s.updateConnParams(c.getHandle(), p);
  });
  bleServer.onMtuChanged([](BLEServer s, const BLEConnInfo &c, uint16_t mtu) { bleMtu = mtu; });
  bleServer.onDisconnect([](BLEServer s, const BLEConnInfo &c, uint8_t reason) {
    bleConn = 0xFFFF;
    bleMtu = 23;
    BLE.startAdvertising();
  });
  BLEService svc = bleServer.createService(FMG_SERVICE);
  if (!svc) { bleErr = "createService failed"; return; }
  bleFrames = svc.createCharacteristic(FMG_FRAMES, BLEProperty::Read | BLEProperty::Notify, BLEPermission::ReadOpen);
  if (!bleFrames) { bleErr = "createCharacteristic failed"; return; }
  st = bleServer.start();
  if (!st) { bleErr = String("server start: ") + st.toString(); return; }
  BLEAdvertising adv = BLE.getAdvertising();
  adv.addServiceUUID(FMG_SERVICE);
  st = adv.start();
  if (!st) { bleErr = String("advertising: ") + st.toString(); return; }
  bleUp = true;
  bleErr = "";
}

static void bleSend(const uint8_t f[20]) {
  if (!bleUp || bleConn == 0xFFFF || bleFrames.getSubscribedCount() == 0) {
    bleN = 0;
    return;
  }
  memcpy(&bleBuf[20 * bleN++], f, 20);
  int batch = constrain((bleMtu - 3) / 20, 1, BLE_MAX_BATCH);
  if (bleN < batch) return;
  uint32_t t0 = micros();
  if (bleFrames.notify(bleBuf, 20 * bleN)) bleSent += bleN; else bleFail += bleN;
  uint32_t dt = micros() - t0;
  if (dt > bleMaxUs) bleMaxUs = dt;
  bleN = 0;
}

static void handleCommands() {
  while (Serial.available()) {
    char c = (char)Serial.read();
    if (c == PLOT || c == CSV || c == BINARY || c == USB_BINARY) {
      mode = (Mode)c;
    } else if (c == 's') {
      Serial.printf("# worst sample time %lu us (budget %lu), overruns %lu, oversample %d\n",
                    (unsigned long)maxSampleUs, (unsigned long)PERIOD_US,
                    (unsigned long)overruns, OVERSAMPLE);
      Serial.printf("# bluetooth %s, %s, MTU %u: frames sent %lu, failed %lu, worst notify %lu us\n",
                    bleUp ? "advertising as FMG-Band" : (String("off (") + bleErr + ")").c_str(), bleConn == 0xFFFF ? "no client" : "client connected",
                    (unsigned)bleMtu, (unsigned long)bleSent, (unsigned long)bleFail, (unsigned long)bleMaxUs);
      maxSampleUs = 0;
      bleMaxUs = 0;
    }
  }
}

void setup() {
  Serial.begin(115200);
  Serial1.begin(UART_BAUD, SERIAL_8N1, UART_RX, UART_TX);
  analogReadResolution(12);
  bleBegin();
  nextTick = micros();
}

void loop() {
  handleCommands();

  while ((int32_t)(micros() - nextTick) < 0) {}  // wait for the next 5 ms tick
  uint32_t t0 = micros();
  if (t0 - nextTick > PERIOD_US) {  // fell a whole frame behind: count it and resync
    overruns++;
    nextTick = t0;
  }
  nextTick += PERIOD_US;

  int16_t mv[N_CH];
  readAll(mv);
  uint32_t dt = micros() - t0;
  if (dt > maxSampleUs) maxSampleUs = dt;

  uint8_t f[20];
  makeFrame(f, mv);
  bleSend(f);

  if (mode == PLOT) {
    if (frame % PLOT_EVERY == 0) {
      for (int ch = 0; ch < N_CH; ch++) Serial.printf(ch ? ",ch%d:%d" : "ch%d:%d", ch + 1, mv[ch]);
      Serial.println();
    }
  } else if (mode == CSV) {
    Serial.printf("%lu", (unsigned long)frame);
    for (int ch = 0; ch < N_CH; ch++) Serial.printf(",%d", mv[ch]);
    Serial.println();
  } else if (mode == USB_BINARY) {
    Serial.write(f, sizeof f);
  } else {
    Serial1.write(f, sizeof f);
  }
  frame++;
}
