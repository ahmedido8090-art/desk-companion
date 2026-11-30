// OLED desk companion: shows Spotify lyrics sent by the PC, otherwise a chill face.
// Needs the "U8g2" library (Arduino IDE -> Library Manager).

#include <Wire.h>
#include <U8g2lib.h>

// 0.96" screens are usually SSD1306. Most 1.3" screens are SH1106.
// If the picture is shifted or has noise on one edge, swap which line is commented.
U8G2_SSD1306_128X64_NONAME_F_HW_I2C oled(U8G2_R0, U8X8_PIN_NONE);
// U8G2_SH1106_128X64_NONAME_F_HW_I2C oled(U8G2_R0, U8X8_PIN_NONE);

const int SDA_PIN = 21;
const int SCL_PIN = 22;

const unsigned long TIMEOUT_MS = 4000;  // no data this long -> back to the face
const unsigned long PAGE_MS = 2500;     // flip time for very long lyric lines
const int MAX_LINES = 12;
const int MAX_WORDS = 96;
const unsigned long SLIDE_MS = 220;  // how long a word takes to glide in
const int SLIDE_PIXELS = 10;         // how far below its spot it starts

unsigned long shownAt[MAX_WORDS];    // when each word appeared, 0 = not yet

int countWords(const String &line) {
  int count = line.length() ? 1 : 0;
  for (int i = 0; i < (int)line.length(); i++) {
    if (line[i] == ' ') count++;
  }
  return count;
}

const unsigned long COVER_MS = 4000;  // how long the cover shows for a new song
const int RX_LIMIT = 1100;

uint8_t cover[512];  // 64x64, one bit per pixel
bool haveCover = false;
unsigned long coverStart = 0;

String rx;
String title, lyric;
String clockText, dateText, activity;
long songPos = 0, songLen = 0;     // seconds
long lineElapsed = 0, lineLen = 0;  // milliseconds, lineLen 0 = no karaoke
unsigned long lineReceived = 0;
bool playing = false;
unsigned long lastData = 0;
unsigned long titleStart = 0;
unsigned long lyricStart = 0;

String wrapped[MAX_LINES];
int lineCount = 0;

int textWidth(const String &s) { return oled.getUTF8Width(s.c_str()); }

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

// Word wraps text into `out`, returns the number of lines
int wrapText(const String &text, int width, String *out, int maxLines) {
  int count = 0;
  String line;
  int start = 0;
  while (start < (int)text.length()) {
    int space = text.indexOf(' ', start);
    if (space < 0) space = text.length();
    String word = text.substring(start, space);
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

// Tab separated messages:
//   I  clock  date  activity (may be empty)
//   P  title  position(s)  length(s)  line elapsed(ms)  line length(ms)  lyric
//   A  album cover, 1024 hex digits (belongs to the song in the last P)
int hexValue(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  return -1;
}

void handleCover(const String &msg) {
  if (msg.length() != 2 + 2 * sizeof(cover)) return;  // damaged, wait for a resend
  uint8_t decoded[sizeof(cover)];
  for (int i = 0; i < (int)sizeof(cover); i++) {
    int high = hexValue(msg[2 + 2 * i]);
    int low = hexValue(msg[3 + 2 * i]);
    if (high < 0 || low < 0) return;
    decoded[i] = high * 16 + low;
  }
  memcpy(cover, decoded, sizeof(cover));
  if (!haveCover) coverStart = millis();
  haveCover = true;
}

void handleMessage(const String &msg) {
  if (msg.startsWith("A\t")) {
    handleCover(msg);
    return;
  }
  String f[7];
  if (msg.startsWith("I\t") && splitFields(msg, f, 4)) {
    clockText = f[1];
    dateText = f[2];
    activity = f[3];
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
    haveCover = false;  // the old cover belongs to the previous song
  }
  if (f[6] != lyric) {
    lyric = f[6];
    lyricStart = millis();
    lineCount = wrapText(lyric, 128, wrapped, MAX_LINES);
  }
  playing = true;
  lastData = millis();
}

void readSerial() {
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n') {
      handleMessage(rx);
      rx = "";
    } else if (c != '\r' && rx.length() < RX_LIMIT) {
      rx += c;
    }
  }
}

void drawLyricLines();
void drawSongTime();

bool showCover() {
  if (!haveCover) return false;
  return millis() - coverStart < COVER_MS || lyric == "~ ~ ~" ||
         lyric.startsWith("~ no lyrics");
}

// cover on the left, song title and artist on the right
void drawCover() {
  oled.drawXBM(0, 0, 64, 64, cover);
  int split = title.lastIndexOf(" - ");  // the heading is "song - artist"
  String song = split < 0 ? title : title.substring(0, split);
  String artist = split < 0 ? String() : title.substring(split + 3);

  String lines[3];
  int count = wrapText(song, 62, lines, 3);
  for (int i = 0; i < count; i++) oled.drawUTF8(66, 11 + i * 12, lines[i].c_str());

  count = wrapText(artist, 62, lines, 2);
  oled.drawHLine(66, 39, 20);
  for (int i = 0; i < count; i++) oled.drawUTF8(66, 51 + i * 12, lines[i].c_str());
}

void drawLyrics() {
  if (showCover()) {
    drawCover();
    return;
  }

  // title bar, scrolls if it doesn't fit
  int w = textWidth(title);
  if (w <= 128) {
    oled.drawUTF8((128 - w) / 2, 10, title.c_str());
  } else {
    int gap = 30;
    unsigned long t = millis() - titleStart;
    int offset = t < 1500 ? 0 : (int)(((t - 1500) / 40) % (w + gap));
    oled.drawUTF8(-offset, 10, title.c_str());
    oled.drawUTF8(-offset + w + gap, 10, title.c_str());
  }
  oled.drawHLine(0, 13, 128);

  drawLyricLines();
  drawSongTime();
}

