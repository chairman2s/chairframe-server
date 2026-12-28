#include "chairframe.h"

#include <cmath>
#include <ctime>

#include <esp_attr.h>
#include <esp_system.h>

#include "esphome/components/network/util.h"
#include "esphome/components/wifi/wifi_component.h"
#include "esphome/core/application.h"
#include "esphome/core/log.h"

namespace esphome::chairframe {

static const char *const TAG = "chairframe";

// Time to find the Wi-Fi and get an address. More would only empty the battery when the router is off.
static const uint32_t CONNECT_LIMIT = 45000;
// Work done in one go before the rest of the board gets its turn.
static const uint32_t SLICE = 40;
// The panel's driver gives up at 120 seconds. An update that took this long was not drawn.
static const uint32_t REFRESH_LIMIT = 115000;

static RTC_NOINIT_ATTR cf::Memory memory;  // NOLINT(cppcoreguidelines-avoid-non-const-global-variables)

// The board's own clock: seconds that go on through deep sleep. Never 0.
static uint32_t clock_now() { return static_cast<uint32_t>(::time(nullptr)) + 1; }

static bool crashed() {
  switch (esp_reset_reason()) {
    case ESP_RST_PANIC:
    case ESP_RST_INT_WDT:
    case ESP_RST_TASK_WDT:
    case ESP_RST_WDT:
    case ESP_RST_BROWNOUT:
      return true;
    default:
      return false;
  }
}

void ChairFrame::setup() {
  const bool remembered = cf::recall(memory);
  const deep_sleep::WakeupCause cause = deep_sleep::get_wakeup_cause();
  if (cause == deep_sleep::WAKEUP_CAUSE_TIMER) {
    this->why_ = static_cast<cf::Why>(memory.next_why);
    this->slept_ = memory.told;
  } else if (cause == deep_sleep::WAKEUP_CAUSE_GPIO) {
    this->why_ = cf::Why::BUTTON;
  } else {
    this->why_ = cf::Why::POWER;
  }

  if (remembered && memory.awake && crashed()) {
    // Going straight on would do the same again until the battery is empty.
    ESP_LOGE(TAG, "The last start ended in a crash or a low battery (%d)", (int) esp_reset_reason());
    memory.etag[0] = 0;
    this->failed_("The board stopped by itself");
    return;
  }
  if (this->why_ == cf::Why::POWER)
    memory.etag[0] = 0;  // a restart always draws the page afresh
  memory.awake = 1;
  cf::seal(memory);

  if (this->battery_)
    this->percent_ = cf::battery_percent(this->battery_());
  // People are only expected after the power came on, or when the board still has to be set up.
  this->stay_awake_ = this->why_ == cf::Why::POWER || (this->why_ == cf::Why::BUTTON && !this->configured_());

  auto changed = [this](const std::string &) {
    // Typed on the settings page. A moment later, so that the page gets its answer first.
    if (this->window_open_())
      this->set_timeout("changed", 1500, [this]() { this->fetch_now(); });
  };
  this->server_->add_on_state_callback(changed);
  this->name_->add_on_state_callback(changed);

  ESP_LOGI(TAG, "Awake: %s, battery %d%%", cf::why_text(this->why_), this->percent_);
  if (!this->configured_()) {
    this->say_("Waiting to be set up");
    if (!memory.setup_shown && cf::rest_left(memory.refreshed_at, clock_now()) == 0) {
      this->draw_setup_();
      return;
    }
    this->state_ = State::IDLE;
    return;
  }
  this->connect_from_ = millis();
  this->state_ = State::CONNECT;
}

bool ChairFrame::configured_() const {
  return wifi::global_wifi_component->has_sta() && !cf::server_address(this->server_->state).empty();
}

void ChairFrame::say_(const std::string &text) {
  ESP_LOGI(TAG, "%s", text.c_str());
  if (this->status_ != nullptr)
    this->status_->publish_state(text);
}

void ChairFrame::fetch_now() {
  if (this->state_ != State::IDLE)
    return;
  if (!this->configured_()) {
    this->say_("Waiting to be set up");
    return;
  }
  if (this->why_ == cf::Why::TIMER)
    this->why_ = cf::Why::BUTTON;
  this->offline_ = false;
  this->connect_from_ = millis();
  this->state_ = State::CONNECT;
}

void ChairFrame::loop() {
  switch (this->state_) {
    case State::CONNECT:
      if (network::is_connected()) {
        this->state_ = State::ASK;
      } else if (millis() - this->connect_from_ > CONNECT_LIMIT) {
        this->failed_("No Wi-Fi");
        this->offline_ = true;
      }
      break;
    case State::ASK:
      this->ask_();
      break;
    case State::DOWNLOAD:
      this->download_();
      break;
    case State::DECODE:
      this->decode_();
      break;
    case State::REFRESH:
      if (!this->panel_->is_updating())
        this->refreshed_();
      break;
    case State::SETUP_REFRESH:
      if (!this->panel_->is_updating()) {
        memory.refreshed_at = clock_now();
        memory.setup_shown = 1;
        cf::seal(memory);
        this->state_ = State::IDLE;
        if (this->configured_())
          this->fetch_now();
      }
      break;
    case State::IDLE:
      if (this->next_ask_ != 0 && (clock_now() >= this->next_ask_ || (this->offline_ && network::is_connected()))) {
        this->next_ask_ = 0;  // its time has come, or people have just put the Wi-Fi right
        this->fetch_now();
      } else if (this->sleep_for_ == 0 && this->next_ask_ == 0 && this->configured_()) {
        this->fetch_now();  // the last setting has just been filled in
      } else if (!this->window_open_()) {
        this->go_to_sleep_();
      }
      break;
    case State::ASLEEP:
      break;
  }
}

void ChairFrame::ask_() {
  cf::Question question;
  question.server = cf::server_address(this->server_->state);
  question.device = App.get_name().str();
  question.name = this->name_->state;
  question.width = this->panel_->get_width();
  question.height = this->panel_->get_height();
  question.battery = this->percent_;
  question.ppi = this->ppi_;
  question.why = this->why_;
  question.slept = this->slept_;
  const std::string url = cf::page_url(question);
  ESP_LOGD(TAG, "Asking %s", url.c_str());

  std::vector<http_request::Header> headers;
  headers.push_back({"Accept", "image/png"});
  if (memory.etag[0] != 0)
    headers.push_back({"If-None-Match", memory.etag});
  this->answer_ = this->http_->get(url, headers, {"etag", "x-sleep-seconds", "x-page-day"});
  this->answered_at_ = clock_now();

  int status = 0;
  std::string sleep;
  size_t length = 0;
  if (this->answer_ != nullptr) {
    status = this->answer_->status_code;
    sleep = this->answer_->get_response_header("x-sleep-seconds");
    this->new_etag_ = this->answer_->get_response_header("etag");
    this->new_day_ = this->answer_->get_response_header("x-page-day");
    length = this->answer_->content_length;
  }
  const cf::Plan plan = cf::decide(status, sleep, this->new_etag_, length, memory.failures,
                                   cf::rest_left(memory.refreshed_at, clock_now()));
  ESP_LOGI(TAG, "Answer %d, sleep '%s', %u bytes", status, sleep.c_str(), (unsigned) length);

  if (plan.what == cf::Do::DRAW) {
    this->new_sleep_ = plan.sleep;
    this->length_ = length;
    this->at_ = 0;
    this->picture_ = RAMAllocator<uint8_t>().allocate(length);
    if (this->picture_ == nullptr) {
      this->failed_("Not enough memory for the picture");
      return;
    }
    this->last_data_ = millis();
    this->state_ = State::DOWNLOAD;
    return;
  }
  this->free_picture_();
  if (plan.what == cf::Do::RETRY) {
    this->failed_(status == 0 ? "No answer from the server" : "An answer the board does not understand");
    return;
  }
  memory.failures = 0;
  if (plan.what == cf::Do::LATER) {
    this->say_("A new page is ready. The panel has to rest for three minutes first");
    this->done_(plan.sleep, false, cf::Why::BUTTON);
    return;
  }
  this->say_(status == 304   ? "The panel shows the right page"
             : status == 503 ? "The server has nothing to show yet"
             : status == 409 ? "The server knows this board as another type of frame. Remove it on the Devices page"
                             : "The server refused with " + std::to_string(status));
  this->done_(plan.sleep, true, cf::Why::TIMER);
}

void ChairFrame::download_() {
  const uint32_t from = millis();
  while (this->at_ < this->length_ && millis() - from < SLICE) {
    const int got = this->answer_->read_available(this->picture_ + this->at_,
                                                  std::min<size_t>(this->length_ - this->at_, 4096));
    if (got < 0) {
      this->failed_("The picture was cut off");
      return;
    }
    if (got == 0)
      break;
    this->at_ += got;
    this->last_data_ = millis();
  }
  if (this->at_ < this->length_) {
    if (millis() - this->last_data_ > this->http_->get_timeout())
      this->failed_("The picture was cut off");
    return;
  }
  this->answer_->end();
  this->answer_ = nullptr;
  if (!cf::whole_png(this->picture_, this->length_, this->panel_->get_width(), this->panel_->get_height())) {
    this->failed_("The picture is not a PNG of the panel's size");
    return;
  }
  // Too big for the inner memory of some boards, so from the outer
  this->pngle_ = reinterpret_cast<pngle_t *>(RAMAllocator<uint8_t>().allocate(PNGLE_T_SIZE));
  if (this->pngle_ == nullptr) {
    this->failed_("Not enough memory to unpack the picture");
    return;
  }
  memset(reinterpret_cast<void *>(this->pngle_), 0, PNGLE_T_SIZE);
  pngle_reset(this->pngle_);
  pngle_set_user_data(this->pngle_, this);
  pngle_set_draw_callback(this->pngle_, on_pixels_);
  this->at_ = 0;
  this->pixels_ = 0;
  this->state_ = State::DECODE;
}

void ChairFrame::on_pixels_(pngle_t *pngle, uint32_t x, uint32_t y, uint32_t w, uint32_t h, const uint8_t rgba[4]) {
  auto *self = static_cast<ChairFrame *>(pngle_get_user_data(pngle));
  const Color color(rgba[0], rgba[1], rgba[2]);
  for (uint32_t j = 0; j < h; j++) {
    for (uint32_t i = 0; i < w; i++)
      self->panel_->draw_pixel_at(x + i, y + j, color);
  }
  self->pixels_ += w * h;
  if ((self->pixels_ & 0x3FFF) < w * h)
    App.feed_wdt();
}

void ChairFrame::decode_() {
  const uint32_t from = millis();
  while (this->at_ < this->length_ && millis() - from < SLICE) {
    // A few packed bytes can hold many rows, so small bites
    const int eaten = pngle_feed(this->pngle_, this->picture_ + this->at_, std::min<size_t>(this->length_ - this->at_, 64));
    if (eaten <= 0) {
      this->failed_("The picture could not be unpacked");
      return;
    }
    this->at_ += eaten;
  }
  if (this->at_ < this->length_)
    return;
  const uint32_t wanted = static_cast<uint32_t>(this->panel_->get_width()) * this->panel_->get_height();
  if (this->pixels_ != wanted) {
    this->failed_("The picture was not whole");
    return;
  }
  this->free_picture_();
  this->refresh_();
}

void ChairFrame::refresh_() {
  // The panel shows neither the old page nor the new one until it is done.
  memory.etag[0] = 0;
  memory.refreshed_at = clock_now();
  cf::seal(memory);
  if (!this->stay_awake_)
    wifi::global_wifi_component->disable();  // the radio is not needed any more, and a refresh takes half a minute
  this->refresh_from_ = millis();
  this->panel_->update();
  this->state_ = State::REFRESH;
}

void ChairFrame::refreshed_() {
  const uint32_t took = millis() - this->refresh_from_;
  memory.refreshed_at = clock_now();
  memory.setup_shown = 0;
  if (took > REFRESH_LIMIT) {
    this->failed_("The panel did not finish");
    return;
  }
  ESP_LOGI(TAG, "Refreshed in %.1f s", took / 1000.0f);
  strncpy(memory.etag, this->new_etag_.c_str(), sizeof(memory.etag) - 1);
  memory.etag[sizeof(memory.etag) - 1] = 0;
  memory.failures = 0;
  this->say_(this->new_day_.empty() ? "Shows a new picture" : "Shows the page for " + this->new_day_);
  this->done_(this->new_sleep_, true, cf::Why::TIMER);
}

void ChairFrame::failed_(const char *reason) {
  this->free_picture_();
  if (memory.failures < 255)
    memory.failures++;
  const uint32_t pause = cf::pause_after(memory.failures);
  this->say_(std::string(reason) + ". The page stays; the next try is in " + std::to_string(pause / 60) + " minutes");
  this->answered_at_ = clock_now();
  this->done_(pause, false, cf::Why::TIMER);
}

void ChairFrame::done_(uint32_t sleep, bool told, cf::Why next_why) {
  memory.told = told ? sleep : 0;
  memory.next_why = static_cast<uint8_t>(next_why);
  cf::seal(memory);
  this->sleep_from_ = this->answered_at_;
  this->sleep_for_ = sleep;
  this->state_ = State::IDLE;
  // Switched on and waiting for people: a new page that only waits for the panel is not left for later
  this->next_ask_ = this->window_open_() ? this->sleep_from_ + sleep : 0;
}

void ChairFrame::go_to_sleep_() {
  this->state_ = State::ASLEEP;
  memory.awake = 0;
  cf::seal(memory);
  if (this->sleep_for_ == 0) {
    ESP_LOGI(TAG, "Not set up: asleep until someone presses the button");
  } else {
    const uint32_t left = cf::sleep_left(this->sleep_for_, this->sleep_from_, clock_now());
    ESP_LOGI(TAG, "Asleep for %u s", (unsigned) left);
    this->sleep_->set_sleep_duration(left * 1000);
  }
  this->sleep_->begin_sleep(true);
}

void ChairFrame::free_picture_() {
  if (this->answer_ != nullptr) {
    this->answer_->end();
    this->answer_ = nullptr;
  }
  if (this->picture_ != nullptr) {
    RAMAllocator<uint8_t>().deallocate(this->picture_, this->length_);
    this->picture_ = nullptr;
  }
  if (this->pngle_ != nullptr) {
    pngle_reset(this->pngle_);
    RAMAllocator<uint8_t>().deallocate(reinterpret_cast<uint8_t *>(this->pngle_), PNGLE_T_SIZE);
    this->pngle_ = nullptr;
  }
}

void ChairFrame::draw_setup_() {
  const std::string id = App.get_name().str();
  const int width = this->panel_->get_width();
  const int height = this->panel_->get_height();
  const int step = std::min(width, height) / 12;
  const int left = step;
  const Color black(0, 0, 0), white(255, 255, 255), red(255, 0, 0);
  this->panel_->fill(white);
  int y = step;
  auto line = [&](display::BaseFont *font, Color color, const std::string &text, int down) {
    this->panel_->print(left, y, font, color, display::TextAlign::TOP_LEFT, text.c_str(), white);
    y += down;
  };
  line(this->title_font_, black, "Set up this frame", step * 3 / 2);
  line(this->font_, black, "1. On your phone, join the Wi-Fi network", step * 3 / 4);
  line(this->font_, red, "    " + id, step * 3 / 4);
  line(this->font_, black, "    and choose your home Wi-Fi.", step);
  if (cf::server_address(this->server_->state).empty()) {
    line(this->font_, black, "2. Join your home Wi-Fi again, and open", step * 3 / 4);
    line(this->font_, red, "    http://" + id + ".local", step * 3 / 4);
    line(this->font_, black, "    Type the address of your ChairFrame server.", step);
  } else {
    line(this->font_, black, "2. Wait a few minutes. The picture comes by itself.", step);
  }
  line(this->font_, black, "After 10 minutes the frame sleeps.", step * 3 / 4);
  line(this->font_, black, this->button_text_, step);
  if (this->qr_ != nullptr) {
    // A phone's camera joins the hotspot from this
    this->qr_->set_value("WIFI:T:nopass;S:" + id + ";;");
    this->qr_->generate_qr_code();
    const int scale = std::max(2, step * 3 / this->qr_->get_size());
    const int side = this->qr_->get_size() * scale;
    this->qr_->draw(this->panel_, width - left - side, height > width ? height - left - side : step, black, scale);
  }
  this->panel_->update();
  this->state_ = State::SETUP_REFRESH;
}

void ChairFrame::dump_config() {
  ESP_LOGCONFIG(TAG, "ChairFrame: %s, server '%s'", App.get_name().c_str(),
                cf::server_address(this->server_->state).c_str());
}

}  // namespace esphome::chairframe
