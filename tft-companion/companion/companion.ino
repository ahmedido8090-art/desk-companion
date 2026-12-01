// TFT desk companion: shows Spotify lyrics sent by the PC, otherwise a chill face.
// Screen: 1.8" 128x160 ST7735 (SPI), used upright.
// Libraries: "Adafruit ST7735 and ST7789 Library", "Adafruit GFX Library",
//            "U8g2_for_Adafruit_GFX"

#include <SPI.h>
#include <Adafruit_GFX.h>
#include <Adafruit_ST7735.h>
#include <U8g2_for_Adafruit_GFX.h>
#include "mic.h"  // push to talk: button, LED and microphone
#include "poses.h"  // types for the capybara's movement

const int CS_PIN = 5;
const int DC_PIN = 21;   // "A0" on the screen
const int RST_PIN = 4;   // "RESET" on the screen
// SCK = GPIO 18 and SDA = GPIO 23 are the ESP32's hardware SPI pins.

// If colours or edges look wrong, try another one:
// INITR_BLACKTAB, INITR_GREENTAB, INITR_REDTAB
#define SCREEN_TYPE INITR_BLACKTAB
const int ROTATION = 2;  // upright; 0 turns it by 180 degrees

const int SCREEN_W = 128;
const int SCREEN_H = 160;

// colours (RGB565)
const uint16_t BLACK = 0x0000;
const uint16_t WHITE = 0xFFFF;
const uint16_t GREY = 0x8410;
const uint16_t DARK = 0x39E7;
const uint16_t GREEN = 0x1DCA;  // Spotify-like
const uint16_t PINK = 0xFB56;
const uint16_t CYAN = 0x5F1F;
const uint16_t YELLOW = 0xFEA0;

Adafruit_ST7735 tft(CS_PIN, DC_PIN, RST_PIN);
GFXcanvas16 canvas(SCREEN_W, SCREEN_H);  // draw here first, so nothing flickers
U8G2_FOR_ADAFRUIT_GFX text;

const unsigned long TIMEOUT_MS = 4000;  // no data this long -> back to the face
const unsigned long PAGE_MS = 2500;     // flip time for very long lyric lines
const unsigned long SLIDE_MS = 220;     // how long a word takes to glide in
const int SLIDE_PIXELS = 6;             // how far below its spot it starts
const int MAX_LINES = 12;
const int MAX_WORDS = 96;

const int COVER_SIZE = 88;  // must match COVER_SIZE in companion.py
const int COVER_PIXELS = COVER_SIZE * COVER_SIZE;
const int COVER_CHARS = 2 + 4 * COVER_PIXELS;  // "A\t" + 4 hex digits per pixel
const int RX_LIMIT = COVER_CHARS + 1;
const int TITLE_Y = 103;        // baseline of "song - artist" above the lyrics
const int BIG_COVER_SIZE = 120;  // used when there are no lyrics
const int BIG_TITLE_Y = 139;

uint16_t cover[COVER_PIXELS];
bool haveCover = false;
unsigned long coverAsked = 0;

char rx[RX_LIMIT + 1];
int rxLength = 0;

unsigned long shownAt[MAX_WORDS];  // when each word appeared, 0 = not yet

String title, lyric;
String clockText, dateText, activity;
int sunrise = 6 * 60, sunset = 18 * 60;  // minutes after midnight, sent by the PC
long songPos = 0, songLen = 0;      // seconds
long lineElapsed = 0, lineLen = 0;  // milliseconds, lineLen 0 = no karaoke
unsigned long lineReceived = 0;
bool playing = false;
unsigned long lastData = 0;
unsigned long titleStart = 0;
const unsigned long DANCE_MS = 3500;
unsigned long danceStart = 0;
unsigned long lyricStart = 0;

String wrapped[MAX_LINES];
int lineCount = 0;

// ---- colour theme, taken from the album cover ----
struct Rgb {
  float r, g, b;  // 0..255
};
Rgb themeAccent;  // title and progress bar
Rgb themeLyric;   // the same colour, much paler
Rgb themeDim;     // the same colour, much darker: lines and empty bar

uint16_t to565(const Rgb &c) { return tft.color565(c.r, c.g, c.b); }

// 0 gives `a`, 1 gives `b`
Rgb blend(const Rgb &a, const Rgb &b, float amount) {
  return {a.r + (b.r - a.r) * amount, a.g + (b.g - a.g) * amount,
          a.b + (b.b - a.b) * amount};
}

float brightness(const Rgb &c) { return 0.299f * c.r + 0.587f * c.g + 0.114f * c.b; }

void setTheme(const Rgb &accent) {
  themeAccent = accent;
  themeLyric = blend(accent, {255, 255, 255}, 0.65f);
  themeDim = blend({0, 0, 0}, accent, 0.28f);
}

// used until a cover arrives
void defaultTheme() {
  themeAccent = {24, 184, 82};  // Spotify-like green
  themeLyric = {255, 255, 255};
  themeDim = {57, 60, 57};
}

// Picks the most vivid colour that covers a fair part of the picture
void themeFromCover() {
  const int HUES = 12;
  float weight[HUES] = {0}, red[HUES] = {0}, green[HUES] = {0}, blue[HUES] = {0};
  for (int i = 0; i < COVER_PIXELS; i++) {
    int r = (cover[i] >> 11) * 255 / 31;
    int g = ((cover[i] >> 5) & 63) * 255 / 63;
    int b = (cover[i] & 31) * 255 / 31;
    int high = max(r, max(g, b));
    int chroma = high - min(r, min(g, b));
    if (high < 60 || chroma < 40) continue;  // black, white and greys don't count

    float hue;  // 0..6 around the colour wheel
    if (high == r) hue = (g - b) / (float)chroma;
    else if (high == g) hue = 2 + (b - r) / (float)chroma;
    else hue = 4 + (r - g) / (float)chroma;
    if (hue < 0) hue += 6;
    int bin = (int)(hue * HUES / 6) % HUES;

    weight[bin] += chroma;
    red[bin] += r * (float)chroma;
    green[bin] += g * (float)chroma;
    blue[bin] += b * (float)chroma;
  }

  int best = 0;
  for (int i = 1; i < HUES; i++) {
    if (weight[i] > weight[best]) best = i;
  }
  // hardly any colour (a black and white cover): go silver
  if (weight[best] < COVER_PIXELS * 3.0f) {
    setTheme({215, 215, 225});
    return;
  }

  Rgb c = {red[best] / weight[best], green[best] / weight[best],
           blue[best] / weight[best]};
  float scale = 255 / max(c.r, max(c.g, c.b));
  c = {c.r * scale, c.g * scale, c.b * scale};
  // blues and purples are still hard to read on black, so add some white
  const float READABLE = 135;
  float light = brightness(c);
  if (light < READABLE) {
    c = blend(c, {255, 255, 255}, (READABLE - light) / (255 - light));
  }
  setTheme(c);
}

int textWidth(const String &s) { return text.getUTF8Width(s.c_str()); }

void drawText(int x, int y, const String &s, uint16_t color) {
  text.setForegroundColor(color);
  text.drawUTF8(x, y, s.c_str());
}

void drawCentered(int y, const String &s, uint16_t color) {
  drawText((SCREEN_W - textWidth(s)) / 2, y, s, color);
}

int countWords(const String &line) {
  int count = line.length() ? 1 : 0;
  for (int i = 0; i < (int)line.length(); i++) {
    if (line[i] == ' ') count++;
  }
  return count;
}

// Number of bytes in the UTF-8 character that starts with c
int charLen(uint8_t c) {
  if (c < 0x80) return 1;
  if ((c & 0xE0) == 0xC0) return 2;
  if ((c & 0xF0) == 0xE0) return 3;
  return 4;
}

void addLine(const String &s, String *out, int maxLines, int &count) {
  if (count < maxLines) out[count++] = s;
}

