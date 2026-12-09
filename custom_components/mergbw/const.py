"""Constants for the MeRGBW integration."""

DOMAIN = "mergbw"

SERVICE_UUID = "00003519-0000-1000-8000-00805f9b34fb"
WRITE_CHAR_UUID = "0000fff3-0000-1000-8000-00805f9b34fb"
NOTIFY_CHAR_UUID = "0000fff4-0000-1000-8000-00805f9b34fb"

CONF_PROFILE = "profile"
CONF_MODEL = "model"

# Disconnect after this many seconds without commands, so the MeRGBW app
# (and other proxy clients) can still connect to the device.
IDLE_DISCONNECT_SECONDS = 30
REPLY_TIMEOUT_SECONDS = 3
CONNECT_ATTEMPTS = 2
