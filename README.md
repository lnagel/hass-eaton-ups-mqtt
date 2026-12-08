# Eaton UPS MQTT Integration for Home Assistant

[![GitHub Release](https://img.shields.io/github/v/release/lnagel/hass-eaton-ups-mqtt)](https://github.com/lnagel/hass-eaton-ups-mqtt/releases)
[![License](https://img.shields.io/github/license/lnagel/hass-eaton-ups-mqtt)](https://github.com/lnagel/hass-eaton-ups-mqtt/blob/main/LICENSE)
[![Marketplace](https://img.shields.io/badge/Home_Assistant-Marketplace-41BDF5.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=lnagel&repository=hass-eaton-ups-mqtt&category=integration)
[![CI](https://img.shields.io/github/actions/workflow/status/lnagel/hass-eaton-ups-mqtt/checks.yml?branch=main&label=tests)](https://github.com/lnagel/hass-eaton-ups-mqtt/actions)
[![codecov](https://codecov.io/gh/lnagel/hass-eaton-ups-mqtt/branch/main/graph/badge.svg)](https://codecov.io/gh/lnagel/hass-eaton-ups-mqtt)

A Home Assistant integration that connects to Eaton UPS devices through their Network-M2/M3 management card via MQTT to monitor power status and battery levels. This integration provides:

- Device Information
  - Model, serial number, firmware details
  - UPS operating mode and health status
  - System alarms and fault conditions

- Power Metrics
  - Input/Output voltage, current, and frequency
  - Active and apparent power measurements
  - Power factor and load percentage
  - Energy consumption statistics

- Battery Information
  - Charge level and remaining runtime
  - Charging status and mode (e.g., ABM)
  - Battery test results and health
  - Installation and replacement dates

- Environmental Monitoring
  - Temperature status
  - Fan and system alerts

## Requirements

- An Eaton UPS device with Network-M2 or Network-M3 management card
- Home Assistant 2026.11.0 or newer

## Installation

[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=lnagel&repository=hass-eaton-ups-mqtt&category=integration)

1. Open **Settings > Marketplace** in Home Assistant, or use the button above.
2. Search for "Eaton UPS MQTT" and select **Install**.
3. Continue with the integration setup when prompted.
4. Enter your UPS hostname/IP and MQTT port (certificates are auto-generated).
5. Start **Pairing with clients** under **Settings > Certificate** in your UPS web interface, and the client certificate is uploaded automatically. Otherwise, check **Settings > System > Repairs** to download the client certificate and import it in the UPS web interface.
   While that repair is open, the client certificate (without its private key) can be downloaded from `/local/eaton_ups_mqtt/` without logging in. It is deleted once Home Assistant connects with it.

## Configuration

Press **Configure** on the integration card to set the **measurement update interval**.

The Network-M2/M3 card publishes measurements continuously, and every reading that
changes is written to the Home Assistant database. On a Network-M2 publishing at
roughly 1.8 messages per second this produces about 11,600 recorder rows per hour
for a single UPS. The update interval limits how often measurement values —
voltage, current, power, load — are written to Home Assistant.

| Interval | Rows/hour | Reduction |
| -------: | --------: | --------: |
| 0 (off)  |    11,605 |         — |
| 5s (default) | 10,472 |       10% |
| 15s      |     5,788 |       50% |
| 30s      |     3,369 |       71% |
| 60s      |     1,845 |       84% |

Status changes and alarms — on battery, low battery, operating mode — are always
written immediately and are never delayed by this setting. Changing the interval
takes effect straight away without reconnecting to the UPS.

Long-term statistics remain accurate at any interval, since Home Assistant computes
a time-weighted mean. Longer intervals do reduce the resolution of the 5-minute
min/max values, so short spikes may be missed.

## Repository Overview

This repository contains multiple files, here is an overview:

| File                                 | Purpose                                                                                                                | Documentation                                                                                                                  |
|--------------------------------------|------------------------------------------------------------------------------------------------------------------------|--------------------------------------------------------------------------------------------------------------------------------|
| `.devcontainer.json`                 | Used for development/testing with Visual Studio Code.                                                                  | [Documentation](https://code.visualstudio.com/docs/remote/containers)                                                          |
| `.github/ISSUE_TEMPLATE/*.yml`       | Templates for the issue tracker                                                                                        | [Documentation](https://help.github.com/en/github/building-a-strong-community/configuring-issue-templates-for-your-repository) |
| `custom_components/eaton_ups_mqtt/*` | Integration files, this is where everything happens.                                                                   | [Documentation](https://developers.home-assistant.io/docs/creating_component_index)                                            |
| `CONTRIBUTING.md`                    | Guidelines on how to contribute.                                                                                       | [Documentation](https://help.github.com/en/github/building-a-strong-community/setting-guidelines-for-repository-contributors)  |
| `LICENSE`                            | The license file for the project.                                                                                      | [Documentation](https://help.github.com/en/github/creating-cloning-and-archiving-repositories/licensing-a-repository)          |
| `README.md`                          | The file you are reading now, should contain info about the integration, installation, and configuration instructions. | [Documentation](https://help.github.com/en/github/writing-on-github/basic-writing-and-formatting-syntax)                       |
| `pyproject.toml`                     | Project metadata and Python dependencies for development/lint/testing this integration.                               | [Documentation](https://packaging.python.org/en/latest/guides/writing-pyproject-toml/)                                         |
| `uv.lock`                            | Lock file for reproducible dependency installation with uv.                                                            | [Documentation](https://docs.astral.sh/uv/)                                                                                     |

## Next steps

These are some next steps you may want to look into:
- Add tests to your integration, [`pytest-homeassistant`](https://github.com/home-assistant/core/tree/dev/packages/pytest-homeassistant) can help you get started.
- Add brand images (logo/icon) to https://github.com/home-assistant/brands.
- Create your first release.
- Share your integration on the [Home Assistant Forum](https://community.home-assistant.io/).
- Submit your integration to the [Marketplace catalog](https://contributors.home-assistant.io/marketplace/guides/catalog/).