// Word wraps s into `out`, returns the number of lines
int wrapText(const String &s, int width, String *out, int maxLines) {
  int count = 0;
  String line;
  int start = 0;
  while (start < (int)s.length()) {
    int space = s.indexOf(' ', start);
    if (space < 0) space = s.length();
    String word = s.substring(start, space);
    start = space + 1;
    if (word.length() == 0) continue;

    String candidate = line.length() ? line + " " + word : word;
    if (textWidth(candidate) <= width) {
      line = candidate;
      continue;
    }
    if (line.length()) addLine(line, out, maxLines, count);
    line = "";
    // split words that are wider than the screen
    for (int i = 0; i < (int)word.length();) {
      int n = charLen(word[i]);
      String ch = word.substring(i, i + n);
      if (textWidth(line + ch) > width) {
        addLine(line, out, maxLines, count);
        line = "";
      }
      line += ch;
      i += n;
    }
  }
  if (line.length()) addLine(line, out, maxLines, count);
  return count;
}

// Splits msg at tabs into exactly `count` fields; the last one takes the rest
bool splitFields(const String &msg, String *out, int count) {
  int start = 0;
  for (int i = 0; i < count - 1; i++) {
    int tab = msg.indexOf('\t', start);
    if (tab < 0) return false;
    out[i] = msg.substring(start, tab);
    start = tab + 1;
  }
  out[count - 1] = msg.substring(start);
  return true;
}

// the PC's answer to a voice command
const unsigned long ANSWER_MS = 3000;
const unsigned long LONG_ANSWER_MS = 15000;  // a Gemini answer, to read it
const unsigned long THINK_MS = 40000;  // give up waiting for an answer
String answer;
bool answerGood = false;
bool answerLong = false;
int answerLevel = -1;  // 0..100 draws a volume bar, -1 = no bar
unsigned long answeredAt = 0;       // 0 = nothing to show
unsigned long answeredRecording = 0;  // which recording has been answered

// Tab separated messages:
//   V  kind (0 failed, 1 done, 2 long answer, 3 volume)  text (empty = clear)
//      for volume the text is "percent label"
//   I clock  date  sunrise  sunset (minutes after midnight)  activity (may be empty)
//   P  title  position(s)  length(s)  line elapsed(ms)  line length(ms)  lyric
//      (an empty lyric means "no lyrics here": the cover is shown big)
//   A  album cover, 4 hex digits per pixel (belongs to the song in the last P)
// The board sends "?cover" back when it needs the cover.
int hexValue(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  return -1;
}

void handleCover() {
  if (rxLength != COVER_CHARS) return;  // damaged, it will be asked for again
  for (int i = 2; i < COVER_CHARS; i++) {
    if (hexValue(rx[i]) < 0) return;
  }
  for (int i = 0; i < COVER_PIXELS; i++) {
    const char *h = rx + 2 + 4 * i;
    cover[i] = (hexValue(h[0]) << 12) | (hexValue(h[1]) << 8) |
               (hexValue(h[2]) << 4) | hexValue(h[3]);
  }
  haveCover = true;
  themeFromCover();
  // receiving it pauses the screen, so give the dance its full time again
  if (millis() - danceStart < DANCE_MS) danceStart = millis();
}

void handleMessage() {
  if (rxLength >= 2 && rx[0] == 'A' && rx[1] == '\t') {
    handleCover();
    return;
  }
  if (rxLength > 600) return;  // too long to be a text message
  String msg(rx);
  String f[7];
  if (msg.startsWith("V\t") && splitFields(msg, f, 3)) {
    answerGood = f[1] == "1";
    answerLong = f[1] == "2";
    answer = f[2];
    answerLevel = -1;
    if (f[1] == "3") {
      answerGood = true;
      answerLevel = constrain((int)answer.toInt(), 0, 100);
      answer = answer.substring(answer.indexOf(' ') + 1);
    }
    answeredAt = answer.length() ? max(millis(), 1UL) : 0;
    answeredRecording = micStarted;
    return;
  }
  if (msg.startsWith("I\t") && splitFields(msg, f, 6)) {
    clockText = f[1];
    dateText = f[2];
    sunrise = f[3].toInt();
    sunset = f[4].toInt();
    activity = f[5];
    playing = false;
    lastData = millis();
    return;
  }
  if (!msg.startsWith("P\t") || !splitFields(msg, f, 7)) return;

  songPos = f[2].toInt();
  songLen = f[3].toInt();
  // the same text starting over (repeated line, or rewound) animates again
  bool restarted = f[4].toInt() < lineElapsed - 1500;
  if (restarted || f[6] != lyric || !playing) memset(shownAt, 0, sizeof(shownAt));
  lineElapsed = f[4].toInt();
  lineLen = f[5].toInt();
  lineReceived = millis();

  if (f[1] != title) {
    title = f[1];
    titleStart = millis();
    danceStart = millis();
    haveCover = false;  // the old cover belongs to the previous song
    defaultTheme();
    coverAsked = millis();  // the PC sends it by itself, give it a moment
  }
  if (f[6] != lyric) {
    lyric = f[6];
    lyricStart = millis();
    lineCount = wrapText(lyric, SCREEN_W - 4, wrapped, MAX_LINES);
  }
  playing = true;
  lastData = millis();
}

void readSerial() {
  unsigned long start = millis();
  uint8_t chunk[256];
  // A long message (a cover) is read to its end before drawing again, otherwise
  // the receive buffer overflows. The time limit covers a message that stops.
  while ((Serial.available() || rxLength > 600) && millis() - start < 1500) {
    int waiting = min(Serial.available(), (int)sizeof(chunk));
    if (waiting == 0) {
      delay(1);
      continue;
    }
    int count = Serial.read(chunk, waiting);
    for (int i = 0; i < count; i++) {
      char c = chunk[i];
      if (c == '\n') {
        rx[rxLength] = 0;
        handleMessage();
        rxLength = 0;
      } else if (c != '\r' && rxLength < RX_LIMIT) {
        rx[rxLength++] = c;
      }
    }
  }
}

void drawNote(int x, int y, uint16_t color) {
  canvas.fillCircle(x, y, 3, color);
  canvas.drawFastVLine(x + 3, y - 12, 12, color);
  canvas.drawLine(x + 3, y - 12, x + 8, y - 8, color);
}

// one colour channel of the point between four neighbouring cover pixels
// (fx and fy go from 0 to 255: how far towards the right and lower neighbours)
int mix4(int a, int b, int c, int d, int fx, int fy) {
  int top = a * (256 - fx) + b * fx;
  int bottom = c * (256 - fx) + d * fx;
  return (top * (256 - fy) + bottom * fy + 32768) >> 16;
}

// the cover stretched to size x size, smoothed so it doesn't look blocky
void drawStretchedCover(int left, int top, int size) {
  uint16_t *screen = canvas.getBuffer();
  const long step = ((COVER_SIZE - 1) * 256L) / (size - 1);
  for (int row = 0; row < size; row++) {
    long v = row * step;
    int y0 = v >> 8, fy = v & 255;
    int y1 = min(y0 + 1, COVER_SIZE - 1);
    for (int column = 0; column < size; column++) {
      long u = column * step;
      int x0 = u >> 8, fx = u & 255;
      int x1 = min(x0 + 1, COVER_SIZE - 1);
      uint16_t a = cover[y0 * COVER_SIZE + x0], b = cover[y0 * COVER_SIZE + x1];
      uint16_t c = cover[y1 * COVER_SIZE + x0], d = cover[y1 * COVER_SIZE + x1];
      int r = mix4(a >> 11, b >> 11, c >> 11, d >> 11, fx, fy);
      int g = mix4((a >> 5) & 63, (b >> 5) & 63, (c >> 5) & 63, (d >> 5) & 63, fx, fy);
      int blue = mix4(a & 31, b & 31, c & 31, d & 31, fx, fy);
      screen[(top + row) * SCREEN_W + left + column] = (r << 11) | (g << 5) | blue;
    }
  }
}

