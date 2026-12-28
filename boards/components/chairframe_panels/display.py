"""Adds the two panels to ESPHome's own e-paper driver, which does everything but the values in panels.h.

Sources, both read 2026-12-28:
  Waveshare  github.com/waveshareteam/ESP32-S3-ePaper-13.3E6 @ f8e9456, EPD_13in3e.cpp
  Soldered   github.com/SolderedElectronics/Inkplate-Arduino-library 11.2.4, src/boards/Inkplate13SPECTRA
"""

import esphome.codegen as cg
from esphome.components.epaper_spi import display as epaper
from esphome.components.epaper_spi.models.t133a01 import T133A01Model

DEPENDENCIES = ["spi"]
AUTO_LOAD = ["epaper_spi", "split_buffer"]

_COMMON = {"width": 1200, "height": 1600, "data_rate": "10MHz", "minimum_update_interval": "180s"}

T133A01Model(
    "Waveshare-ESP32-S3-13.3E6",
    class_name="Waveshare13in3E6",
    cs_pin=10,
    cs1_pin={"number": 3, "ignore_strapping_warning": True},
    dc_pin=11,
    reset_pin=2,
    reset_duration="30ms",
    busy_pin={"number": 12, "inverted": True, "mode": {"input": True}},
    enable_pin=1,
    **_COMMON,
)

T133A01Model(
    "Inkplate-13SPECTRA",
    class_name="Inkplate13Spectra",
    cs_pin=42,
    cs1_pin=39,
    dc_pin=14,
    reset_pin=4,
    reset_duration="100ms",
    busy_pin={"number": 7, "inverted": True, "mode": {"input": True, "pullup": True}},
    enable_pin=21,
    **_COMMON,
)

CONFIG_SCHEMA = epaper.CONFIG_SCHEMA
FINAL_VALIDATE_SCHEMA = epaper.FINAL_VALIDATE_SCHEMA


async def to_code(config):
    cg.add_global(cg.RawStatement('#include "esphome/components/chairframe_panels/panels.h"'))
    await epaper.to_code(config)
