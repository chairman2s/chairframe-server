"""Constants for the EO1 frame integration."""

DOMAIN = "chairframe"

EO1 = "eo1"  # the EO1's id on the server
LANDSCAPE = "landscape"  # the first landscape frame's: always in the list (docs/play.md)

CONF_SERVER = "server"
CONF_NOTIFY_KEY = "notify_key"
CONF_FRAME = "frame"
CONF_FRAME_TOKEN = "frame_token"
CONF_FAMILY_TOKEN = "family_token"  # let in to the family calendar; not there: this home does not use it

DEFAULT_SERVER = "http://192.168.1.13:8090"
AGENT_PORT = 2324

EVENT_REMINDER = "chairframe_reminder"

SERVER_INTERVAL_S = 10
FRAME_INTERVAL_S = 30