void drawCover(int size) {
  int x = (SCREEN_W - size) / 2;
  int y = 2;
  if (!haveCover) {
    canvas.drawRect(x, y, size, size, DARK);
    drawNote(x + size / 2 - 3, y + size / 2 + 6, GREY);
  } else if (size == COVER_SIZE) {
    canvas.drawRGBBitmap(x, y, cover, COVER_SIZE, COVER_SIZE);
  } else {
    drawStretchedCover(x, y, size);
  }
}

// "song - artist", scrolls if it doesn't fit
void drawTitle(int y) {
  int w = textWidth(title);
  if (w <= SCREEN_W) {
    drawCentered(y, title, to565(themeAccent));
  } else {
    int gap = 30;
    unsigned long t = millis() - titleStart;
    int offset = t < 1500 ? 0 : (int)(((t - 1500) / 40) % (w + gap));
    drawText(-offset, y, title, to565(themeAccent));
    drawText(-offset + w + gap, y, title, to565(themeAccent));
  }
  canvas.drawFastHLine(0, y + 5, SCREEN_W, to565(themeDim));
}

// fades the lyric colour in, from black (0) to full (1)
uint16_t shade(float amount) { return to565(blend({0, 0, 0}, themeLyric, amount)); }

// Draws the words of one line whose turn has come, each gliding up and fading in.
// `sung` is how far (in pixels) the singing has got within this line.
// `word` counts words across the whole lyric.
void drawWords(const String &line, int x, int baseline, long sung, int &word) {
  unsigned long now = millis();
  int start = 0;
  while (start < (int)line.length()) {
    int space = line.indexOf(' ', start);
    int end = space < 0 ? line.length() : space;
    int offset = textWidth(line.substring(0, start));  // fixed spot in the line
    if (word < MAX_WORDS) {
      if (shownAt[word] == 0 && offset <= sung) shownAt[word] = max(now, 1UL);
      if (shownAt[word] != 0) {
        float left = 1.0f - min((now - shownAt[word]) / (float)SLIDE_MS, 1.0f);
        int drop = round(SLIDE_PIXELS * left * left * left);  // slows as it lands
        drawText(x + offset, baseline + drop, line.substring(start, end),
                 shade(1.0f - 0.7f * left));
      }
    }
    word++;
    start = end + 1;
  }
}

// Lyric, 3 lines per page, appearing word by word
void drawLyricLines() {
  if (lineCount == 0) return;

  // estimate how many pixels of the whole lyric have been "sung"
  long sung = 0;
  if (lineLen > 0) {
    long total = 0;
    for (int i = 0; i < lineCount; i++) total += textWidth(wrapped[i]);
    long elapsed = lineElapsed + (long)(millis() - lineReceived);
    sung = (long)(total * constrain(elapsed / (float)lineLen, 0.0f, 1.0f));
  }

  int pages = (lineCount + 2) / 3;
  int page = 0;
  if (lineLen > 0) {
    // follow the singing
    long before = 0;
    for (int i = 0; i < lineCount; i++) {
      before += textWidth(wrapped[i]);
      page = i / 3;
      if (sung < before) break;
    }
  } else {
    page = min((int)((millis() - lyricStart) / PAGE_MS), pages - 1);
  }

  int first = page * 3;
  int word = 0;
  for (int i = 0; i < first; i++) {
    sung -= textWidth(wrapped[i]);
    word += countWords(wrapped[i]);
  }

  int shown = min(3, lineCount - first);
  int y = 121 + (3 - shown) * 7;
  for (int i = 0; i < shown; i++) {
    const String &s = wrapped[first + i];
    int w = textWidth(s);
    // x comes from the full line, so words don't move as more appear.
    // Messages without timing show all their words at once.
    drawWords(s, (SCREEN_W - w) / 2, y + i * 13, lineLen > 0 ? sung : 100000L, word);
    sung -= w;
  }
}

String formatTime(long seconds) {
  char buffer[12];
  snprintf(buffer, sizeof(buffer), "%ld:%02ld", seconds / 60, seconds % 60);
  return String(buffer);
}

// elapsed time, progress bar, song length
void drawSongTime() {
  String now = formatTime(songPos);
  String total = formatTime(songLen);
  text.setFont(u8g2_font_5x7_tr);
  int leftWidth = textWidth(now);
  int rightWidth = textWidth(total);
  drawText(1, 159, now, GREY);
  drawText(SCREEN_W - 1 - rightWidth, 159, total, GREY);
  int barX = leftWidth + 5;
  int barWidth = SCREEN_W - rightWidth - 5 - barX;
  canvas.fillRect(barX, 154, barWidth, 4, to565(themeDim));
  if (songLen > 0) {
    canvas.fillRect(barX, 154, barWidth * constrain(songPos, 0L, songLen) / songLen, 4,
                    to565(themeAccent));
  }
  text.setFont(u8g2_font_6x13_te);
}

// a hint of the cover's colour, strongest at the top and fading downwards
void drawPlayerBackground() {
  const float TOP_TINT = 0.30f, BOTTOM_TINT = 0.08f;  // 0 = black, 1 = full colour
  for (int y = 0; y < SCREEN_H; y++) {
    float tint = TOP_TINT + (BOTTOM_TINT - TOP_TINT) * y / (SCREEN_H - 1);
    canvas.drawFastHLine(0, y, SCREEN_W, to565(blend({0, 0, 0}, themeAccent, tint)));
  }
}

void drawLyrics() {
  drawPlayerBackground();
  if (lyric.length() == 0) {  // no lyrics at all (YouTube): a big cover instead
    drawCover(BIG_COVER_SIZE);
    drawTitle(BIG_TITLE_Y);
  } else {
    drawCover(COVER_SIZE);
    drawTitle(TITLE_Y);
    drawLyricLines();
  }
  drawSongTime();
}

// idle scene: a capybara on Cairo hours, under a sky that follows the sun
const int SLEEPING = 0;  // 02:00 - 07:59
const int MORNING = 1;   // 08:00 - 10:59, just woke up and still yawning
const int DAY = 2;       // 11:00 - sunset
const int EVENING = 3;   // sunset - 23:59, relaxed
const int SLEEPY = 4;    // 00:00 - 01:59

const int SKY_NIGHT = 0, SKY_DAWN = 1, SKY_DAY = 2, SKY_DUSK = 3;

const int EYES_CLOSED = 0, EYES_OPEN = 1, EYES_HALF = 2, EYES_HAPPY = 3;
const uint16_t FUR = 0xB3E9;
const uint16_t FUR_DARK = 0x82C6;
const uint16_t MUZZLE = 0x7AA7;
const uint16_t BELLY = 0xD50E;
const uint16_t DARK_BROWN = 0x3923;
const uint16_t BLUSH = 0xF430;
const uint16_t YUZU = 0xFD23;
const uint16_t YUZU_SHINE = 0xFEEF;
const uint16_t LEAF = 0x5D69;
const uint16_t SHADOW = 0x2B66;
const uint16_t CUSHION = 0x6B37;
const uint16_t CUSHION_SHADE = 0x4A31;
const uint16_t MOON = 0xFF31;
const uint16_t LAVENDER = 0xBE5F;

void fillOval(int cx, int cy, int rx, int ry, uint16_t color) {
  for (int dy = -ry; dy <= ry; dy++) {
    float k = dy / (ry + 0.5f);
    int half = rx * sqrtf(1 - k * k) + 0.5f;
    canvas.drawFastHLine(cx - half, cy + dy, 2 * half + 1, color);
  }
}

// minutes after midnight, or -1 without a fresh time from the PC
int minuteNow() {
  if (clockText.length() < 5 || millis() - lastData > TIMEOUT_MS) return -1;
  return clockText.toInt() * 60 + clockText.substring(3).toInt();
}

