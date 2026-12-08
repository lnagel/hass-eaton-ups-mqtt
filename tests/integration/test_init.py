"""Integration tests for component setup and lifecycle."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntryDisabler, ConfigEntryState
from homeassistant.const import CONF_HOST, CONF_PORT, EVENT_HOMEASSISTANT_STOP
from homeassistant.core import HomeAssistant
from homeassistant.helpers.issue_registry import (
    IssueSeverity,
    async_create_issue,
)
from homeassistant.helpers.issue_registry import async_get as async_get_issue_registry
from pytest_homeassistant.common import MockConfigEntry

from custom_components.eaton_ups_mqtt.api import (
    EatonUpsClientAuthenticationError,
    EatonUpsClientCommunicationError,
)
from custom_components.eaton_ups_mqtt.const import (
    CONF_CLIENT_CERT,
    CONF_CLIENT_KEY,
    CONF_SERVER_CERT,
    DOMAIN,
)
from custom_components.eaton_ups_mqtt.enrolment import EnrolmentResult

MOCK_SERVER_CERT = "-----BEGIN CERTIFICATE-----\nSERVER\n-----END CERTIFICATE-----"
MOCK_CLIENT_CERT = "-----BEGIN CERTIFICATE-----\nCLIENT\n-----END CERTIFICATE-----"
MOCK_CLIENT_KEY = "-----BEGIN PRIVATE KEY-----\nKEY\n-----END PRIVATE KEY-----"

AUTHENTICATION_FAILURE = EatonUpsClientAuthenticationError("TLS rejected")
COMMUNICATION_FAILURE = EatonUpsClientCommunicationError("Failed to connect")
CONNECTION_FAILURES = [AUTHENTICATION_FAILURE, COMMUNICATION_FAILURE]


@pytest.fixture
def mock_config_entry_data():
    """Return valid config entry data with certificates."""
    return {
        CONF_HOST: "ups.example.local",
        CONF_PORT: 8883,
        CONF_SERVER_CERT: MOCK_SERVER_CERT,
        CONF_CLIENT_CERT: MOCK_CLIENT_CERT,
        CONF_CLIENT_KEY: MOCK_CLIENT_KEY,
    }


@pytest.fixture
def mock_config_entry_data_no_certs():
    """Return config entry data without certificates."""
    return {
        CONF_HOST: "ups.example.local",
        CONF_PORT: 8883,
        CONF_SERVER_CERT: "",
        CONF_CLIENT_CERT: "",
        CONF_CLIENT_KEY: "",
    }


@pytest.fixture
def mock_entry(mock_config_entry_data):
    """Create a mock config entry."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Test UPS",
        data=mock_config_entry_data,
        entry_id="test_entry_id",
        unique_id="test_unique_id",
    )


