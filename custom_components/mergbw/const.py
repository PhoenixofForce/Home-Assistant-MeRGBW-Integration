"""Constants for the MeRGBW integration."""

DOMAIN = "mergbw"

SERVICE_UUID = "00003519-0000-1000-8000-00805f9b34fb"
WRITE_CHAR_UUID = "0000fff3-0000-1000-8000-00805f9b34fb"
NOTIFY_CHAR_UUID = "0000fff4-0000-1000-8000-00805f9b34fb"

CONF_PROFILE = "profile"
CONF_MODEL = "model"
CONF_IDLE_TIMEOUT = "idle_timeout"

# Seconds without traffic before disconnecting; 0 keeps the connection open.
# Connecting through a proxy can take long, so keeping it open is the default.
# Set a value if the MeRGBW app (single connection only) needs access.
DEFAULT_IDLE_TIMEOUT = 0

CONNECT_ATTEMPTS = 2
WRITE_TIMEOUT_SECONDS = 5
STATUS_TIMEOUT_SECONDS = 5
STATUS_POLL_MINUTES = 5  # when disconnecting after idle
STATUS_POLL_CONNECTED_SECONDS = 30  # when the connection is kept open