int currentMood() {
  // without a fresh time from the PC the capybara just sleeps
  int now = minuteNow();
  if (now < 0) return SLEEPING;
  if (now < 2 * 60) return SLEEPY;
  if (now < 8 * 60) return SLEEPING;
  if (now < 11 * 60) return MORNING;
  if (now < sunset) return DAY;
  return EVENING;
}

int currentSky() {
  int now = minuteNow();
  if (now < 0 || now < sunrise - 30 || now >= sunset + 30) return SKY_NIGHT;
  if (now < sunrise + 75) return SKY_DAWN;
  if (now < sunset - 60) return SKY_DAY;
  return SKY_DUSK;
}

void drawSun(int x, int y, uint16_t color, bool rays) {
  canvas.fillCircle(x, y, 8, color);
  if (!rays) return;
  for (int i = 0; i < 8; i++) {
    float angle = i * PI / 4;
    canvas.drawLine(x + round(cos(angle) * 11), y + round(sin(angle) * 11),
                    x + round(cos(angle) * 14), y + round(sin(angle) * 14), color);
  }
}

void drawCloud(int x, int y, uint16_t color) {
  fillOval(x, y + 3, 13, 4, color);
  canvas.fillCircle(x - 4, y, 5, color);
  canvas.fillCircle(x + 4, y - 1, 6, color);
}

void drawSky() {
  int sky = currentSky();
  // colour at the top and at the horizon, one row per kind of sky
  const uint8_t colors[][6] = {{8, 14, 52, 3, 5, 20},
                               {90, 120, 200, 250, 170, 130},
                               {60, 140, 230, 150, 205, 245},
                               {60, 40, 110, 220, 100, 80}};
  const uint8_t *c = colors[sky];
  for (int y = 0; y < 100; y++) {
    float mix = min(y / 70.0f, 1.0f);
    float light = y < 70 ? 1.0f : (100 - y) / 30.0f;  // fades to black
    canvas.drawFastHLine(0, y, SCREEN_W,
                         tft.color565((c[0] + (c[3] - c[0]) * mix) * light,
                                      (c[1] + (c[4] - c[1]) * mix) * light,
                                      (c[2] + (c[5] - c[2]) * mix) * light));
  }

  bool night = sky == SKY_NIGHT;
  if (night) {
    // crescent moon: one circle with a second one cut out of it
    for (int dy = -10; dy <= 10; dy++) {
      for (int dx = -10; dx <= 10; dx++) {
        if (dx * dx + dy * dy <= 105 && (dx - 6) * (dx - 6) + (dy + 4) * (dy + 4) > 90) {
          canvas.drawPixel(106 + dx, 17 + dy, MOON);
        }
      }
    }
  }

  const uint8_t stars[][2] = {{10, 10}, {30, 24}, {52, 8},  {76, 20},
                              {17, 43}, {118, 42}, {88, 6}};
  int starCount = night ? 7 : sky == SKY_DUSK ? 3 : 0;
  for (int i = 0; i < starCount; i++) {
    int x = stars[i][0], y = stars[i][1];
    // each one sparkles now and then, at its own moment
    if ((millis() + i * 900) % 4200 < 700) {
      canvas.drawFastHLine(x - 2, y, 5, GREY);
      canvas.drawFastVLine(x, y - 2, 5, GREY);
    }
    canvas.drawPixel(x, y, WHITE);
  }

  if (sky == SKY_DAWN) drawSun(106, 30, tft.color565(255, 210, 90), true);
  if (sky == SKY_DAY) drawSun(106, 17, tft.color565(255, 225, 60), true);
  if (sky == SKY_DUSK) drawSun(108, 40, tft.color565(255, 140, 60), false);

  if (sky == SKY_DAWN || sky == SKY_DAY) {
    uint16_t cloud = sky == SKY_DAY ? WHITE : tft.color565(255, 225, 215);
    // slowly drift to the right and come back in from the left
    drawCloud((int)((millis() / 400 + 44) % 170) - 20, 16, cloud);
    drawCloud((int)((millis() / 600 + 94) % 170) - 20, 30, cloud);
  }
}

// The capybara is drawn side-on. Sideways positions are measured from capyX and
// mirrored when it faces left; capyLift raises the whole animal for a hop.
const char *const PET_NAME = "Mayoy";  // the capybara
int capyX = 60;
int capyDir = 1;  // 1 = facing right, -1 = facing left
int capyLift = 0;
const int GROUND_Y = 83;

int sideX(int dx) { return capyX + capyDir * dx; }

void part(int dx, int y, int rx, int ry, uint16_t color) {
  fillOval(sideX(dx), y - capyLift, rx, ry, color);
}

void partLine(int dx1, int y1, int dx2, int y2, uint16_t color) {
  canvas.drawLine(sideX(dx1), y1 - capyLift, sideX(dx2), y2 - capyLift, color);
}

void partDot(int dx, int y, uint16_t color) {
  canvas.drawPixel(sideX(dx), y - capyLift, color);
}

void partBox(int dx, int y, int w, int h, int r, uint16_t color) {
  int left = capyDir > 0 ? sideX(dx) : sideX(dx) - w + 1;
  canvas.fillRoundRect(left, y - capyLift, w, h, r, color);
}

// from `top` down to a paw resting at height `foot`
void drawLeg(int dx, int top, int footDx, int foot, uint16_t color) {
  for (int w = -3; w <= 3; w++) partLine(dx + w, top, footDx + w, foot - 2, color);
  part(footDx + 1, foot - 2, 4, 2, MUZZLE);
}

void drawFurMarks(int dx, int y) {
  const int8_t marks[][2] = {{-14, -5}, {-7, -8}, {-17, 2}, {-3, -3}, {-10, 0}};
  for (auto &m : marks) partLine(dx + m[0], y + m[1], dx + m[0] + 3, y + m[1], FUR_DARK);
}

void drawCapyEye(int dx, int y, int kind) {
  if (kind == EYES_OPEN || kind == EYES_HALF) {
    part(dx, y, 2, 3, DARK_BROWN);
    if (kind == EYES_OPEN) {  // sparkle
      partDot(dx, y - 2, WHITE);
      partDot(dx + 1, y - 2, WHITE);
      partDot(dx + 1, y - 1, WHITE);
      return;
    }
    for (int row = y - 3; row < y; row++) partLine(dx - 3, row, dx + 3, row, FUR);
    partLine(dx - 3, y, dx + 3, y, DARK_BROWN);  // heavy eyelid
    return;
  }
  // closed: curved down when asleep, curved up when happy
  for (int i = -3; i <= 3; i++) {
    int bend = (int)(2 * (1 - i * i / 9.0f) + 0.5f);
    int row = kind == EYES_HAPPY ? y + 1 - bend : y - 1 + bend;
    partDot(dx + i, row, DARK_BROWN);
    partDot(dx + i, row + 1, DARK_BROWN);
  }
}

void drawCapyHead(int hx, int hy, int eyes, float yawn) {
  int twitch = millis() % 5300 < 180 ? 1 : 0;  // ear flick

  part(hx - 3, hy - 12, 3, 4, FUR_DARK);             // far ear
  partBox(hx - 13, hy - 11, 28, 23, 9, FUR);         // skull
  partBox(hx + 3, hy - 8, 18, 20, 7, FUR);           // long blunt snout
  partBox(hx + 11, hy - 6, 11, 17, 5, MUZZLE);       // muzzle
  part(hx - 9, hy - 11 + twitch, 4, 4, FUR_DARK);    // near ear
  part(hx - 9, hy - 11 + twitch, 2, 2, BLUSH);
  partDot(hx + 18, hy - 3, DARK_BROWN);              // nostril
  partDot(hx + 18, hy - 2, DARK_BROWN);
  partDot(hx + 17, hy - 3, DARK_BROWN);

  drawCapyEye(hx + 2, hy - 3, eyes);
  part(hx, hy + 3, 3, 2, BLUSH);

  if (yawn > 0.15f) {
    int open = 1 + round(yawn * 3);
    part(hx + 15, hy + 5 + open, 4, open, DARK_BROWN);
    if (open > 2) part(hx + 15, hy + 4 + open * 3 / 2, 2, 1, BLUSH);  // tongue
  } else {
    partLine(hx + 18, hy + 2, hx + 18, hy + 5, DARK_BROWN);
    partLine(hx + 18, hy + 5, hx + 13, hy + 7, DARK_BROWN);
  }

  // a little orange balanced on top
  part(hx + 2, hy - 16, 5, 5, YUZU);
  partDot(hx, hy - 18, YUZU_SHINE);
  part(hx + 5, hy - 21, 3, 1, LEAF);
}

