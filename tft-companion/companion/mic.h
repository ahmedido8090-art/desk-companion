// Push to talk: while the button is held the LED lights up and the INMP441's
// sound is sent to the PC. Runs on its own core, so drawing never interrupts it.
//
// Sent over serial, mixed with the normal text lines:
//   A5 5A 'S'                          recording starts
//   A5 5A 'D' length(2, low first) ... 16 kHz, 16-bit, mono sound
//   A5 5A 'E'                          recording ends
#pragma once
#include <ESP_I2S.h>

const int MIC_SCK = 26, MIC_WS = 25, MIC_SD = 33;  // L/R of the mic goes to GND
const int BUTTON_PIN = 27;                         // other leg to GND
const int LED_PIN = 32;

const int MIC_RATE = 16000;
const int MIC_SHIFT = 14;         // lower = louder (14 half, 12 double)
const int MIC_FRAMES = 256;         // 16 ms per packet
const unsigned long TAIL_MS = 300;  // keeps listening a moment after release
const unsigned long MAX_RECORD_MS = 10000;
const unsigned long DEBOUNCE_MS = 30;

I2SClass mic;
volatile bool micRecording = false;
volatile unsigned long micStarted = 0;  // counts up with every recording
volatile unsigned long micStopped = 0;

void sendMarker(char type) {
  uint8_t marker[3] = {0xA5, 0x5A, (uint8_t)type};
  Serial.write(marker, sizeof(marker));
}

void micTask(void *) {
  static int32_t raw[MIC_FRAMES * 2];  // left/right pairs, the mic is the left
  static uint8_t packet[5 + MIC_FRAMES * 2];
  bool held = false, lastRead = false, mustRelease = false;
  unsigned long changed = 0, released = 0, began = 0;

  for (;;) {
    size_t bytes = mic.readBytes((char *)raw, sizeof(raw));
    if (bytes == 0) vTaskDelay(1);
    unsigned long now = millis();

    bool down = digitalRead(BUTTON_PIN) == LOW;
    if (down != lastRead) {
      lastRead = down;
      changed = now;
    } else if (now - changed >= DEBOUNCE_MS) {
      held = down;
    }
    if (!held) mustRelease = false;
    digitalWrite(LED_PIN, held && !mustRelease);

    if (held && !mustRelease) {
      released = now;
      if (!micRecording) {
        micRecording = true;
        micStarted++;
        began = now;
        sendMarker('S');
      }
    }
    if (!micRecording) continue;

    int frames = bytes / 8;
    for (int i = 0; i < frames; i++) {
      int32_t s = constrain(raw[2 * i] >> MIC_SHIFT, -32768, 32767);
      packet[5 + 2 * i] = s & 0xFF;
      packet[6 + 2 * i] = (s >> 8) & 0xFF;
    }
    if (frames > 0) {
      int length = frames * 2;
      packet[0] = 0xA5;
      packet[1] = 0x5A;
      packet[2] = 'D';
      packet[3] = length & 0xFF;
      packet[4] = length >> 8;
      Serial.write(packet, 5 + length);  // one call, so text can't split it
    }

    bool tooLong = now - began >= MAX_RECORD_MS;
    if (tooLong || (!held && now - released >= TAIL_MS)) {
      sendMarker('E');
      micRecording = false;
      micStopped = now;
      if (tooLong) mustRelease = true;
    }
  }
}

void startMic() {
  pinMode(BUTTON_PIN, INPUT_PULLUP);
  pinMode(LED_PIN, OUTPUT);
  mic.setPins(MIC_SCK, MIC_WS, -1, MIC_SD);
  if (!mic.begin(I2S_MODE_STD, MIC_RATE, I2S_DATA_BIT_WIDTH_32BIT,
                 I2S_SLOT_MODE_STEREO)) {
    return;  // everything else keeps working without the mic
  }
  xTaskCreatePinnedToCore(micTask, "mic", 4096, nullptr, 3, nullptr, 0);
}
