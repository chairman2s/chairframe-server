#pragma once

#include <functional>
#include <memory>
#include <string>

#include <pngle.h>

#include "esphome/components/deep_sleep/deep_sleep_component.h"
#include "esphome/components/display/display.h"
#include "esphome/components/epaper_spi/epaper_spi.h"
#include "esphome/components/http_request/http_request.h"
#include "esphome/components/qr_code/qr_code.h"
#include "esphome/components/text/text.h"
#include "esphome/components/text_sensor/text_sensor.h"
#include "esphome/core/component.h"
#include "logic.h"

namespace esphome::chairframe {

namespace cf = ::chairframe_logic;

/// Wakes, asks the server for its picture, draws it once and sleeps for as long as the server says.
class ChairFrame : public Component {
 public:
  void set_panel(epaper_spi::EPaperBase *panel) { this->panel_ = panel; }
  void set_http(http_request::HttpRequestComponent *http) { this->http_ = http; }
  void set_deep_sleep(deep_sleep::DeepSleepComponent *sleep) { this->sleep_ = sleep; }
  void set_server(text::Text *server) { this->server_ = server; }
  void set_name(text::Text *name) { this->name_ = name; }
  void set_status(text_sensor::TextSensor *status) { this->status_ = status; }
  void set_fonts(display::BaseFont *title, display::BaseFont *font) {
    this->title_font_ = title;
    this->font_ = font;
  }
  void set_qr(qr_code::QrCode *qr) { this->qr_ = qr; }
  void set_ppi(int ppi) { this->ppi_ = ppi; }
  void set_button_text(const char *text) { this->button_text_ = text; }
  void set_window(uint32_t ms) { this->window_ = ms; }
  void set_battery(std::function<float()> &&battery) { this->battery_ = std::move(battery); }

  void setup() override;
  void loop() override;
  void dump_config() override;
  // Once everything it uses is ready
  float get_setup_priority() const override { return setup_priority::LATE; }

  /// Ask at once; for the button while the board is awake.
  void fetch_now();

 protected:
  enum class State : uint8_t { CONNECT, ASK, DOWNLOAD, DECODE, REFRESH, IDLE, SETUP_REFRESH, ASLEEP };

  bool configured_() const;
  bool window_open_() const { return this->stay_awake_ && millis() < this->window_; }
  void say_(const std::string &text);
  void ask_();
  void download_();
  void decode_();
  void refresh_();
  void refreshed_();
  void failed_(const char *reason);
  /// The answer is dealt with. Sleep now, or stay for people while the board has just been switched on.
  void done_(uint32_t sleep, bool told, cf::Why next_why);
  void go_to_sleep_();
  void draw_setup_();
  void free_picture_();
  static void on_pixels_(pngle_t *pngle, uint32_t x, uint32_t y, uint32_t w, uint32_t h, const uint8_t rgba[4]);

  epaper_spi::EPaperBase *panel_{nullptr};
  http_request::HttpRequestComponent *http_{nullptr};
  deep_sleep::DeepSleepComponent *sleep_{nullptr};
  text::Text *server_{nullptr};
  text::Text *name_{nullptr};
  text_sensor::TextSensor *status_{nullptr};
  display::BaseFont *title_font_{nullptr};
  display::BaseFont *font_{nullptr};
  qr_code::QrCode *qr_{nullptr};
  std::function<float()> battery_{};
  const char *button_text_{""};
  int ppi_{0};
  uint32_t window_{600000};

  State state_{State::CONNECT};
  cf::Why why_{cf::Why::POWER};
  bool stay_awake_{false};
  bool offline_{false};  // the last try found no Wi-Fi
  uint32_t connect_from_{0};
  uint32_t slept_{0};
  int percent_{-1};

  std::shared_ptr<http_request::HttpContainer> answer_;
  std::string new_etag_;
  std::string new_day_;
  uint32_t new_sleep_{0};
  uint32_t answered_at_{0};
  uint32_t last_data_{0};
  uint8_t *picture_{nullptr};
  size_t length_{0};
  size_t at_{0};
  pngle_t *pngle_{nullptr};
  uint32_t pixels_{0};
  uint32_t refresh_from_{0};

  uint32_t next_ask_{0};    // while the window is open: the board's clock when to ask again
  uint32_t sleep_from_{0};  // the board's clock when the sleep it was told began
  uint32_t sleep_for_{0};   // 0: until someone presses the button
};

}  // namespace esphome::chairframe