// ---- poses ----
// Walking is the starting point; sit, stretch and loaf say how far (0..1) Mayoy
// has moved into each of the other poses, so one can glide into the next.
int headX = 13, headY = 52;  // where the head was last drawn, for headsets etc.

float clip01(float v) { return v < 0 ? 0 : v > 1 ? 1 : v; }

float ease(float k) {
  k = clip01(k);
  return k * k * (3 - 2 * k);
}

// 0 -> 1 -> 0, easing in at `start` and out before `end`
float during(float t, float start, float end, float ramp) {
  return ease((t - start) / ramp) * ease((end - t) / ramp);
}

// one number of the pose, given its value in each of the four
int posed(const Shape &s, float walk, float sit, float stretch, float loaf) {
  return lroundf(walk + (sit - walk) * s.sit + (stretch - walk) * s.stretch +
                 (loaf - walk) * s.loaf);
}

// How one paw moves over a step (phase 0..1). On the ground it slides back
// exactly as fast as Mayoy goes forward, then it lifts and swings ahead.
const float PAW_REACH = 3;
const float STEP_LENGTH = 4 * PAW_REACH;  // ground covered by one full step

void pawStep(float phase, float weight, int &swing, int &raise) {
  phase -= floorf(phase);
  if (phase < 0.5f) {
    swing = lroundf(PAW_REACH * (1 - 4 * phase) * weight);
    raise = 0;
    return;
  }
  float k = (phase - 0.5f) * 2;
  swing = lroundf(PAW_REACH * (2 * ease(k) - 1) * weight);
  raise = lroundf(sinf(k * PI) * 3 * weight);
}

// breath: 0..2 pixels. headDrop moves just the head. stride: 0 still .. 1 walking.
void drawPose(const Shape &s, float gait, float stride, int breath, int eyes, float yawn,
              int headDrop) {
  int bob = fabsf(sinf(gait * 2 * PI)) * 1.5f * stride;
  bool lying = s.loaf > 0.5f, sitting = s.sit > 0.5f, stretched = s.stretch > 0.5f;

  // walking legs, behind the body: two far ones (darker), then two near ones
  const int hips[] = {-15, 9, -21, 3};
  const float offsets[] = {0.5f, 0, 0, 0.5f};
  for (int i = 0; i < 4 && !lying; i++) {
    bool front = i == 1 || i == 3;
    if (sitting) continue;  // sitting: back legs folded away, front ones drawn later
    if (stretched && (front || i == 2)) continue;  // i == 2 goes over the body
    int swing, raise;
    pawStep(gait + offsets[i], stride, swing, raise);
    int top = posed(s, hips[i], hips[i], i == 0 ? -19 : -26, hips[i]);
    drawLeg(top, posed(s, 68 - bob, 68, 66, 68), top + swing, GROUND_Y - raise,
            i < 2 ? FUR_DARK : FUR);
  }

  // the long slope of the back when stretching
  if (s.stretch > 0.05f) {
    for (int i = 0; i <= 10; i++) {
      part(posed(s, -9, -9, -16 + 2 * i, -9), posed(s, 63, 63, 62 + i, 63), 12,
           posed(s, 10, 10, 12 - i / 3, 10), FUR);
    }
  }
  // rump and chest: one oval when walking, two when sitting up
  part(posed(s, -9, -13, -17, -9), posed(s, 63 - bob, 71, 62, 65 - breath),
       posed(s, 24, 17, 14, 28), posed(s, 14, 12, 13, 14 + breath), FUR);
  part(posed(s, -9, -1, -17, -9), posed(s, 63 - bob, 63 - breath / 2, 62, 65 - breath),
       posed(s, 24, 13, 14, 28), posed(s, 14, 17 + breath / 2, 13, 14 + breath), FUR);
  if (s.stretch < 0.5f) {  // belly
    part(posed(s, -6, 3, -15, -4), posed(s, 72 - bob, 69, 72, 74), posed(s, 17, 7, 8, 20),
         posed(s, 4, 11, 2, 4), BELLY);
  }
  drawFurMarks(posed(s, -9, -8, -12, -9), posed(s, 63 - bob, 70, 61, 65 - breath));
  if (stretched) drawLeg(posed(s, -21, -21, -26, -21), 66, posed(s, -21, -21, -26, -21), GROUND_Y, FUR);

  if (s.sit > 0.1f) {  // folded back leg and the two front legs
    part(-8, 80, lroundf(10 * s.sit), 3, MUZZLE);
    if (sitting) {
      drawLeg(posed(s, 9, 3, 9, 9), posed(s, 68, 66, 68, 68), posed(s, 9, 4, 9, 9), GROUND_Y,
              FUR_DARK);
      drawLeg(posed(s, 3, 9, 3, 3), posed(s, 68, 66, 68, 68), posed(s, 3, 10, 3, 3), GROUND_Y,
              FUR);
    }
  }
  if (lying) part(-22, 74, 9, 5, FUR_DARK);  // tucked-in back leg
  if (stretched) {
    drawLeg(posed(s, 9, 9, 9, 9), posed(s, 68, 68, 77, 68), posed(s, 9, 9, 29, 9), GROUND_Y,
            FUR_DARK);
  }

  headX = posed(s, 13, 5, 13, 14);
  headY = posed(s, 52 - bob, 46 - breath / 2, 64, 58) + headDrop;
  drawCapyHead(headX, headY, eyes, yawn);

  if (stretched) {  // the near front paw reaches out under the chin
    drawLeg(posed(s, 3, 3, 13, 3), posed(s, 68, 68, 79, 68), posed(s, 3, 3, 36, 3),
            GROUND_Y + 1, FUR_DARK);
  }
  if (lying) {  // front paws
    part(13, 78, 6, 3, MUZZLE);
    part(25, 78, 5, 2, MUZZLE);
  }
}

float approach(float from, float to, float step) {
  return from < to ? min(from + step, to) : max(from - step, to);
}

// Draws the act, gliding there from whatever was on screen before, so a change of
// mood or activity is a movement and not a jump. Turning round takes a little hop.
void showMayoy(const Act &act, bool shadow) {
  static Shape shape;
  static float x, lift, turning = 1;
  static int facing = 1;
  static unsigned long last = 0;
  const float TURN_MS = 260;

  unsigned long now = millis();
  bool fresh = last == 0 || now - last > 500;  // was off screen: start over
  float dt = fresh ? 0 : min((float)(now - last), 100.0f);
  last = now;
  if (fresh) {
    shape = act.shape;
    x = act.x;
    lift = act.lift;
    facing = act.facing;
    turning = 1;
  }
  shape.sit = approach(shape.sit, act.shape.sit, dt / 350);
  shape.stretch = approach(shape.stretch, act.shape.stretch, dt / 350);
  shape.loaf = approach(shape.loaf, act.shape.loaf, dt / 350);
  x += (act.x - x) * (1 - expf(-dt / 110));
  lift += (act.lift - lift) * (1 - expf(-dt / 40));

  if (turning >= 1 && act.facing != facing) turning = 0;
  float hop = 0;
  if (turning < 1) {
    float before = turning;
    turning = min(turning + dt / TURN_MS, 1.0f);
    if (before < 0.5f && turning >= 0.5f) facing = -facing;  // flips at the top
    hop = sinf(turning * PI) * 4;
  }

  capyX = lroundf(x);
  capyDir = facing;
  if (shadow) fillOval(capyX, GROUND_Y, 26 - lroundf((lift + hop) / 2), 2, SHADOW);
  capyLift = lroundf(lift + hop);
  drawPose(shape, act.gait, act.stride, act.breath, act.eyes, act.yawn, act.headDrop);
}

