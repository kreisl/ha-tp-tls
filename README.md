# Triple Solar TLS for Home Assistant

Unofficial, read-only monitoring for the Triple Solar PVT heat pump 5 over local Modbus TLS. Only the first module is supported. Live Home Assistant verification is pending.

## Install and pair

Requires Home Assistant Core 2026.10.4 or later. The built-in Marketplace requires 2026.11 or later.

1. In **Settings → Marketplace → Add from link**, paste `https://github.com/kreisl/ha-tp-tls`.
2. Install **Triple Solar TLS (Unofficial)** and restart Home Assistant.
3. In **Settings → Devices & services → Add integration**, select **Triple Solar TLS (Unofficial)**.
4. Select the heat pump or enter its IPv4 address.
5. When prompted, enable **Modbus TLS pairing mode** in **My Triple Solar** and submit the Home Assistant form within one minute.

Pair only on a trusted LAN. Initial pairing trusts the device’s self-signed certificate. Protect Home Assistant backups containing the client private key.

**Modbus control warning** — If heating or cooling uses Modbus control, a network or Home Assistant outage can trigger the pump’s 30-second communication timeout.

## Sensors

Home Assistant reads operating state, temperatures, compressor frequency and power every 10 seconds. Energy estimates persist across restarts. Failed reads and gaps over 20 seconds break the calculation interval.

For the Energy dashboard, use **Electricity consumed (all modes)**. It includes standby and cooling. Adding mode-specific electricity totals would double-count usage.

Average COP is delivered heat divided by electricity for hot water, heating or both. It requires a valid interval with the compressor running and both power readings positive.

See Triple Solar’s [register map](https://kennisbank.triplesolar.eu/modbus/modbus-api) and [pairing guide](https://kennisbank.triplesolar.eu/modbus/modbus-tls-bootstrapping-pairing).

## Development

```sh
uv run python -m unittest discover -s tests
uv run ruff check custom_components tests
```

[MIT license](LICENSE)
