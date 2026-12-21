# Triple Solar TLS for Home Assistant (unofficial)

**Independent community project.** This integration is not affiliated with, endorsed by, or supported by Triple Solar or the Home Assistant project.

Monitor a Triple Solar PVT heat pump 5 on your local network. The integration uses Modbus TLS to read temperatures, operating state and power and to estimate energy use and coefficient of performance (COP). It never writes settings. Only the first heat pump module is supported.

> **Testing status:** The command-line demo has read data from a live heat pump. Marketplace installation, pairing and sensor registration still need verification on a live Home Assistant system.

## Install from Home Assistant Marketplace

Use **Home Assistant 2026.11 or later** for the [built-in Marketplace](https://www.home-assistant.io/blog/2026/11/04/release-202611/). The integration itself requires Core 2026.10.4 or later. You don't need the command-line demo.

1. Open **Settings → Marketplace** and select **Add from link**.
2. Connect your GitHub account if prompted.
3. Paste `https://github.com/kreisl/ha-tp-tls` into the GitHub link field and select **Add**.
4. Open **Triple Solar TLS (Unofficial)** and select **Install**.
5. Restart Home Assistant.

## Pair your heat pump

Make sure Home Assistant can reach the heat pump on a trusted local network. Have **My Triple Solar** ready before starting.

1. Open **Settings → Devices & services → Add integration** and search for **Triple Solar TLS (Unofficial)**.
2. Select your heat pump or enter its IPv4 address if discovery finds nothing.
3. When prompted, enable **Modbus TLS pairing mode** in My Triple Solar and submit the Home Assistant form within one minute.

Home Assistant creates its own client certificate. Keep the demo credentials separate.

## Sensors and energy dashboard

The integration polls every 10 seconds and exposes 16 sensors covering operating state, two temperatures, compressor frequency, two power readings, three average COP values and seven estimated energy totals in kWh.

Use **Electricity consumed (all modes)** for Home Assistant's Energy dashboard. It includes positive power during standby and cooling and starts at installation of this feature. The other six counters track electricity and delivered heat for hot water, heating and both combined. Avoid adding overlapping counters together.

Each COP divides delivered heat by electricity for the same mode, counting only priority or no-priority operation with positive compressor frequency and positive readings for both powers. Each reading applies until the next successful poll. Failed reads and gaps over 20 seconds break the interval. COP becomes available after the first valid interval. Totals persist across restarts. Earlier COP sums are converted assuming 10 seconds per sample. Only the first heat pump module is covered.

## Network and credential precautions

Triple Solar documents a 30-second communication timeout when heating or cooling is set to Modbus control. Normal polling provides a margin, but a Home Assistant or network outage can still trigger the timeout. Heatcurve mode should not depend on that timeout. The root CA, client certificate, and private key are stored in Home Assistant's config entry data; protect backups containing that data. Pairing initially trusts the device's self-signed HTTPS service on the selected local IP, so pair only on a trusted LAN.

## Command-line demo

The protocol and register addresses come from Triple Solar's [Modbus API](https://kennisbank.triplesolar.eu/modbus/modbus-api) and [pairing guide](https://kennisbank.triplesolar.eu/modbus/modbus-tls-bootstrapping-pairing). The pairing exchange follows the [manufacturer's public demo](https://gitlab.com/triple-solar/public/modbus-demo). Triple Solar advertises Modbus TLS via `_mbap-s._tcp` and its pairing service via `_ts-csr._tcp` on the local network.

### Requirements

- [uv](https://docs.astral.sh/uv/getting-started/installation/) on a computer connected to the heat pump's local network. The project requests Python 3.14.2 or later, matching Home Assistant Core 2026.10.4; uv can install it if needed.
- Access to **My Triple Solar** to enable pairing mode for the first run.
- Local mDNS traffic (UDP 5353) and connectivity to the heat pump's Modbus TLS port (normally 802). Pairing also uses a temporary HTTPS port advertised via mDNS.

### Run on Windows PowerShell with uv

```powershell
uv sync
```

Enable pairing mode in My Triple Solar and immediately run:

```powershell
uv run triplesolar-demo pair
```

The pairing window lasts at most one minute. The command saves `certs/root_ca.pem`, `certs/client_cert.pem`, `certs/client_key.pem`, and `certs/device_hostname.txt`.

Then read one snapshot:

```powershell
uv run triplesolar-demo read
```

The output is JSON with operating state, hot water tank and heating supply temperatures, compressor frequency, electrical power, thermal power, `estimated_cop_dhw`, `estimated_cop_heating`, and combined `estimated_cop`. Thermal power can be negative while cooling. The command-line demo reads a single snapshot, so its COP values are instantaneous and `null` outside their matching operating states. The Home Assistant COP sensors maintain the running aggregates described above. An optional register that is unavailable appears with a `null` value and an error label. These values are from the first heat pump module; a Duo setup needs additional module registers.

If multicast discovery fails but you know the heat pump's IPv4 address, use `--host` before the command. This queries only that device for its advertised pairing or Modbus TLS service and port:

```powershell
uv run triplesolar-demo --host HEAT_PUMP_IP pair
uv run triplesolar-demo --host HEAT_PUMP_IP read
```

To use a different private credential location, put `--certs PATH` before the command. For example:

```powershell
uv run triplesolar-demo --certs C:\heatpump-certs read
```

`pyproject.toml` is the single source for runtime dependencies and the `uv_build` build backend. `uv.lock` pins the resolved versions, and `uv run` manages the project's `.venv` automatically.

### Certificate and network behavior

Pairing starts with a self-signed HTTPS service, so the first exchange uses trust on first use. The command prints the received root CA's SHA-256 fingerprint. Keep the computer on a trusted local network during pairing and verify the fingerprint through an independent source if Triple Solar provides one.

Later Modbus TLS connections validate the server certificate against the stored root CA and check its DNS name against the heat pump hostname saved at pairing. The key files under `certs/` are excluded from Git. Keep them private and back them up securely if needed. On Windows, protect that directory with your account's file permissions.

Discovery is limited to the same multicast network. If discovery fails, check that the computer and heat pump share a LAN/VLAN, that mDNS is allowed, and that pairing mode is still active. If pairing fails after the one-minute window, enable it again and rerun `pair`. If credentials already exist, the command refuses to overwrite them; use a new `--certs` directory to pair another device.

The demo reads each register separately because older heat pump firmware can reject a batch that includes an unimplemented register. The exact available values also depend on firmware and installation options. See the [manufacturer's register map](https://kennisbank.triplesolar.eu/modbus/modbus-api).

## Development checks

The Home Assistant integration is in [`custom_components/triplesolar_tls/`](custom_components/triplesolar_tls/). Its normal Modbus connection verifies the server certificate against the paired root CA and checks the saved device hostname. Run these local checks:

```powershell
uv run python -m unittest discover -s tests -v
uv run python -m compileall -q custom_components
```

The command-line demo has been checked with a live TLS read using paired demo certificates. The Home Assistant integration still needs live verification.

For a static type check of both the demo and integration, install the matching Home Assistant package as **type information only**:

```powershell
uv sync
uv pip install --no-deps --target .typecheck-deps homeassistant==2026.10.4 probatio==0.13.0
uv run ty check --extra-search-path .typecheck-deps
```

The `.typecheck-deps/` directory is excluded from Git. This check does not install Home Assistant's runtime dependencies or exercise the config flow on a live Home Assistant instance.

## License

[MIT](LICENSE)
