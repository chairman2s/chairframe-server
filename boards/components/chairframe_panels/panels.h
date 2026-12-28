#pragma once

#include "esphome/components/epaper_spi/epaper_spi_t133a01.h"
#include "esphome/core/hal.h"

namespace esphome::epaper_spi {

/// The register values that differ between the makers' own drivers.
struct T133Values {
  uint8_t panel_setting;  // second byte of 0x00
  uint8_t pll;            // 0x30; 0 when the maker does not set it
  uint8_t booster[2];     // 0x05 and 0x06
};

/// The same controller as in Seeed's reTerminal E1004, set up with the values of the board's own maker.
class ChairFrameT133A01 : public EPaperT133A01 {
 public:
  ChairFrameT133A01(const char *name, uint16_t width, uint16_t height, const uint8_t *init, size_t length,
                    const T133Values &values)
      : EPaperT133A01(name, width, height, init, length), values_(values) {}

 protected:
  bool initialise(bool partial) override {
    delay(100);  // after the reset
    this->write_command_(0x74, {0xC0, 0x1C, 0x1C, 0xCC, 0xCC, 0xCC, 0x15, 0x15, 0x55}, true, false);
    this->write_command_(0xF0, {0x49, 0x55, 0x13, 0x5D, 0x05, 0x10}, true, true);
    this->write_command_(0x00, {0xDF, this->values_.panel_setting}, true, true);
    if (this->values_.pll != 0)
      this->write_command_(0x30, {this->values_.pll}, true, true);
    this->write_command_(0x50, {0xF7}, true, true);
    this->write_command_(0x60, {0x03, 0x03}, true, true);
    this->write_command_(0x86, {0x10}, true, true);
    this->write_command_(0xE3, {0x22}, true, true);
    this->write_command_(0xE0, {0x01}, true, true);
    this->write_command_(0x61, {0x04, 0xB0, 0x03, 0x20}, true, true);
    this->write_command_(0x01, {0x0F, 0x00, 0x28, 0x2C, 0x28, 0x38}, true, false);
    this->write_command_(0xB6, {0x07}, true, false);
    this->write_command_(0x06, {this->values_.booster[0], this->values_.booster[1]}, true, false);
    this->write_command_(0xB7, {0x01}, true, false);
    this->write_command_(0x05, {this->values_.booster[0], this->values_.booster[1]}, true, false);
    this->write_command_(0xB0, {0x01}, true, false);
    this->write_command_(0xB1, {0x02}, true, false);
    return true;
  }

  void refresh_screen(bool partial) override {
    delay(50);  // from power on to refresh
    this->write_command_(0x12, {0x00}, true, true);
  }

  T133Values values_;
};

class Waveshare13in3E6 : public ChairFrameT133A01 {
 public:
  Waveshare13in3E6(const char *name, uint16_t width, uint16_t height, const uint8_t *init, size_t length)
      : ChairFrameT133A01(name, width, height, init, length, {0x69, 0, {0xE8, 0x28}}) {}
};

class Inkplate13Spectra : public ChairFrameT133A01 {
 public:
  Inkplate13Spectra(const char *name, uint16_t width, uint16_t height, const uint8_t *init, size_t length)
      : ChairFrameT133A01(name, width, height, init, length, {0x6B, 0x08, {0xD8, 0x18}}) {}
};

}  // namespace esphome::epaper_spi
