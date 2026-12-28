// The board's decisions, tried on this computer:
//   g++ -std=c++17 -Wall -Wextra -fsanitize=address,undefined boards/test/logic_test.cpp -o /tmp/logic && /tmp/logic
#include "../components/chairframe/logic.h"

#include <cstddef>
#include <iostream>
#include <vector>

using namespace chairframe_logic;

static int faults = 0;
static int checks = 0;
#define SAME(got, want) \
  do { \
    checks++; \
    if (!((got) == (want))) { \
      faults++; \
      std::cout << __LINE__ << ": " #got " is not " #want "\n"; \
    } \
  } while (0)

static bool is(Plan p, Do what, uint32_t sleep) { return p.what == what && p.sleep == sleep; }

int main() {
  const std::string E = "\"3f1c0a\"";
  // Answers, as docs/boards-protocol.md has them
  SAME(is(decide(200, "86123", E, 90000, 0, 0), Do::DRAW, 86123), true);
  SAME(is(decide(304, "86123", "", 0, 0, 0), Do::KEEP, 86123), true);
  SAME(is(decide(503, "600", "", 30, 0, 0), Do::KEEP, 600), true);
  SAME(is(decide(409, "3600", "", 30, 5, 0), Do::KEEP, 3600), true);
  // The panel rests for three minutes
  SAME(is(decide(200, "86123", E, 90000, 0, 42), Do::LATER, 42), true);
  SAME(is(decide(304, "86123", "", 0, 0, 42), Do::KEEP, 86123), true);
  // No answer, or one that makes no sense: 10 minutes, 30, then every hour
  SAME(is(decide(0, "", "", 0, 0, 0), Do::RETRY, 600), true);
  SAME(is(decide(0, "", "", 0, 1, 0), Do::RETRY, 1800), true);
  SAME(is(decide(0, "", "", 0, 2, 0), Do::RETRY, 3600), true);
  SAME(is(decide(0, "", "", 0, 255, 0), Do::RETRY, 3600), true);
  SAME(is(decide(200, "", E, 90000, 0, 0), Do::RETRY, 600), true);
  SAME(is(decide(200, "soon", E, 90000, 0, 0), Do::RETRY, 600), true);
  SAME(is(decide(200, "600", E, 0, 0, 0), Do::RETRY, 600), true);
  SAME(is(decide(200, "600", E, PICTURE_MAX + 1, 0, 0), Do::RETRY, 600), true);
  SAME(is(decide(200, "600", "", 90000, 0, 0), Do::RETRY, 600), true);
  SAME(is(decide(200, "600", std::string(64, 'a'), 90000, 0, 0), Do::RETRY, 600), true);

  SAME(parse_sleep("0"), 60u);
  SAME(parse_sleep("99001"), 99000u);
  SAME(parse_sleep("9999999999999"), 0u);
  SAME(parse_sleep("-5"), 0u);
  SAME(parse_sleep("60.5"), 0u);

  SAME(rest_left(0, 5), 0u);
  SAME(rest_left(1000, 1000), 180u);
  SAME(rest_left(1000, 1179), 1u);
  SAME(rest_left(1000, 1180), 0u);
  SAME(rest_left(1000, 20), 0u);  // the clock began again

  // Drawing and waiting for people do not make the board wake later
  SAME(sleep_left(86123, 100, 130), 86093u);
  SAME(sleep_left(600, 100, 900), 10u);
  SAME(sleep_left(600, 900, 100), 600u);

  SAME(server_address(" 192.168.1.13 "), "http://192.168.1.13:8090");
  SAME(server_address("192.168.1.13:80/"), "http://192.168.1.13:80");
  SAME(server_address("http://box.local"), "http://box.local:8090");
  SAME(server_address("http://box.local/frames/"), "http://box.local/frames");
  SAME(server_address("https://frames.example"), "https://frames.example");
  SAME(server_address("[fe80::1]"), "http://[fe80::1]:8090");
  SAME(server_address("[fe80::1]:81"), "http://[fe80::1]:81");
  SAME(server_address("  "), "");
  SAME(server_address("http://"), "");

  Question q{"http://s:8090", "chairframe-a1b2c3", "Emmas rom & kjøkken", 800, 480, 80, 128, Why::TIMER, 86123};
  SAME(page_url(q), "http://s:8090/api/page?device=chairframe-a1b2c3&size=800x480&inks=six&why=timer&slept=86123"
                    "&battery=80&ppi=128&name=Emmas%20rom%20%26%20kj%C3%B8kken");
  q.why = Why::BUTTON;
  q.battery = -1;
  q.ppi = 0;
  q.name = "";
  SAME(page_url(q), "http://s:8090/api/page?device=chairframe-a1b2c3&size=800x480&inks=six&why=button");

  SAME(battery_percent(4.2f), 100);
  SAME(battery_percent(3.8f), 50);
  SAME(battery_percent(3.2f), 0);
  SAME(battery_percent(0.0f), -1);
  SAME(battery_percent(5.0f), -1);
  SAME(battery_percent(0.0f / 0.0f), -1);
  for (int mv = 3000, last = 0; mv < 4500; mv++) {
    const int now = battery_percent(mv / 1000.0f);
    SAME(now >= last && now <= 100, true);
    last = now;
  }

  // Memory: kept through a sleep, thrown away when it is noise or half written
  Memory m;
  memset(&m, 0xA5, sizeof(m));
  SAME(recall(m), false);
  SAME(m.failures, 0);
  strcpy(m.etag, E.c_str());
  m.told = 86123;
  seal(m);
  SAME(recall(m), true);
  SAME(std::string(m.etag), E);
  m.told = 1;
  SAME(recall(m), false);
  SAME(m.etag[0], 0);

  // A whole PNG, one cut off, one of another size
  std::vector<uint8_t> png = {0x89, 'P', 'N', 'G', 13, 10, 26, 10, 0, 0, 0, 13, 'I', 'H', 'D', 'R', 0, 0, 3, 0x20, 0, 0, 1, 0xE0};
  png.resize(100);
  for (uint8_t b : {0, 0, 0, 0, 'I' + 0, 'E' + 0, 'N' + 0, 'D' + 0, 0xAE, 0x42, 0x60, 0x82})
    png.push_back(b);
  SAME(whole_png(png.data(), png.size(), 800, 480), true);
  SAME(whole_png(png.data(), png.size(), 480, 800), false);
  SAME(whole_png(png.data(), png.size() - 1, 800, 480), false);
  SAME(whole_png(png.data(), 5, 800, 480), false);

  std::cout << checks << " checks, " << faults << " wrong\n";
  return faults != 0;
}
