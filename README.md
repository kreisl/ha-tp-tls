# Triple Solar Modbus TLS for Home Assistant

**This is an unofficial Home Assistant integration. It is not affiliated with or endorsed by Triple Solar.**

It provides read-only monitoring for the Triple Solar PVT heat pump 5 over local Modbus TLS. Thermal power and compressor readings cover module 1. Electrical power covers the entire system. COP is intended for single-module installations.

## Install and pair

Requires Home Assistant Core 2026.10.4 or later. The built-in Marketplace requires 2026.11 or later.

1. In **Settings → Marketplace → Add from link**, paste `https://github.com/kreisl/ha-ts-tls`.
2. Install **Triple Solar Modbus TLS** and restart Home Assistant.
3. In **Settings → Devices & services**, look under **Discovered** for your heat pump and select **Configure**. Automatic discovery requires an IPv4 Modbus TLS advertisement with a hostname starting with `hpcb-`. Configured pumps are skipped.
4. If the pump is missing, choose **Add integration → Triple Solar Modbus TLS** and select the pump or enter its IPv4 address.
5. When prompted, enable **Modbus TLS pairing mode** in **My Triple Solar** and submit the Home Assistant form within one minute.

Pair only on a trusted LAN. Initial pairing trusts the device’s self-signed certificate. Protect Home Assistant backups containing the client private key.

**Modbus control warning** — If heating or cooling uses Modbus control, a network or Home Assistant outage can trigger the pump’s 30-second communication timeout.

## Sensors

Home Assistant reads operating state, outdoor temperature (when available), hot water tank and heating supply temperatures, compressor frequency and power every 10 seconds. Energy estimates persist across restarts. A failed poll retries once after 2 seconds. If both attempts fail, sensors become unavailable until the next successful poll. The last successful reading supplies power for intervals up to 20 seconds.

**Total electric power** uses only register `0x001A` (firmware 2026.11.12.0 or later). If unsupported, electrical power, electrical energy and COP sensors are unavailable. Existing energy counters continue from their stored values, including historical module readings. COP averages start fresh when upgrading from module power.

**Compressor starts** reads the module 1 hardware counter (`0x0683`). **Compressor starts today** adds changes since the first valid reading and resets at local midnight. Changes across gaps or restarts count on the day observed. A decrease from the highest 256 counter values to the lowest 256 is treated as a 16-bit rollover. Other decreases establish a new baseline. Both sensors are unavailable when the register is missing.

For longer intervals up to 60 seconds, the integration averages the two endpoint powers when the operating state and compressor running status match and the required readings are valid. Changes between samples can go undetected. Longer or incompatible intervals are skipped. Restarting starts a fresh interval. In the integration options, choose a maximum gap from 20 to 120 seconds. Select 20 to disable interpolation.

Diagnostics reset on integration reload or restart. Missed readings counts polls where both attempts failed. Interpolated duration counts seconds estimated across longer gaps. Data coverage is the percentage of time between the first and latest successful polls included in electrical energy calculations, including interpolation.

For the Energy dashboard, use **Electricity consumed (all modes)**. It includes standby and cooling. Adding mode-specific electricity totals would double-count usage.

Average COP is delivered heat divided by electricity for hot water, heating or both. During heating or hot water priority and non-priority states, each energy meter integrates its own available readings independently. Average COP uses only intervals with both powers available, including electricity consumed during startup and zero heat output. Negative thermal power contributes zero delivered heat. Standby, cooling and handover states are excluded from mode totals.

Instantaneous COP divides current thermal power by electrical power. It is unavailable when the mode is inactive or the readings are invalid. Daily, weekly, monthly and yearly COP divide delivered heat by electricity since the start of the current calendar period in Home Assistant's time zone. Weeks start on Monday. Each period has separate hot water, heating and combined sensors.

Period totals survive restarts and start collecting on installation or upgrade. They remain unavailable until the first valid interval in each period. Cumulative averages persist across restarts.

See Triple Solar’s [register map](https://kennisbank.triplesolar.eu/modbus/modbus-api) and [pairing guide](https://kennisbank.triplesolar.eu/modbus/modbus-tls-bootstrapping-pairing).

## Development

```sh
uv run python -m unittest discover -s tests
uv run ruff check custom_components tests
```

[MIT license](LICENSE)

## Releases

Set the version in `custom_components/triple_solar_modbus_tls/manifest.json`, commit it to main,
and push a matching tag without a leading v (for example, `git push origin 0.1.0-beta.1`
after creating the tag locally). GitHub Actions checks the integration, runs lint and tests,
then publishes the tagged source with generated notes. Tags ending in `-alpha.N`,
`-beta.N` or `-rc.N` produce pre-releases. Plain versions such as `0.1.0` produce stable releases.