// open, with a quick half-shut-half either side of each blink
int blinking(unsigned long now) {
  uint32_t slot = now / 3400;
  uint32_t hash = slot * 2654435761u;
  long t = (long)(now % 3400) - (long)((hash >> 8) % 2200);
  if ((hash >> 4) % 4 == 0 && t >= 320) t -= 320;  // now and then a double blink
  if (t < 0 || t >= 220) return EYES_OPEN;
  return t >= 60 && t < 160 ? EYES_CLOSED : EYES_HALF;
}

// 0..2 pixels, slow
int breathing(unsigned long now, unsigned long period) {
  return lroundf(1 - cosf((now % period) * 2 * PI / period));
}

void drawGrass() {
  float dim = currentSky() == SKY_NIGHT ? 0.4f : 1.0f;
  for (int y = 76; y < 96; y++) {
    float light = dim * (y < 86 ? 1.0f : (96 - y) / 10.0f);
    canvas.drawFastHLine(0, y, SCREEN_W, tft.color565(70 * light, 160 * light, 70 * light));
  }
  const uint8_t flowers[][2] = {{9, 80}, {27, 87}, {104, 86}, {119, 79}};
  for (auto &f : flowers) {
    fillOval(f[0], f[1], 2, 2, WHITE);
    canvas.drawPixel(f[0], f[1], YUZU);
  }
}

void drawButterfly(int x, int y) {
  int wing = 1 + lroundf(2 * fabs(sin(millis() / 90.0)));  // flapping
  fillOval(x - wing, y - 1, wing, 3, PINK);
  fillOval(x + wing, y - 1, wing, 3, PINK);
  canvas.drawFastVLine(x, y - 3, 6, DARK_BROWN);
}

// What it does while up and about, in order, then starts over
const int WALK = 0, SIT = 1, STRETCH = 2, CHASE = 3;
const Step ROUTINE[] = {
    {WALK, 6000, 32, 86, 1},    {SIT, 5000, 86, 86, 1},   {WALK, 5000, 86, 42, -1},
    {STRETCH, 4500, 42, 42, 1}, {CHASE, 7000, 42, 76, 1}, {SIT, 4000, 76, 76, -1},
    {WALK, 6000, 76, 32, -1},
};

// share of the way covered, speeding up and slowing down; `speed` is 0..1
float travel(float t, float length, float &speed) {
  const float RAMP = 700;
  float cruise = 1 / (length - RAMP);
  if (t < RAMP) {
    speed = t / RAMP;
    return cruise * t * t / (2 * RAMP);
  }
  if (t > length - RAMP) {
    float left = max(length - t, 0.0f);
    speed = left / RAMP;
    return 1 - cruise * left * left / (2 * RAMP);
  }
  speed = 1;
  return cruise * (t - RAMP / 2);
}

// walking from one side of the step to the other, taking `length` ms
void walkAlong(Act &act, const Step &step, float t, float length) {
  float speed;
  float share = travel(min(t, length), length, speed);
  act.x = step.from + (step.to - step.from) * share;
  act.gait = abs(step.to - step.from) * share / STEP_LENGTH;
  act.stride = clip01(speed * 1.6f);
}

void drawRoutine(int mood) {
  unsigned long now = millis();
  unsigned long total = 0;
  for (auto &step : ROUTINE) total += step.ms;
  unsigned long left = now % total;
  int index = 0;
  while (left >= ROUTINE[index].ms) left -= ROUTINE[index++].ms;
  const Step &step = ROUTINE[index];
  float t = left, ms = step.ms;

  Act act;
  act.x = step.from;
  act.facing = step.facing;
  act.eyes = blinking(now);
  bool butterfly = false;
  int flyX = 0, flyY = 0;

  if (step.action == WALK) {
    walkAlong(act, step, t, ms);
  } else if (step.action == SIT) {
    act.shape.sit = during(t, 0, ms - 150, 450);
    act.breath = breathing(now, 2600);
    // yawns in the morning, looks pleased later in the day
    if (mood == MORNING) act.yawn = during(t, 1200, 3200, 700);
    else if (t > ms * 0.62f && t < ms - 500) act.eyes = EYES_HAPPY;
    if (act.yawn > 0.3f) act.eyes = EYES_CLOSED;
  } else if (step.action == STRETCH) {
    act.shape.stretch = during(t, 150, ms - 150, 900);
    if (t > 1500 && t < 2900) act.x += lroundf(sinf(t / 70));  // a little wiggle
    if (act.shape.stretch > 0.4f) act.eyes = EYES_CLOSED;
    if (mood == MORNING) act.yawn = during(t, 1200, 3500, 800);
  } else {
    // follows the butterfly, crouches, pounces, misses
    walkAlong(act, step, t, 4600);
    act.shape.stretch = 0.4f * during(t, 4500, 5200, 300);
    if (t > 4700 && t < 5100) act.x += lroundf(sinf(t / 45));
    if (t >= 5100 && t < 5800) {
      float k = (t - 5100) / 700;
      act.lift = sinf(k * PI) * 12;
      act.x = step.to + 6 * ease(k);
    } else if (t >= 5800) {
      act.x = step.to + 6 - 6 * ease((t - 5800) / 1000);
      act.headDrop = lroundf(3 * during(t, 5800, 6200, 180));  // lands
    }
    if (t > 6100) act.eyes = EYES_HAPPY;

    // it flies in, stays just ahead, and gets away
    float bx = min((float)(act.x + 40 + sin(now / 430.0) * 6), 122.0f);
    float by = 32 + sin(now / 210.0) * 7;
    float come = ease(t / 900);
    bx = 136 + (bx - 136) * come;
    float gone = ease((t - 5100) / 1500);
    bx += (112 - bx) * gone;
    by += (-12 - by) * gone;
    butterfly = true;
    flyX = lroundf(bx);
    flyY = lroundf(by);
  }

  drawGrass();
  showMayoy(act, true);
  if (butterfly) drawButterfly(flyX, flyY);
}

void drawCapybara(int mood) {
  unsigned long now = millis();
  if (mood == MORNING || mood == DAY) {
    drawRoutine(mood);
    return;
  }

  fillOval(64, 80, 52, 8, CUSHION_SHADE);
  fillOval(64, 78, 52, 7, CUSHION);
  Act act;
  act.shape.loaf = 1;

  if (mood == EVENING) {
    act.breath = breathing(now, 4000);
    act.eyes = blinking(now);
    if (now % 9000 > 6000) {
      act.eyes = EYES_HAPPY;
      act.headDrop = lroundf(during(now % 9000, 6000, 9000, 600));
    }
    showMayoy(act, false);
  } else if (mood == SLEEPY) {
    act.breath = breathing(now, 4200);
    act.yawn = during(now % 11000, 0, 2200, 800);
    act.eyes = blinking(now) == EYES_CLOSED ? EYES_CLOSED : EYES_HALF;
    act.headDrop = 2;
    // the head sinks as it dozes off, then jerks back up
    float t = now % 7000;
    if (t > 4200 && t < 6600) {
      float k = ease((t - 4200) / 2000);
      act.headDrop = 2 + lroundf(4 * k);
      if (k > 0.35f) act.eyes = EYES_CLOSED;
    } else if (t >= 6600) {
      act.eyes = EYES_OPEN;
      act.headDrop = 1;
    }
    if (act.yawn > 0.3f) act.eyes = EYES_CLOSED;
    showMayoy(act, false);
  } else {
    act.breath = breathing(now, 4800);
    act.eyes = EYES_CLOSED;
    act.headDrop = 8 - act.breath / 2;
    showMayoy(act, false);
    // "z z z" drifting up towards the moon
    for (int i = 0; i < 3; i++) {
      unsigned long t = (now + i * 1400) % 4200;
      text.setFont(t < 2100 ? u8g2_font_5x7_tr : u8g2_font_6x13_te);
      drawText(90 + t / 400, 46 - t / 160, "z", LAVENDER);
    }
    text.setFont(u8g2_font_6x13_te);
  }
}

