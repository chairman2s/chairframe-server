"""The board's whole day: wake, ask ChairFrame for the picture, draw it once, sleep as long as the answer says."""

import esphome.codegen as cg
import esphome.config_validation as cv
from esphome.components import deep_sleep, display, font, http_request, qr_code, text, text_sensor
from esphome.components.epaper_spi.display import EPaperBase
from esphome.const import CONF_ID, CONF_NAME

DEPENDENCIES = ["deep_sleep", "esp32", "http_request", "network", "wifi"]
DOMAIN = "chairframe"

CONF_BATTERY = "battery"
CONF_BUTTON_TEXT = "button_text"
CONF_DEEP_SLEEP_ID = "deep_sleep_id"
CONF_FONT = "font"
CONF_HTTP_ID = "http_request_id"
CONF_PANEL = "panel"
CONF_PPI = "ppi"
CONF_QR = "qr_code"
CONF_SERVER = "server"
CONF_STATUS = "status"
CONF_TITLE_FONT = "title_font"
CONF_WINDOW = "window"

ChairFrame = cg.esphome_ns.namespace("chairframe").class_("ChairFrame", cg.Component)


def _draws_on_the_panel(config):
    """Keeps ESPHome from drawing its test card on a panel that has no drawing of its own."""
    display.register_external_writer(config[CONF_PANEL], DOMAIN)
    return config


CONFIG_SCHEMA = cv.All(
    cv.Schema(
        {
            cv.GenerateID(): cv.declare_id(ChairFrame),
            cv.Required(CONF_PANEL): cv.use_id(EPaperBase),
            cv.GenerateID(CONF_HTTP_ID): cv.use_id(http_request.HttpRequestComponent),
            cv.GenerateID(CONF_DEEP_SLEEP_ID): cv.use_id(deep_sleep.DeepSleepComponent),
            cv.Required(CONF_SERVER): cv.use_id(text.Text),
            cv.Required(CONF_NAME): cv.use_id(text.Text),
            cv.Optional(CONF_STATUS): cv.use_id(text_sensor.TextSensor),
            cv.Required(CONF_TITLE_FONT): cv.use_id(font.Font),
            cv.Required(CONF_FONT): cv.use_id(font.Font),
            cv.Optional(CONF_QR): cv.use_id(qr_code.QRCode),
            cv.Optional(CONF_BATTERY): cv.returning_lambda,
            cv.Optional(CONF_BUTTON_TEXT, default=""): cv.string,
            cv.Optional(CONF_PPI, default=0): cv.int_range(0, 600),
            cv.Optional(CONF_WINDOW, default="10min"): cv.positive_time_period_milliseconds,
        }
    ).extend(cv.COMPONENT_SCHEMA),
    _draws_on_the_panel,
)


async def to_code(config):
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)
    cg.add(var.set_panel(await cg.get_variable(config[CONF_PANEL])))
    cg.add(var.set_http(await cg.get_variable(config[CONF_HTTP_ID])))
    cg.add(var.set_deep_sleep(await cg.get_variable(config[CONF_DEEP_SLEEP_ID])))
    cg.add(var.set_server(await cg.get_variable(config[CONF_SERVER])))
    cg.add(var.set_name(await cg.get_variable(config[CONF_NAME])))
    if CONF_STATUS in config:
        cg.add(var.set_status(await cg.get_variable(config[CONF_STATUS])))
    title = await cg.get_variable(config[CONF_TITLE_FONT])
    cg.add(var.set_fonts(title, await cg.get_variable(config[CONF_FONT])))
    if CONF_QR in config:
        cg.add(var.set_qr(await cg.get_variable(config[CONF_QR])))
    if CONF_BATTERY in config:
        cg.add(var.set_battery(await cg.process_lambda(config[CONF_BATTERY], [], return_type=cg.float_)))
    cg.add(var.set_button_text(config[CONF_BUTTON_TEXT]))
    cg.add(var.set_ppi(config[CONF_PPI]))
    cg.add(var.set_window(config[CONF_WINDOW]))
    cg.add_library("kikuchan98/pngle", "1.1.0")
