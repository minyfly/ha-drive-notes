"""Constants for Drive Notes."""

from datetime import timedelta

DOMAIN = "drive_notes"

CONF_KEY = "service_account_key"
CONF_FOLDER_ID = "folder_id"
CONF_POLL_INTERVAL = "poll_interval"

DEFAULT_POLL_INTERVAL = 15
MIN_POLL_INTERVAL = 10
MAX_POLL_INTERVAL = 300
MAX_BACKOFF = 300

MAX_NOTE_BYTES = 64 * 1024
POLLS_UNTIL_REMOVED = 2
POLLS_UNTIL_DUPLICATE = 2
KEEP_REMOVED = timedelta(days=7)
# How long after a save the file list may still show the file as it was before.
LISTING_LAG = timedelta(minutes=1)