@pytest.fixture
def mock_entry_no_certs(mock_config_entry_data_no_certs):
    """Create a mock config entry without certificates."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="Test UPS",
        data=mock_config_entry_data_no_certs,
        entry_id="test_entry_no_certs",
        unique_id="test_unique_id_no_certs",
    )


class TestSetupEntry:
    """Tests for async_setup_entry."""

    async def test_setup_entry_success(
        self,
        hass: HomeAssistant,
        mock_entry,
        mock_mqtt_setup,
    ):
        """Test successful setup of config entry."""
        mock_entry.add_to_hass(hass)

        await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()

        assert mock_entry.state == ConfigEntryState.LOADED
        mock_mqtt_setup.async_setup.assert_called()

    async def test_setup_creates_runtime_data(
        self,
        hass: HomeAssistant,
        mock_entry,
        mock_mqtt_setup,
    ):
        """Test that setup creates runtime_data with client and coordinator."""
        mock_entry.add_to_hass(hass)

        await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()

        assert mock_entry.state == ConfigEntryState.LOADED
        assert mock_entry.runtime_data is not None
        assert mock_entry.runtime_data.coordinator is not None

    async def test_setup_auto_generates_certs(
        self,
        hass: HomeAssistant,
        mock_entry_no_certs,
        mock_mqtt_setup,
    ):
        """Test that setup auto-generates certificates when missing."""
        mock_entry_no_certs.add_to_hass(hass)

        generated_cert = "-----BEGIN CERTIFICATE-----\nGEN\n-----END CERTIFICATE-----"
        generated_key = (
            "-----BEGIN RSA PRIVATE KEY-----\nGEN\n-----END RSA PRIVATE KEY-----"
        )
        server_cert = "-----BEGIN CERTIFICATE-----\nFETCHED\n-----END CERTIFICATE-----"

        with (
            patch(
                "custom_components.eaton_ups_mqtt.async_fetch_server_certificate",
                return_value=server_cert,
            ),
            patch(
                "custom_components.eaton_ups_mqtt.async_generate_client_certificate",
                return_value=(generated_cert, generated_key),
            ),
        ):
            await hass.config_entries.async_setup(mock_entry_no_certs.entry_id)
            await hass.async_block_till_done()

        assert mock_entry_no_certs.state == ConfigEntryState.SETUP_RETRY
        assert mock_entry_no_certs.data[CONF_SERVER_CERT] == server_cert
        assert mock_entry_no_certs.data[CONF_CLIENT_CERT] == generated_cert
        assert mock_entry_no_certs.data[CONF_CLIENT_KEY] == generated_key

    async def test_setup_creates_repairs_issue_for_generated_certs(
        self,
        hass: HomeAssistant,
        mock_entry_no_certs,
        mock_mqtt_setup,
    ):
        """Test that a repairs issue is created when certs are auto-generated."""
        mock_entry_no_certs.add_to_hass(hass)

        generated_cert = "-----BEGIN CERTIFICATE-----\nGEN\n-----END CERTIFICATE-----"
        generated_key = (
            "-----BEGIN RSA PRIVATE KEY-----\nGEN\n-----END RSA PRIVATE KEY-----"
        )
        server_cert = "-----BEGIN CERTIFICATE-----\nFETCHED\n-----END CERTIFICATE-----"

        with (
            patch(
                "custom_components.eaton_ups_mqtt.async_fetch_server_certificate",
                return_value=server_cert,
            ),
            patch(
                "custom_components.eaton_ups_mqtt.async_generate_client_certificate",
                return_value=(generated_cert, generated_key),
            ),
        ):
            await hass.config_entries.async_setup(mock_entry_no_certs.entry_id)
            await hass.async_block_till_done()

        issue_registry = async_get_issue_registry(hass)
        issue_id = f"cert_upload_{mock_entry_no_certs.entry_id}"
        issue = issue_registry.async_get_issue(DOMAIN, issue_id)
        # Issue should exist — waiting for user to upload cert to UPS
        assert issue is not None
        assert issue.translation_key == "cert_upload_required"

    async def test_setup_no_repairs_issue_when_certs_exist(
        self,
        hass: HomeAssistant,
        mock_entry,
        mock_mqtt_setup,
    ):
        """Test that no repairs issue is created when certs already exist."""
        mock_entry.add_to_hass(hass)

        await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()

        issue_registry = async_get_issue_registry(hass)
        issue_id = f"cert_upload_{mock_entry.entry_id}"
        issue = issue_registry.async_get_issue(DOMAIN, issue_id)
        assert issue is None

    async def test_setup_cert_fetch_failure_raises_not_ready(
        self,
        hass: HomeAssistant,
        mock_entry_no_certs,
    ):
        """Test that server cert fetch failure raises ConfigEntryNotReady."""
        mock_entry_no_certs.add_to_hass(hass)

        with patch(
            "custom_components.eaton_ups_mqtt.async_fetch_server_certificate",
            side_effect=OSError("Connection refused"),
        ):
            await hass.config_entries.async_setup(mock_entry_no_certs.entry_id)
            await hass.async_block_till_done()

        assert mock_entry_no_certs.state == ConfigEntryState.SETUP_RETRY

    async def test_setup_mqtt_failure_raises_not_ready(
        self,
        hass: HomeAssistant,
        mock_entry,
    ):
        """Test that MQTT connection failure raises ConfigEntryNotReady."""
        mock_entry.add_to_hass(hass)

        with patch(
            "custom_components.eaton_ups_mqtt.EatonUpsMqttClient"
        ) as mock_client_class:
            mock_client = MagicMock()
            mock_client.async_setup = AsyncMock(
                side_effect=EatonUpsClientCommunicationError("Connection failed")
            )
            mock_client.async_disconnect = AsyncMock()
            mock_client.async_get_data = AsyncMock(
                side_effect=EatonUpsClientCommunicationError("Connection failed")
            )
            mock_client.subscribe_to_updates = MagicMock(return_value=lambda: None)
            mock_client_class.return_value = mock_client

            await hass.config_entries.async_setup(mock_entry.entry_id)
            await hass.async_block_till_done()

        assert mock_entry.state == ConfigEntryState.SETUP_RETRY


class TestUnloadEntry:
    """Tests for async_unload_entry."""

    async def test_unload_entry_success(
        self,
        hass: HomeAssistant,
        mock_entry,
        mock_mqtt_setup,
    ):
        """Test successful unload of config entry."""
        mock_entry.add_to_hass(hass)

        await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()

        assert mock_entry.state == ConfigEntryState.LOADED

        await hass.config_entries.async_unload(mock_entry.entry_id)
        await hass.async_block_till_done()

        assert mock_entry.state == ConfigEntryState.NOT_LOADED


class TestReloadEntry:
    """Tests for reloading a config entry."""

    async def test_reload_entry(
        self,
        hass: HomeAssistant,
        mock_entry,
        mock_mqtt_setup,
    ):
        """Test reloading a config entry."""
        mock_entry.add_to_hass(hass)

        await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()

        assert mock_entry.state == ConfigEntryState.LOADED

        # Reload
        await hass.config_entries.async_reload(mock_entry.entry_id)
        await hass.async_block_till_done()

        assert mock_entry.state == ConfigEntryState.LOADED

    async def test_update_listener_triggers_reload(
        self,
        hass: HomeAssistant,
        mock_entry,
        mock_mqtt_setup,
    ):
        """Test that updating entry data triggers a reload via the update listener."""
        mock_entry.add_to_hass(hass)

        await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()

        assert mock_entry.state == ConfigEntryState.LOADED

        # Update entry data to trigger the update listener
        hass.config_entries.async_update_entry(
            mock_entry, data={**mock_entry.data, CONF_HOST: "new-host.local"}
        )
        await hass.async_block_till_done()

        assert mock_entry.state == ConfigEntryState.LOADED


class TestStopDisconnect:
    """Tests for disconnecting MQTT when Home Assistant stops."""

    async def test_mqtt_disconnects_on_hass_stop(
        self,
        hass: HomeAssistant,
        mock_entry,
        mock_mqtt_setup,
    ):
        """Test that the MQTT client is disconnected on Home Assistant stop."""
        mock_entry.add_to_hass(hass)

        await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()

        assert mock_entry.state == ConfigEntryState.LOADED
        mock_mqtt_setup.async_disconnect.assert_not_called()

        hass.bus.async_fire(EVENT_HOMEASSISTANT_STOP)
        await hass.async_block_till_done()

        mock_mqtt_setup.async_disconnect.assert_called_once()


def _cert_path(hass: HomeAssistant, entry_id: str) -> Path:
    return Path(hass.config.path("www", DOMAIN, f"eaton_ups_client_{entry_id}.pem"))


def _write_cert(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(MOCK_CLIENT_CERT)


class TestClientCertFile:
    """Tests for the client certificate download file."""

    @pytest.mark.usefixtures("mock_mqtt_setup")
    async def test_cert_file_saved_with_upload_issue(
        self,
        hass: HomeAssistant,
        mock_entry_no_certs,
    ):
        """Test that cert file is saved when the cert upload issue is created."""
        mock_entry_no_certs.add_to_hass(hass)

        generated_cert = "-----BEGIN CERTIFICATE-----\nGEN\n-----END CERTIFICATE-----"
        generated_key = (
            "-----BEGIN RSA PRIVATE KEY-----\nGEN\n-----END RSA PRIVATE KEY-----"
        )

        with (
            patch(
                "custom_components.eaton_ups_mqtt.async_fetch_server_certificate",
                return_value=MOCK_SERVER_CERT,
            ),
            patch(
                "custom_components.eaton_ups_mqtt.async_generate_client_certificate",
                return_value=(generated_cert, generated_key),
            ),
        ):
            await hass.config_entries.async_setup(mock_entry_no_certs.entry_id)
            await hass.async_block_till_done()

        assert async_get_issue_registry(hass).async_get_issue(
            DOMAIN, f"cert_upload_{mock_entry_no_certs.entry_id}"
        )
        cert_path = _cert_path(hass, mock_entry_no_certs.entry_id)
        assert cert_path.read_text() == generated_cert

    @pytest.mark.usefixtures("mock_mqtt_setup")
    async def test_successful_setup_removes_cert_files_without_issue(
        self,
        hass: HomeAssistant,
        mock_entry,
        mock_config_entry_data,
    ):
        """Test that setup keeps only cert files of entries with an open issue."""
        pending_entry, disabled_entry = (
            MockConfigEntry(
                domain=DOMAIN,
                data=mock_config_entry_data,
                entry_id=entry_id,
                disabled_by=ConfigEntryDisabler.USER,
            )
            for entry_id in ("pending_entry_id", "disabled_entry_id")
        )
        for entry in (pending_entry, disabled_entry, mock_entry):
            entry.add_to_hass(hass)
        async_create_issue(
            hass,
            DOMAIN,
            f"cert_upload_{pending_entry.entry_id}",
            is_fixable=False,
            severity=IssueSeverity.WARNING,
            translation_key="cert_upload_required",
        )
        own_cert = _cert_path(hass, mock_entry.entry_id)
        pending_cert = _cert_path(hass, pending_entry.entry_id)
        disabled_cert = _cert_path(hass, disabled_entry.entry_id)
        removed_cert = _cert_path(hass, "removed_entry_id")
        for path in (own_cert, pending_cert, disabled_cert, removed_cert):
            _write_cert(path)

        await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()

        assert mock_entry.state == ConfigEntryState.LOADED
        assert not own_cert.exists()
        assert not disabled_cert.exists()
        assert not removed_cert.exists()
        assert pending_cert.exists()

    @pytest.mark.usefixtures("mock_mqtt_setup")
    async def test_cert_file_removal_failure_does_not_fail_setup(
        self,
        hass: HomeAssistant,
        mock_entry,
        caplog: pytest.LogCaptureFixture,
    ):
        """Test that a cert file that cannot be removed only logs a warning."""
        mock_entry.add_to_hass(hass)
        _write_cert(_cert_path(hass, mock_entry.entry_id))

        with patch.object(Path, "unlink", side_effect=PermissionError("denied")):
            await hass.config_entries.async_setup(mock_entry.entry_id)
            await hass.async_block_till_done()

        assert mock_entry.state == ConfigEntryState.LOADED
        assert "Failed to remove client certificate files: denied" in caplog.text

    @pytest.mark.usefixtures("mock_mqtt_setup")
    async def test_successful_setup_removes_empty_cert_dir(
        self,
        hass: HomeAssistant,
        mock_entry,
    ):
        """Test that setup removes the cert directory once it is empty."""
        mock_entry.add_to_hass(hass)
        cert_path = _cert_path(hass, mock_entry.entry_id)
        _write_cert(cert_path)

        await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()

        assert not cert_path.parent.exists()

    @pytest.mark.usefixtures("mock_mqtt_setup")
    async def test_successful_setup_without_cert_dir(
        self,
        hass: HomeAssistant,
        mock_entry,
    ):
        """Test that setup without a cert directory does not create one."""
        mock_entry.add_to_hass(hass)

        await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()

        assert mock_entry.state == ConfigEntryState.LOADED
        assert not _cert_path(hass, mock_entry.entry_id).parent.exists()

    async def test_remove_entry_deletes_issue_and_cert_file(
        self,
        hass: HomeAssistant,
        mock_entry,
        mock_mqtt_setup,
    ):
        """Test that removing an entry deletes its cert upload issue and file."""
        mock_mqtt_setup.async_setup.side_effect = AUTHENTICATION_FAILURE
        mock_entry.add_to_hass(hass)
        await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()
        cert_path = _cert_path(hass, mock_entry.entry_id)
        assert cert_path.exists()

        await hass.config_entries.async_remove(mock_entry.entry_id)
        await hass.async_block_till_done()

        assert not async_get_issue_registry(hass).async_get_issue(
            DOMAIN, f"cert_upload_{mock_entry.entry_id}"
        )
        assert not cert_path.parent.exists()


class TestCertificateEnrolment:
    """Tests for client certificate enrolment during setup."""

    @pytest.fixture
    def mock_generated_certs(self):
        """Mock certificate fetching and generation."""
        with (
            patch(
                "custom_components.eaton_ups_mqtt.async_fetch_server_certificate",
                return_value=MOCK_SERVER_CERT,
            ),
            patch(
                "custom_components.eaton_ups_mqtt.async_generate_client_certificate",
                return_value=(MOCK_CLIENT_CERT, MOCK_CLIENT_KEY),
            ),
        ):
            yield

    def _get_issue(self, hass: HomeAssistant, entry: MockConfigEntry):
        return async_get_issue_registry(hass).async_get_issue(
            DOMAIN, f"cert_upload_{entry.entry_id}"
        )

    @pytest.mark.usefixtures("mock_mqtt_setup", "mock_generated_certs")
    @pytest.mark.parametrize(
        "enrolment", [EnrolmentResult.ENROLLED, EnrolmentResult.ACCEPTED]
    )
    async def test_generated_cert_enrolled_connects(
        self,
        hass: HomeAssistant,
        mock_entry_no_certs,
        mock_enrol,
        enrolment,
    ):
        """Test that setup connects right away once the UPS trusts the new cert."""
        mock_enrol.return_value = enrolment
        mock_entry_no_certs.add_to_hass(hass)

        await hass.config_entries.async_setup(mock_entry_no_certs.entry_id)
        await hass.async_block_till_done()

        assert mock_entry_no_certs.state == ConfigEntryState.LOADED
        assert mock_enrol.call_args.args[1:] == ("ups.example.local", MOCK_CLIENT_CERT)
        assert self._get_issue(hass, mock_entry_no_certs) is None

    @pytest.mark.usefixtures("mock_generated_certs")
    async def test_generated_cert_pairing_closed(
        self,
        hass: HomeAssistant,
        mock_entry_no_certs,
        mock_mqtt_setup,
        mock_enrol,
    ):
        """Test that a closed pairing window raises pairing instructions."""
        mock_enrol.return_value = EnrolmentResult.PAIRING_CLOSED
        mock_entry_no_certs.add_to_hass(hass)

        await hass.config_entries.async_setup(mock_entry_no_certs.entry_id)
        await hass.async_block_till_done()

        assert mock_entry_no_certs.state == ConfigEntryState.SETUP_RETRY
        mock_mqtt_setup.async_setup.assert_not_called()
        issue = self._get_issue(hass, mock_entry_no_certs)
        assert issue is not None
        assert "Pairing with clients" in issue.translation_placeholders["instructions"]
        cert_path = _cert_path(hass, mock_entry_no_certs.entry_id)
        assert cert_path.read_text() == MOCK_CLIENT_CERT

    async def _setup_then_retry(
        self, hass: HomeAssistant, entry: MockConfigEntry, mock_enrol, enrolment
    ):
        """Set up with pairing closed, then retry with the given enrolment."""
        mock_enrol.return_value = EnrolmentResult.PAIRING_CLOSED
        entry.add_to_hass(hass)
        await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        mock_enrol.return_value = enrolment
        await hass.config_entries.async_reload(entry.entry_id)
        await hass.async_block_till_done()

    @pytest.mark.usefixtures("mock_generated_certs")
    async def test_retry_skips_mqtt_while_pairing_closed(
        self,
        hass: HomeAssistant,
        mock_entry_no_certs,
        mock_mqtt_setup,
        mock_enrol,
    ):
        """Test that retries do not connect while the UPS refuses the cert."""
        await self._setup_then_retry(
            hass, mock_entry_no_certs, mock_enrol, EnrolmentResult.PAIRING_CLOSED
        )

        assert mock_entry_no_certs.state == ConfigEntryState.SETUP_RETRY
        mock_mqtt_setup.async_setup.assert_not_called()
        assert self._get_issue(hass, mock_entry_no_certs) is not None

    @pytest.mark.usefixtures("mock_generated_certs", "mock_mqtt_setup")
    @pytest.mark.parametrize(
        "enrolment", [EnrolmentResult.ENROLLED, EnrolmentResult.UNAVAILABLE]
    )
    async def test_retry_connects_after_pending_upload(
        self,
        hass: HomeAssistant,
        mock_entry_no_certs,
        mock_enrol,
        enrolment,
    ):
        """Test that a retry connects once the UPS may trust the cert."""
        await self._setup_then_retry(hass, mock_entry_no_certs, mock_enrol, enrolment)

        assert mock_entry_no_certs.state == ConfigEntryState.LOADED
        assert self._get_issue(hass, mock_entry_no_certs) is None
        assert not _cert_path(hass, mock_entry_no_certs.entry_id).exists()

    @pytest.mark.parametrize("failure", CONNECTION_FAILURES)
    async def test_failed_connection_uploads_and_retries(
        self,
        hass: HomeAssistant,
        mock_entry,
        mock_mqtt_setup,
        mock_enrol,
        failure,
    ):
        """Test that the cert is uploaded and the connection retried."""
        mock_mqtt_setup.async_setup.side_effect = failure
        mock_enrol.return_value = EnrolmentResult.ENROLLED
        mock_entry.add_to_hass(hass)

        await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()

        assert mock_entry.state == ConfigEntryState.SETUP_RETRY
        assert self._get_issue(hass, mock_entry) is None

    @pytest.mark.parametrize("failure", CONNECTION_FAILURES)
    async def test_failed_connection_waits_for_pairing(
        self,
        hass: HomeAssistant,
        mock_entry,
        mock_mqtt_setup,
        mock_enrol,
        failure,
    ):
        """Test that a refused upload raises pairing instructions and retries."""
        mock_mqtt_setup.async_setup.side_effect = failure
        mock_enrol.return_value = EnrolmentResult.PAIRING_CLOSED
        mock_entry.add_to_hass(hass)

        await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()

        assert mock_entry.state == ConfigEntryState.SETUP_RETRY
        issue = self._get_issue(hass, mock_entry)
        assert issue is not None
        assert "Pairing with clients" in issue.translation_placeholders["instructions"]

    @pytest.mark.parametrize(
        "enrolment", [EnrolmentResult.ACCEPTED, EnrolmentResult.UNAVAILABLE]
    )
    async def test_connection_failure_without_issue(
        self,
        hass: HomeAssistant,
        mock_entry,
        mock_mqtt_setup,
        mock_enrol,
        enrolment,
    ):
        """Test that an unrelated connection failure raises no instructions."""
        mock_mqtt_setup.async_setup.side_effect = COMMUNICATION_FAILURE
        mock_enrol.return_value = enrolment
        mock_entry.add_to_hass(hass)

        await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()

        assert mock_entry.state == ConfigEntryState.SETUP_RETRY
        assert self._get_issue(hass, mock_entry) is None

    async def test_auth_failure_creates_issue(
        self,
        hass: HomeAssistant,
        mock_entry,
        mock_mqtt_setup,
        mock_enrol,
    ):
        """Test that a rejected cert that cannot be uploaded raises instructions."""
        mock_mqtt_setup.async_setup.side_effect = AUTHENTICATION_FAILURE
        mock_enrol.return_value = EnrolmentResult.UNAVAILABLE
        mock_entry.add_to_hass(hass)

        await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()

        assert mock_entry.state == ConfigEntryState.SETUP_ERROR
        issue = self._get_issue(hass, mock_entry)
        assert issue is not None
        instructions = issue.translation_placeholders["instructions"]
        assert "Pairing with clients" not in instructions