// Draws the words of one line whose turn has come, each gliding up into place.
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
        // clipping makes the word rise out of its own row
        oled.setClipWindow(0, baseline - 11, 128, baseline + 3);
        oled.drawUTF8(x + offset, baseline + drop, line.substring(start, end).c_str());
        oled.setMaxClipWindow();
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
  int y = 26 + (3 - shown) * 7;
  for (int i = 0; i < shown; i++) {
    const String &s = wrapped[first + i];
    int w = textWidth(s);
    int x = (128 - w) / 2;
    int baseline = y + i * 14;
    // x comes from the full line, so words don't move as more appear.
    // Messages without timing show all their words at once.
    drawWords(s, x, baseline, lineLen > 0 ? sung : 100000L, word);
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
  oled.setFont(u8g2_font_5x7_tr);
  int leftWidth = oled.getStrWidth(now.c_str());
  int rightWidth = oled.getStrWidth(total.c_str());
  oled.drawStr(0, 64, now.c_str());
  oled.drawStr(128 - rightWidth, 64, total.c_str());
  int barX = leftWidth + 4;
  int barWidth = 128 - rightWidth - 4 - barX;
  oled.drawFrame(barX, 59, barWidth, 4);
  if (songLen > 0) {
    oled.drawBox(barX, 59, barWidth * constrain(songPos, 0L, songLen) / songLen, 4);
  }
  oled.setFont(u8g2_font_6x13_te);
}

void drawClock() {
  // only while the PC is sending, so it never shows a stale time
  if (clockText.length() == 0 || millis() - lastData > TIMEOUT_MS) return;

  if (activity.length()) {
    // activity line, with a small clock and date underneath
    if (textWidth(activity) > 128) oled.setFont(u8g2_font_5x7_tf);
    oled.drawUTF8((128 - textWidth(activity)) / 2, 51, activity.c_str());
    oled.setFont(u8g2_font_5x7_tr);
    String bottom = clockText + "  " + dateText;
    oled.drawStr((128 - oled.getStrWidth(bottom.c_str())) / 2, 64, bottom.c_str());
    oled.setFont(u8g2_font_6x13_te);
    return;
  }

  oled.setFont(u8g2_font_logisoso16_tn);
  oled.drawStr((128 - oled.getStrWidth(clockText.c_str())) / 2, 55, clockText.c_str());
  oled.setFont(u8g2_font_5x7_tr);
  oled.drawStr((128 - oled.getStrWidth(dateText.c_str())) / 2, 64, dateText.c_str());
  oled.setFont(u8g2_font_6x13_te);
}

void drawNote(int x, int y) {
  oled.drawDisc(x, y, 2);
  oled.drawVLine(x + 2, y - 9, 9);
  oled.drawLine(x + 2, y - 9, x + 6, y - 6);
}

void drawFace() {
  unsigned long now = millis();
  int bob = round(sin(now / 450.0) * 3);
  int sway = round(sin(now / 900.0) * 4);
  int cx = 64 + sway;
  int cy = 18 + bob;  // upper part of the screen, clock goes below

  // every 16s the eyes open for a moment and look around
  unsigned long cycle = now % 16000;
  bool eyesOpen = cycle > 12000 && cycle < 14500;
  bool blink = cycle > 13000 && cycle < 13150;

  for (int side = -1; side <= 1; side += 2) {
    int ex = cx + side * 22;
    if (eyesOpen && !blink) {
      int look = cycle < 13000 ? -2 : 2;
      oled.drawDisc(ex + look, cy - 4, 5);
    } else if (blink) {
      oled.drawBox(ex - 7, cy - 4, 15, 2);
    } else {
      // happy closed eyes  ^ ^
      oled.drawCircle(ex, cy, 8, U8G2_DRAW_UPPER_LEFT | U8G2_DRAW_UPPER_RIGHT);
      oled.drawCircle(ex, cy + 1, 8, U8G2_DRAW_UPPER_LEFT | U8G2_DRAW_UPPER_RIGHT);
    }
  }

  // small smile
  oled.drawCircle(cx, cy + 8, 7, U8G2_DRAW_LOWER_LEFT | U8G2_DRAW_LOWER_RIGHT);
  oled.drawCircle(cx, cy + 9, 7, U8G2_DRAW_LOWER_LEFT | U8G2_DRAW_LOWER_RIGHT);

  // music notes floating up on both sides
  for (int i = 0; i < 2; i++) {
    unsigned long t = (now + i * 1800) % 3600;
    int y = 42 - (int)(t / 110);
    int x = (i == 0 ? 8 : 112) + (int)round(sin(t / 300.0) * 4);
    drawNote(x, y);
  }
}

void setup() {
  Serial.setRxBufferSize(2048);
  Serial.begin(115200);
  Wire.begin(SDA_PIN, SCL_PIN);
  oled.setBusClock(400000);
  oled.begin();
  oled.setFont(u8g2_font_6x13_te);  // includes accented letters
  rx.reserve(RX_LIMIT);
}

void loop() {
  readSerial();
  if (playing && millis() - lastData > TIMEOUT_MS) playing = false;

  oled.clearBuffer();
  if (playing) drawLyrics();
  else {
    drawFace();
    drawClock();
  }
  oled.sendBuffer();
}