// ---- reactions to what you're doing on the PC ----
const int NOTHING = 0, GAMING = 1, CODING = 2, WORKING = 3, WATCHING = 4, CHATTING = 5,
          PICKING = 6, BROWSING = 7;
const unsigned long SETTLE_MS = 1500;  // ignores quick switches between windows

const uint16_t GEAR = 0x3188;
const uint16_t PURPLE = 0x7AD9;
const uint16_t SILVER = 0xAD57;
const uint16_t RED = 0xE1E7;
const uint16_t POPCORN = 0xFF52;

// matches how the texts from activity.py on the PC begin
bool startsWithAny(const String &what, const char *const *beginnings, int count) {
  for (int i = 0; i < count; i++) {
    if (what.startsWith(beginnings[i])) return true;
  }
  return false;
}

#define STARTS(what, list) startsWithAny(what, list, sizeof(list) / sizeof(list[0]))

int reactionFor(const String &what) {
  static const char *const games[] = {"playing", "in the League", "in the Riot"};
  static const char *const code[] = {"coding", "in the terminal", "modding"};
  static const char *const work[] = {"writing", "working", "making", "taking",
      "editing", "designing", "drawing", "building", "reading", "studying",
      "emailing", "planning"};
  static const char *const watch[] = {"watching"};
  static const char *const chat[] = {"chatting", "in a ", "recording", "streaming"};
  static const char *const music[] = {"picking a song", "listening"};
  static const char *const browse[] = {"browsing", "scrolling", "asking", "checking",
      "downloading", "unzipping", "looking", "doing", "picking", "tweaking",
      "tuning", "setting", "lowering", "remote"};
  if (STARTS(what, games)) return GAMING;
  if (STARTS(what, code)) return CODING;
  if (STARTS(what, work)) return WORKING;
  if (STARTS(what, watch)) return WATCHING;
  if (STARTS(what, chat)) return CHATTING;
  if (STARTS(what, music)) return PICKING;
  if (STARTS(what, browse)) return BROWSING;
  return NOTHING;
}

int currentReaction() {
  static int shown = NOTHING, wanted = NOTHING;
  static unsigned long since = 0;
  bool fresh = clockText.length() && millis() - lastData <= TIMEOUT_MS;
  int latest = fresh ? reactionFor(activity) : NOTHING;
  if (latest != wanted) {
    wanted = latest;
    since = millis();
  }
  if (millis() - since >= SETTLE_MS) shown = wanted;
  return shown;
}

void drawHeadset(int hx, int hy, bool mic) {
  for (int o = 0; o < 2; o++) {
    partLine(hx - 9, hy - 8 + o, hx - 4, hy - 13 + o, GEAR);
    partLine(hx - 4, hy - 13 + o, hx + 9, hy - 12 + o, GEAR);
  }
  part(hx - 8, hy - 3, 5, 7, GEAR);
  part(hx - 8, hy - 3, 2, 4, PURPLE);
  if (mic) {
    partLine(hx - 6, hy + 3, hx + 2, hy + 10, GEAR);
    partLine(hx + 2, hy + 10, hx + 9, hy + 10, GEAR);
    part(hx + 10, hy + 10, 2, 2, GEAR);
  }
}

void drawGlasses(int hx, int hy) {
  canvas.drawCircle(sideX(hx + 2), hy - 3 - capyLift, 6, GEAR);
  partLine(hx - 4, hy - 4, hx - 8, hy - 7, GEAR);
  partLine(hx + 8, hy - 4, hx + 13, hy - 5, GEAR);
}

void drawLaptop(bool code) {
  unsigned long now = millis();
  partBox(20, 79, 29, 4, 1, SILVER);
  for (int o = 0; o < 10; o++) {
    partLine(44 + o, 80, 53 + o, 56, o == 0 || o > 7 ? SILVER : GEAR);
  }
  partLine(43, 79, 52, 56, LAVENDER);  // light from the screen
  part(24, 77 + (now / 140 % 2), 6, 3, MUZZLE);  // typing paw
  if (code) {
    int rise = now / 120 % 18;
    drawText(sideX(32), 42 - rise, "</>", LAVENDER);
  }
}

void drawController() {
  unsigned long now = millis();
  int shake = now % 2600 < 700 ? (int)(now / 80 % 2) : 0;  // an intense moment
  partBox(14, 66 + shake, 25, 12, 5, PURPLE);
  partLine(18, 71 + shake, 24, 71 + shake, WHITE);  // d-pad
  partLine(21, 68 + shake, 21, 74 + shake, WHITE);
  part(31, 69 + shake, 1, 1, now / 200 % 2 ? RED : YUZU);  // buttons
  part(34, 73 + shake, 1, 1, LAVENDER);
  part(15, 76 + shake, 5, 3, MUZZLE);  // paws
  part(36, 76 + shake, 4, 3, MUZZLE);
}

void drawPopcorn() {
  canvas.fillRect(sideX(25), 66, 19, GROUND_Y - 65, WHITE);
  for (int a = 27; a <= 39; a += 6) canvas.fillRect(sideX(a), 66, 3, GROUND_Y - 65, RED);
  const uint8_t pile[][2] = {{26, 64}, {30, 62}, {35, 63}, {40, 62},
                             {43, 65}, {33, 59}, {38, 59}};
  for (auto &p : pile) {
    part(p[0], p[1], 3, 3, POPCORN);
    partDot(p[0] - 1, p[1] - 1, WHITE);
  }
  // every few seconds a piece hops into its mouth
  unsigned long t = millis() % 2800;
  if (t < 500) {
    float k = t / 500.0f;
    part(31 - 6 * k, 58 - 5 * k - sin(k * PI) * 14, 2, 2, POPCORN);
  }
  part(23, 74, 5, 3, MUZZLE);
}

void drawSpeechBubble() {
  partBox(22, 10, 37, 20, 8, WHITE);
  canvas.fillTriangle(sideX(28), 29, sideX(36), 29, sideX(26), 36, WHITE);
  int active = millis() / 300 % 4;
  for (int i = 0; i < 3; i++) part(31 + 9 * i, i == active ? 17 : 20, 2, 2, GEAR);
}

void drawFloatingNotes() {
  for (int i = 0; i < 2; i++) {
    unsigned long t = (millis() + i * 1100) % 2200;
    int x = (i == 0 ? 10 : 108) + (int)round(sin(t / 250.0) * 4);
    drawNote(x, 56 - (int)(t / 55), i == 0 ? YUZU : LAVENDER);
  }
}

// sitting up, for reactions and voice commands
Act sittingAct(float x) {
  Act act;
  act.shape.sit = 1;
  act.x = x;
  act.eyes = blinking(millis());
  act.breath = breathing(millis(), 2600);
  return act;
}

