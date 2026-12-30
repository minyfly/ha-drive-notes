"""Setup screens."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import probatio
from homeassistant.components.file_upload import process_uploaded_file
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
    OptionsFlowWithReload,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    FileSelector,
    FileSelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
)

from .api import (
    DriveApiDisabledError,
    DriveAuthError,
    DriveClient,
    DriveError,
    DriveFolder,
    DriveFolderTrashedError,
    DriveNotAFolderError,
    DriveNotFoundError,
    InvalidFolderError,
    InvalidKeyError,
    parse_folder,
    parse_key,
)
from .const import (
    CONF_FOLDER_ID,
    CONF_KEY,
    CONF_POLL_INTERVAL,
    DEFAULT_POLL_INTERVAL,
    DOMAIN,
    MAX_POLL_INTERVAL,
    MIN_POLL_INTERVAL,
)

CONF_KEY_FILE = "key_file"
CONF_FOLDER = "folder"

MAX_KEY_FILE_BYTES = 64 * 1024

KEY_SCHEMA = probatio.Schema(
    {
        probatio.Required(CONF_KEY_FILE): FileSelector(
            FileSelectorConfig(accept=".json,application/json")
        )
    }
)
FOLDER_SCHEMA = probatio.Schema({probatio.Required(CONF_FOLDER): TextSelector()})

ERRORS: list[tuple[type[DriveError], str]] = [
    (DriveAuthError, "key_rejected"),
    (DriveApiDisabledError, "api_disabled"),
    (DriveNotFoundError, "folder_not_shared"),
    (DriveNotAFolderError, "not_a_folder"),
    (DriveFolderTrashedError, "folder_trashed"),
]


def _error_key(err: DriveError) -> str:
    return next(
        (key for kind, key in ERRORS if isinstance(err, kind)), "cannot_connect"
    )


def _read_key(hass: HomeAssistant, file_id: str) -> dict[str, str]:
    """Read and delete the uploaded file. Runs in an executor."""
    with process_uploaded_file(hass, file_id) as path:
        if path.stat().st_size > MAX_KEY_FILE_BYTES:
            raise InvalidKeyError
        return parse_key(path.read_bytes())


class DriveNotesConfigFlow(ConfigFlow, domain=DOMAIN):
    """Asks for the key, then the folder."""

    def __init__(self) -> None:
        self._key: dict[str, str] = {}
        self._folder_id = ""

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options screen."""
        return DriveNotesOptionsFlow()

    def _client(self, key: dict[str, str]) -> DriveClient:
        return DriveClient(async_get_clientsession(self.hass), key)

    async def _check_key(self, file_id: str) -> dict[str, str]:
        key = await self.hass.async_add_executor_job(_read_key, self.hass, file_id)
        await self._client(key).authenticate()
        return key

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Upload the key."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                self._key = await self._check_key(user_input[CONF_KEY_FILE])
            except InvalidKeyError:
                errors[CONF_KEY_FILE] = "invalid_key"
            except DriveError as err:
                errors["base"] = _error_key(err)
            except ValueError:
                errors[CONF_KEY_FILE] = "upload_missing"
            else:
                return await self.async_step_folder()
        return self.async_show_form(
            step_id="user", data_schema=KEY_SCHEMA, errors=errors
        )

    async def async_step_folder(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Show who to share the folder with, then check it."""
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                self._folder_id = parse_folder(user_input[CONF_FOLDER])
                folder = await self._check_folder(self._key, self._folder_id)
            except InvalidFolderError:
                errors[CONF_FOLDER] = "invalid_folder"
            except DriveError as err:
                errors["base"] = _error_key(err)
            else:
                if folder.can_edit:
                    return self._create()
                return await self.async_step_view_only()
        return self.async_show_form(
            step_id="folder",
            data_schema=self.add_suggested_values_to_schema(FOLDER_SCHEMA, user_input),
            errors=errors,
            description_placeholders={"email": self._key["client_email"]},
        )

    async def async_step_view_only(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Warn that editing is off, but allow it."""
        if user_input is not None:
            return self._create()
        return self.async_show_form(
            step_id="view_only",
            description_placeholders={"email": self._key["client_email"]},
        )

    async def _check_folder(self, key: dict[str, str], folder_id: str) -> DriveFolder:
        return await self._client(key).get_folder(folder_id)

    def _create(self) -> ConfigFlowResult:
        return self.async_create_entry(
            title="Drive Notes",
            data={CONF_KEY: self._key, CONF_FOLDER_ID: self._folder_id},
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Google stopped accepting the key."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Upload a replacement key."""
        errors: dict[str, str] = {}
        email = ""
        if user_input is not None:
            entry = self._get_reauth_entry()
            try:
                key = await self._check_key(user_input[CONF_KEY_FILE])
                email = key["client_email"]
                await self._check_folder(key, entry.data[CONF_FOLDER_ID])
            except InvalidKeyError:
                errors[CONF_KEY_FILE] = "invalid_key"
            except DriveNotFoundError:
                errors["base"] = "new_account_not_shared"
            except DriveError as err:
                errors["base"] = _error_key(err)
            except ValueError:
                errors[CONF_KEY_FILE] = "upload_missing"
            else:
                return self.async_update_reload_and_abort(
                    entry, data_updates={CONF_KEY: key}
                )
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=KEY_SCHEMA,
            errors=errors,
            description_placeholders={"email": email},
        )


class DriveNotesOptionsFlow(OptionsFlowWithReload):
    """Sets how often Drive is checked."""

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the polling interval."""
        if user_input is not None:
            return self.async_create_entry(
                data={CONF_POLL_INTERVAL: int(user_input[CONF_POLL_INTERVAL])}
            )
        current = self.config_entry.options.get(
            CONF_POLL_INTERVAL, DEFAULT_POLL_INTERVAL
        )
        return self.async_show_form(
            step_id="init",
            data_schema=probatio.Schema(
                {
                    probatio.Required(
                        CONF_POLL_INTERVAL, default=current
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=MIN_POLL_INTERVAL,
                            max=MAX_POLL_INTERVAL,
                            step=1,
                            unit_of_measurement="s",
                            mode=NumberSelectorMode.BOX,
                        )
                    )
                }
            ),
        )
