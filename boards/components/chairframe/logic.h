// What a board decides, apart from everything that needs a board: so it can be tried on any computer.
// The rules are those of docs/boards-protocol.md.
#pragma once

#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>

namespace chairframe_logic {

// The makers of these panels ask for at least three minutes from one refresh to the next.
static const uint32_t PANEL_REST = 180;
static const uint32_t SLEEP_MIN = 60;
static const uint32_t SLEEP_MAX = 99000;
// A page of 1200x1600 with 4 bits per pixel is 960 kB before it is packed.
static const size_t PICTURE_MAX = 1536 * 1024;

enum class Why : uint8_t { TIMER, BUTTON, POWER };

inline const char *why_text(Why why) {
  return why == Why::TIMER ? "timer" : why == Why::BUTTON ? "button" : "power";
}

// What the board remembers while it sleeps. It lies in memory that keeps its content through sleep and a crash, but
// not without power, so it carries a sum that tells whether it can be trusted.
struct Memory {
  uint32_t magic;
  char etag[64];          // the picture on the panel, as the server named it; empty when not known
  uint32_t refreshed_at;  // the board's own clock when the panel was last refreshed; 0 when not known
  uint32_t told;          // the X-Sleep-Seconds it sleeps for now; 0 when it sleeps for another reason
  uint8_t failures;       // times in a row without a usable answer
  uint8_t next_why;       // why the next wake by the clock happens: TIMER, or BUTTON for one put off
  uint8_t awake;          // 1 while awake: still 1 at a start means the last one ended in a crash
  uint8_t setup_shown;    // the panel shows how to set the board up
  uint32_t sum;
};

static const uint32_t MEMORY_MAGIC = 0x43465231;  // "CFR1"

inline uint32_t sum_of(const Memory &m) {
  uint32_t h = 2166136261u;
  const uint8_t *p = reinterpret_cast<const uint8_t *>(&m);
  for (size_t i = 0; i < offsetof(Memory, sum); i++)
    h = (h ^ p[i]) * 16777619u;
  return h;
}

inline void seal(Memory &m) { m.sum = sum_of(m); }

// Makes the memory usable. False when there was nothing to remember.
inline bool recall(Memory &m) {
  if (m.magic == MEMORY_MAGIC && m.sum == sum_of(m) && memchr(m.etag, 0, sizeof(m.etag)) != nullptr)
    return true;
  memset(&m, 0, sizeof(m));
  m.magic = MEMORY_MAGIC;
  seal(m);
  return false;
}

// After no usable answer: 10 minutes, then 30, then every hour.
inline uint32_t pause_after(uint8_t failures) { return failures <= 1 ? 600 : failures == 2 ? 1800 : 3600; }

// The seconds in X-Sleep-Seconds, inside the limits; 0 when it is not a whole number.
inline uint32_t parse_sleep(const std::string &text) {
  if (text.empty() || text.size() > 9)
    return 0;
  uint32_t n = 0;
  for (char c : text) {
    if (c < '0' || c > '9')
      return 0;
    n = n * 10 + (c - '0');
  }
  return n < SLEEP_MIN ? SLEEP_MIN : n > SLEEP_MAX ? SLEEP_MAX : n;
}

// Seconds until the panel may be refreshed again.
inline uint32_t rest_left(uint32_t refreshed_at, uint32_t now) {
  if (refreshed_at == 0 || now < refreshed_at || now - refreshed_at >= PANEL_REST)
    return 0;
  return PANEL_REST - (now - refreshed_at);
}

enum class Do : uint8_t {
  DRAW,   // fetch the picture and refresh, then sleep
  KEEP,   // leave the panel as it is and sleep
  LATER,  // there is a new picture, but the panel must rest first: ask again after `sleep`
  RETRY,  // no usable answer: keep the page and ask again after `sleep`
};

struct Plan {
  Do what;
  uint32_t sleep;
};

// What to do with an answer. `status` is 0 when none came.
inline Plan decide(int status, const std::string &sleep_text, const std::string &etag, size_t length, uint8_t failures,
                   uint32_t rest) {
  const uint32_t sleep = parse_sleep(sleep_text);
  const uint8_t failed = failures < 255 ? failures + 1 : 255;
  if (status == 0 || sleep == 0)
    return {Do::RETRY, pause_after(failed)};
  if (status != 200)
    return {Do::KEEP, sleep};
  if (length == 0 || length > PICTURE_MAX || etag.empty() || etag.size() >= sizeof(Memory::etag))
    return {Do::RETRY, pause_after(failed)};
  if (rest > 0)
    return {Do::LATER, rest};
  return {Do::DRAW, sleep};
}

// Sleep counts from the answer, so the time spent drawing or waiting for people is taken off.
inline uint32_t sleep_left(uint32_t sleep, uint32_t answered_at, uint32_t now) {
  const uint32_t used = now >= answered_at ? now - answered_at : 0;
  return used + 10 >= sleep ? 10 : sleep - used;
}

// "192.168.1.13" as people type it becomes "http://192.168.1.13:8090". Empty when there is nothing in it.
inline std::string server_address(const std::string &typed) {
  std::string s;
  for (char c : typed) {
    if (static_cast<unsigned char>(c) > ' ')
      s += c;
  }
  while (!s.empty() && s.back() == '/')
    s.pop_back();
  if (s.empty() || s == "http:" || s == "https:")
    return "";
  const size_t scheme = s.find("://");
  if (scheme != std::string::npos && s.compare(0, scheme, "http") != 0)
    return s;  // https with its own port, or something the request will refuse
  const std::string rest = scheme == std::string::npos ? s : s.substr(scheme + 3);
  const bool has_port = rest.find(':', rest[0] == '[' ? rest.find(']') : 0) != std::string::npos;
  return "http://" + rest + (has_port || rest.find('/') != std::string::npos ? "" : ":8090");
}

inline std::string url_encode(const std::string &text) {
  std::string out;
  char hex[4];
  for (char c : text) {
    if ((c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || strchr("-_.~", c)) {
      out += c;
    } else {
      snprintf(hex, sizeof(hex), "%%%02X", static_cast<unsigned char>(c));
      out += hex;
    }
  }
  return out;
}

// Percent left in a lithium cell from its voltage at rest; -1 when that cannot be a battery.
inline int battery_percent(float volts) {
  static const float STEPS[][2] = {{4.15f, 100}, {4.05f, 90}, {3.97f, 80}, {3.90f, 70}, {3.84f, 60}, {3.80f, 50},
                                   {3.77f, 40},  {3.73f, 30}, {3.69f, 20}, {3.60f, 10}, {3.30f, 0}};
  if (!(volts > 2.5f && volts < 4.6f))
    return -1;
  if (volts >= STEPS[0][0])
    return 100;
  for (size_t i = 1; i < sizeof(STEPS) / sizeof(STEPS[0]); i++) {
    if (volts >= STEPS[i][0]) {
      const float part = (volts - STEPS[i][0]) / (STEPS[i - 1][0] - STEPS[i][0]);
      return static_cast<int>(STEPS[i][1] + part * (STEPS[i - 1][1] - STEPS[i][1]) + 0.5f);
    }
  }
  return 0;
}

struct Question {
  std::string server, device, name;
  int width, height, battery, ppi;
  Why why;
  uint32_t slept;
};

inline std::string page_url(const Question &q) {
  std::string url = q.server + "/api/page?device=" + q.device + "&size=" + std::to_string(q.width) + "x" +
                    std::to_string(q.height) + "&inks=six&why=" + why_text(q.why);
  if (q.why == Why::TIMER && q.slept > 0)
    url += "&slept=" + std::to_string(q.slept);
  if (q.battery >= 0)
    url += "&battery=" + std::to_string(q.battery);
  if (q.ppi > 0)
    url += "&ppi=" + std::to_string(q.ppi);
  if (!q.name.empty())
    url += "&name=" + url_encode(q.name);
  return url;
}

// Whether these bytes are a whole PNG of exactly this size. A page that was cut off must never reach the panel.
inline bool whole_png(const uint8_t *data, size_t length, uint32_t width, uint32_t height) {
  static const uint8_t START[] = {0x89, 'P', 'N', 'G', 0x0D, 0x0A, 0x1A, 0x0A, 0, 0, 0, 13, 'I', 'H', 'D', 'R'};
  static const uint8_t END[] = {0, 0, 0, 0, 'I', 'E', 'N', 'D', 0xAE, 0x42, 0x60, 0x82};
  if (length < sizeof(START) + 17 + sizeof(END) || memcmp(data, START, sizeof(START)) != 0 ||
      memcmp(data + length - sizeof(END), END, sizeof(END)) != 0)
    return false;
  auto number = [data](size_t at) {
    return static_cast<uint32_t>(data[at]) << 24 | data[at + 1] << 16 | data[at + 2] << 8 | data[at + 3];
  };
  return number(16) == width && number(20) == height;
}

}  // namespace chairframe_logic
