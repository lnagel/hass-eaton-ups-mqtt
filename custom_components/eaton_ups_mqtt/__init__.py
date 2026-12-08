"""
Custom integration to integrate Eaton UPS with Home Assistant.

For more details about this integration, please refer to
https://github.com/lnagel/hass-eaton-ups
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

from homeassistant.const import (
    CONF_HOST,
    CONF_PORT,
    EVENT_HOMEASSISTANT_STOP,
    Platform,
)
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.issue_registry import (
    IssueSeverity,
    async_create_issue,
    async_delete_issue,
)
from homeassistant.helpers.issue_registry import async_get as async_get_issue_registry
from homeassistant.loader import async_get_loaded_integration

from .api import (
    EatonUpsClientAuthenticationError,
    EatonUpsMqttClient,
    EatonUpsMqttConfig,
)
from .certificates import (
    async_fetch_server_certificate,
    async_generate_client_certificate,
)
from .const import (
    CERT_DOWNLOAD_STEP_LINK,
    CERT_PAIRING_INSTRUCTIONS,
    CERT_UPLOAD_INSTRUCTIONS,
    CONF_CLIENT_CERT,
    CONF_CLIENT_KEY,
    CONF_DEBOUNCE_INTERVAL,
    CONF_SERVER_CERT,
    DEFAULT_DEBOUNCE_INTERVAL,
    DOMAIN,
    LOGGER,
)
from .coordinator import EatonUPSDataUpdateCoordinator
from .data import EatonUpsData
from .enrolment import EnrolmentResult, async_enrol_client_certificate

if TYPE_CHECKING:
    from homeassistant.core import Event, HomeAssistant
    from homeassistant.helpers.typing import ConfigType

    from .data import EatonUpsConfigEntry

PLATFORMS: list[Platform] = [
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
]

ISSUE_ID_CERT_UPLOAD = "cert_upload_{entry_id}"

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup(hass: HomeAssistant, _config: ConfigType) -> bool:
    """Remove client certificate files of entries without a cert upload issue."""
    issue_registry = async_get_issue_registry(hass)
    keep_entry_ids = {
        entry.entry_id
        for entry in hass.config_entries.async_entries(DOMAIN)
        if issue_registry.async_get_issue(
            DOMAIN, ISSUE_ID_CERT_UPLOAD.format(entry_id=entry.entry_id)
        )
    }
    try:
        await hass.async_add_executor_job(
            _remove_stale_cert_files, hass.config.config_dir, keep_entry_ids
        )
    except OSError as err:
        LOGGER.warning("Failed to remove stale client certificate files: %s", err)
    return True


# https://developers.home-assistant.io/docs/config_entries_index/#setting-up-an-entry
async def async_setup_entry(
    hass: HomeAssistant,
    entry: EatonUpsConfigEntry,
) -> None:
    """Set up this integration using UI."""
    # Auto-generate certificates if missing
    data = dict(entry.data)
    certs_generated = False

    if not data.get(CONF_SERVER_CERT):
        try:
            data[CONF_SERVER_CERT] = await async_fetch_server_certificate(
                hass, data[CONF_HOST], data[CONF_PORT]
            )
        except (OSError, TimeoutError) as err:
            msg = (
                f"Failed to fetch server certificate"
                f" from {data[CONF_HOST]}:{data[CONF_PORT]}"
            )
            raise ConfigEntryNotReady(msg) from err
        certs_generated = True

    if not data.get(CONF_CLIENT_CERT) or not data.get(CONF_CLIENT_KEY):
        cert_pem, key_pem = await async_generate_client_certificate(hass)
        if not data.get(CONF_CLIENT_CERT):
            data[CONF_CLIENT_CERT] = cert_pem
        if not data.get(CONF_CLIENT_KEY):
            data[CONF_CLIENT_KEY] = key_pem
        certs_generated = True

    if certs_generated:
        hass.config_entries.async_update_entry(entry, data=data)

    issue_id = ISSUE_ID_CERT_UPLOAD.format(entry_id=entry.entry_id)
    host = data[CONF_HOST]

    upload_pending = async_get_issue_registry(hass).async_get_issue(DOMAIN, issue_id)
    if certs_generated or upload_pending:
        enrolment = await _async_enrol_client_certificate(hass, entry, data)
        if certs_generated and not enrolment.trusted:
            # Skip MQTT until the generated cert is imported; HA retries
            await _async_create_cert_upload_issue(hass, entry, host, issue_id)
            msg = "Waiting for client certificate to be uploaded to UPS"
            raise ConfigEntryNotReady(msg)

    coordinator = EatonUPSDataUpdateCoordinator(
        hass=hass,
        logger=LOGGER,
        name=DOMAIN,
        config_entry=entry,
        debounce_interval=_get_debounce_interval(entry),
    )
    config = EatonUpsMqttConfig(
        host=host,
        port=data[CONF_PORT],
        server_cert=data[CONF_SERVER_CERT],
        client_cert=data[CONF_CLIENT_CERT],
        client_key=data[CONF_CLIENT_KEY],
    )
    entry.runtime_data = EatonUpsData(
        client=EatonUpsMqttClient(config=config, session=async_get_clientsession(hass)),
        integration=async_get_loaded_integration(hass, entry.domain),
        coordinator=coordinator,
        config_data=dict(entry.data),
    )

    async def _async_disconnect_on_stop(_event: Event) -> None:
        await entry.runtime_data.client.async_disconnect()

    entry.async_on_unload(
        hass.bus.async_listen(EVENT_HOMEASSISTANT_STOP, _async_disconnect_on_stop)
    )

    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception as err:
        enrolment = await _async_enrol_client_certificate(hass, entry, data)
        if enrolment is EnrolmentResult.ENROLLED:
            msg = "Client certificate uploaded to UPS, retrying connection"
            raise ConfigEntryNotReady(msg) from err
        # Only show cert upload instructions for authentication/TLS errors
        cause = err.__cause__ or err
        if isinstance(cause, EatonUpsClientAuthenticationError):
            await _async_create_cert_upload_issue(hass, entry, host, issue_id)
        raise

    # Connection succeeded — delete any pending cert upload issue
    await _async_clear_cert_upload_issue(hass, entry)

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(async_update_entry))


def _get_debounce_interval(entry: EatonUpsConfigEntry) -> float:
    """Return the configured debounce interval in seconds."""
    return entry.options.get(CONF_DEBOUNCE_INTERVAL, DEFAULT_DEBOUNCE_INTERVAL)


async def async_unload_entry(
    hass: HomeAssistant,
    entry: EatonUpsConfigEntry,
) -> None:
    """Handle removal of an entry."""
    await hass.config_entries.async_unload_platforms_or_raise(entry, PLATFORMS)


async def async_remove_entry(
    hass: HomeAssistant,
    entry: EatonUpsConfigEntry,
) -> None:
    """Delete the cert upload issue and certificate file of a removed entry."""
    await _async_clear_cert_upload_issue(hass, entry)


async def async_update_entry(
    hass: HomeAssistant,
    entry: EatonUpsConfigEntry,
) -> None:
    """
    Reload on connection changes, apply updated options in place.

    Reauth and reconfigure save new connection data, which needs a reload.
    Options are applied without reloading, since tearing down the MQTT
    connection and reconnecting is needless for a tuning option.
    """
    if entry.data != entry.runtime_data.config_data:
        LOGGER.debug("Config entry data changed, reloading entry")
        await hass.config_entries.async_reload(entry.entry_id)
        return

    coordinator = entry.runtime_data.coordinator
    coordinator.debounce_interval = _get_debounce_interval(entry)
    LOGGER.debug("Debounce interval set to %s seconds", coordinator.debounce_interval)


def _get_cert_filename(entry_id: str) -> str:
    """Get the client certificate filename for a config entry."""
    return f"eaton_ups_client_{entry_id}.pem"


def _write_cert_file(config_path: str, entry_id: str, client_cert: str) -> None:
    """Write client certificate PEM to www/ (runs in executor)."""
    www_dir = Path(config_path) / "www" / DOMAIN
    www_dir.mkdir(parents=True, exist_ok=True)
    cert_path = www_dir / _get_cert_filename(entry_id)
    cert_path.write_text(client_cert)


def _remove_cert_file(config_path: str, entry_id: str) -> None:
    """Remove the client certificate PEM of an entry (runs in executor)."""
    (Path(config_path) / "www" / DOMAIN / _get_cert_filename(entry_id)).unlink(
        missing_ok=True
    )


def _remove_stale_cert_files(config_path: str, keep_entry_ids: set[str]) -> None:
    """Remove client certificate PEMs of all but the kept entries (in executor)."""
    www_dir = Path(config_path) / "www" / DOMAIN
    if not www_dir.is_dir():
        return
    keep = {_get_cert_filename(entry_id) for entry_id in keep_entry_ids}
    for cert_path in www_dir.glob(_get_cert_filename("*")):
        if cert_path.name not in keep:
            cert_path.unlink(missing_ok=True)


async def _async_enrol_client_certificate(
    hass: HomeAssistant, entry: EatonUpsConfigEntry, data: dict[str, Any]
) -> EnrolmentResult:
    """Enrol the client certificate with the UPS, waiting for pairing if refused."""
    host = data[CONF_HOST]
    enrolment = await async_enrol_client_certificate(
        async_get_clientsession(hass, verify_ssl=False), host, data[CONF_CLIENT_CERT]
    )
    if enrolment is EnrolmentResult.PAIRING_CLOSED:
        issue_id = ISSUE_ID_CERT_UPLOAD.format(entry_id=entry.entry_id)
        await _async_create_cert_upload_issue(
            hass, entry, host, issue_id, CERT_PAIRING_INSTRUCTIONS
        )
        msg = "Waiting for pairing with clients to be started on UPS"
        raise ConfigEntryNotReady(msg)
    return enrolment


async def _async_create_cert_upload_issue(
    hass: HomeAssistant,
    entry: EatonUpsConfigEntry,
    host: str,
    issue_id: str,
    instructions: str = CERT_UPLOAD_INSTRUCTIONS,
) -> None:
    """Create a repairs issue with client certificate upload instructions."""
    await hass.async_add_executor_job(
        _write_cert_file,
        hass.config.config_dir,
        entry.entry_id,
        entry.data[CONF_CLIENT_CERT],
    )
    download_url = f"/local/{DOMAIN}/{_get_cert_filename(entry.entry_id)}"
    async_create_issue(
        hass,
        DOMAIN,
        issue_id,
        is_fixable=False,
        severity=IssueSeverity.WARNING,
        translation_key="cert_upload_required",
        translation_placeholders={
            "instructions": instructions.format(
                host=host,
                download_step=CERT_DOWNLOAD_STEP_LINK.format(
                    download_url=download_url,
                ),
            ),
        },
    )


async def _async_clear_cert_upload_issue(
    hass: HomeAssistant, entry: EatonUpsConfigEntry
) -> None:
    """Delete the cert upload issue and certificate file of an entry."""
    async_delete_issue(
        hass, DOMAIN, ISSUE_ID_CERT_UPLOAD.format(entry_id=entry.entry_id)
    )
    try:
        await hass.async_add_executor_job(
            _remove_cert_file, hass.config.config_dir, entry.entry_id
        )
    except OSError as err:
        LOGGER.warning("Failed to remove client certificate file: %s", err)