// sitting down with whatever fits the activity, at any time of day
void drawReaction(int reaction, int mood) {
  unsigned long now = millis();
  bool laptop = reaction == CODING || reaction == WORKING || reaction == BROWSING;
  Act act = sittingAct(laptop ? 46 : reaction == PICKING ? 54 : 50);

  bool late = mood == SLEEPING || mood == SLEEPY;
  if (late && act.eyes == EYES_OPEN) act.eyes = EYES_HALF;
  if ((reaction == WATCHING || reaction == PICKING) && now % 7000 > 4500) act.eyes = EYES_HAPPY;

  drawGrass();
  showMayoy(act, true);

  const int hx = headX, hy = headY;
  if (reaction == GAMING) {
    drawHeadset(hx, hy, true);
    drawController();
  } else if (reaction == CODING || reaction == WORKING) {
    drawGlasses(hx, hy);
    drawLaptop(reaction == CODING);
  } else if (reaction == BROWSING) {
    drawLaptop(false);  // no glasses: just looking around
  } else if (reaction == WATCHING) {
    drawPopcorn();
  } else if (reaction == CHATTING) {
    drawSpeechBubble();
  } else {
    drawHeadset(hx, hy, false);
    drawFloatingNotes();
  }
}

// a new song: dance before the lyrics appear
void drawDance(int mood) {
  unsigned long now = millis();
  drawGrass();
  Act act;
  act.x = 64 + sin(now / 400.0) * 8;
  act.facing = now / 700 % 2 ? 1 : -1;
  act.lift = fabs(sin(now / 170.0)) * 6;
  act.gait = (now % 500) / 500.0f;
  act.stride = 1;
  act.eyes = EYES_HAPPY;
  showMayoy(act, true);
  drawHeadset(headX, headY, false);
  capyLift = 0;
  drawFloatingNotes();
}

void drawClock() {
  // only while the PC is sending, so it never shows a stale time
  if (clockText.length() == 0 || millis() - lastData > TIMEOUT_MS) return;

  // shown as 12-hour; clockText stays 24-hour because the moods depend on it
  int hour = clockText.toInt();
  String shown = String(hour % 12 ? hour % 12 : 12) + clockText.substring(2);
  const char *half = hour < 12 ? "AM" : "PM";
  text.setFont(u8g2_font_logisoso32_tn);
  int timeWidth = textWidth(shown);
  text.setFont(u8g2_font_6x13_te);
  int left = (SCREEN_W - timeWidth - 3 - textWidth(half)) / 2;
  drawText(left + timeWidth + 3, 124, half, GREY);
  text.setFont(u8g2_font_logisoso32_tn);
  drawText(left, 124, shown, WHITE);
  text.setFont(u8g2_font_6x13_te);
  drawCentered(140, dateText, GREY);

  if (activity.length()) {
    if (textWidth(activity) > SCREEN_W) text.setFont(u8g2_font_5x7_tf);
    drawCentered(156, activity, LAVENDER);
    text.setFont(u8g2_font_6x13_te);
  }
}

// ---- voice commands ----
const int VOICE_NONE = 0, LISTENING = 1, THINKING = 2, ANSWERED = 3;

int voiceState() {
  if (micRecording) return LISTENING;
  if (answeredRecording != micStarted) {
    return millis() - micStopped < THINK_MS ? THINKING : VOICE_NONE;
  }
  unsigned long showFor = answerLong ? LONG_ANSWER_MS : ANSWER_MS;
  if (answeredAt && millis() - answeredAt < showFor) return ANSWERED;
  return VOICE_NONE;
}

// Gemini's short answer, using the whole screen
void drawLongAnswer() {
  const int TOP = 29, LINE = 12, FIT = 11;
  text.setFont(u8g2_font_6x13_te);
  drawCentered(11, "Gemini says", CYAN);
  canvas.drawFastHLine(0, 16, SCREEN_W, DARK);
  String lines[MAX_LINES];
  int count = min(wrapText(answer, SCREEN_W - 4, lines, MAX_LINES), FIT);
  for (int i = 0; i < count; i++) drawText(2, TOP + i * LINE, lines[i], WHITE);
  // a bar that runs out as the time to read does
  unsigned long gone = min(millis() - answeredAt, LONG_ANSWER_MS);
  canvas.fillRect(0, 158, SCREEN_W - SCREEN_W * gone / LONG_ANSWER_MS, 2, LAVENDER);
}

// the capybara listens with a headset on; takes over the screen for a moment
void drawVoice(int state, int mood) {
  unsigned long now = millis();
  if (state == ANSWERED && answerLong) {
    drawLongAnswer();
    return;
  }
  drawSky();
  drawGrass();
  Act act = sittingAct(50);
  if (state == ANSWERED) {
    act.eyes = answerGood ? EYES_HAPPY : EYES_HALF;
    if (answerGood) act.lift = fabs(sin(now / 170.0)) * 5;
  }
  showMayoy(act, true);
  drawHeadset(headX, headY, true);
  capyLift = 0;

  text.setFont(u8g2_font_6x13_te);
  if (state == LISTENING) {
    drawCentered(116, String(PET_NAME) + " is listening", WHITE);
    for (int i = 0; i < 9; i++) {  // bouncing sound bars
      int h = 3 + abs(sin(now / 130.0 + i * 1.7)) * 20;
      canvas.fillRoundRect(31 + 8 * i, 142 - h / 2, 4, h, 2, CYAN);
    }
  } else if (state == THINKING) {
    drawCentered(116, String(PET_NAME) + " is thinking", WHITE);
    int active = now / 300 % 3;
    for (int i = 0; i < 3; i++) {
      canvas.fillCircle(52 + 12 * i, i == active ? 137 : 141, 3, LAVENDER);
    }
  } else if (answerLevel >= 0) {
    String lines[MAX_LINES];
    int count = min(wrapText(answer, SCREEN_W - 4, lines, MAX_LINES), 2);
    for (int i = 0; i < count; i++) drawCentered(116 + i * 13, lines[i], WHITE);
    canvas.drawRoundRect(12, 140, 104, 12, 4, GREY);
    if (answerLevel > 0) {
      canvas.fillRoundRect(14, 142, max(answerLevel, 4), 8, 3, to565({80, 230, 120}));
    }
  } else {
    String lines[MAX_LINES];
    int count = min(wrapText(answer, SCREEN_W - 4, lines, MAX_LINES), 3);
    int y = 124 + (3 - count) * 7;
    for (int i = 0; i < count; i++) {
      drawCentered(y + i * 14, lines[i], answerGood ? to565({80, 230, 120}) : YUZU);
    }
  }
}

// asks the PC for the cover, in case it was lost or the board restarted
void requestCover() {
  if (haveCover || millis() - coverAsked < 2000) return;
  coverAsked = millis();
  Serial.println("?cover");
}

void setup() {
  Serial.setRxBufferSize(16384);
  Serial.setTxBufferSize(4096);
  Serial.begin(460800);  // must match BAUD in companion.py
  startMic();

  tft.initR(SCREEN_TYPE);
  tft.setSPISpeed(27000000);
  tft.setRotation(ROTATION);
  tft.fillScreen(BLACK);
  defaultTheme();

  text.begin(canvas);
  text.setFontMode(1);  // letters don't paint a background
  text.setFont(u8g2_font_6x13_te);  // includes accented letters
}

void loop() {
  readSerial();
  if (playing && millis() - lastData > TIMEOUT_MS) playing = false;

  canvas.fillScreen(BLACK);
  int voice = voiceState();
  if (voice != VOICE_NONE) {
    drawVoice(voice, currentMood());
  } else if (playing && millis() - danceStart < DANCE_MS) {
    requestCover();
    int mood = currentMood();
    drawSky();
    drawDance(mood);
    drawTitle(TITLE_Y);
    drawCentered(135, "new song!", WHITE);
  } else if (playing) {
    requestCover();
    drawLyrics();
  } else {
    int mood = currentMood();
    int reaction = currentReaction();
    drawSky();
    if (reaction == NOTHING) drawCapybara(mood);
    else drawReaction(reaction, mood);
    drawClock();
  }
  tft.drawRGBBitmap(0, 0, canvas.getBuffer(), SCREEN_W, SCREEN_H);
  readSerial();
}
