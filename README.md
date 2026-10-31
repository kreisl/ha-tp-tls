# Triple Solar heat pump 5: local Modbus TLS demo

This repository contains a **read-only local demo** and a Home Assistant custom integration for a Triple Solar PVT heat pump 5. Both use Modbus TLS and read six input registers, then calculate an estimated COP. Neither writes heat pump settings.

The protocol and register addresses come from Triple Solar's [Modbus API](https://kennisbank.triplesolar.eu/modbus/modbus-api) and [pairing guide](https://kennisbank.triplesolar.eu/modbus/modbus-tls-bootstrapping-pairing). The pairing exchange follows the [manufacturer's public demo](https://gitlab.com/triple-solar/public/modbus-demo). Triple Solar advertises Modbus TLS via `_mbap-s._tcp` and its pairing service via `_ts-csr._tcp` on the local network.

## Requirements

- [uv](https://docs.astral.sh/uv/getting-started/installation/) on a computer connected to the heat pump's local network. The project requests Python 3.11 or later; uv can install it if needed.
- Access to **My Triple Solar** to enable pairing mode for the first run.
- Local mDNS traffic (UDP 5353) and connectivity to the heat pump's Modbus TLS port (normally 802). Pairing also uses a temporary HTTPS port advertised via mDNS.

## Run on Windows PowerShell with uv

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

The output is JSON with operating state, hot water tank and heating supply temperatures, compressor frequency, electrical power, thermal power, and estimated COP. Thermal power can be negative while cooling. Estimated COP is the instantaneous heating ratio of thermal power to electrical power; it is `null` while cooling, idle, or when a required measurement is unavailable. An optional register that is unavailable appears with a `null` value and an error label. These values are from the first heat pump module; a Duo setup needs additional module registers.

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

## Certificate and network behavior

Pairing starts with a self-signed HTTPS service, so the first exchange uses trust on first use. The command prints the received root CA's SHA-256 fingerprint. Keep the computer on a trusted local network during pairing and verify the fingerprint through an independent source if Triple Solar provides one.

Later Modbus TLS connections validate the server certificate against the stored root CA and check its DNS name against the heat pump hostname saved at pairing. The key files under `certs/` are excluded from Git. Keep them private and back them up securely if needed. On Windows, protect that directory with your account's file permissions.

Discovery is limited to the same multicast network. If discovery fails, check that the computer and heat pump share a LAN/VLAN, that mDNS is allowed, and that pairing mode is still active. If pairing fails after the one-minute window, enable it again and rerun `pair`. If credentials already exist, the command refuses to overwrite them; use a new `--certs` directory to pair another device.

The demo reads each register separately because older heat pump firmware can reject a batch that includes an unimplemented register. The exact available values also depend on firmware and installation options. See the [manufacturer's register map](https://kennisbank.triplesolar.eu/modbus/modbus-api).

## Development check

```powershell
uv run python -m unittest discover -s tests -v
```

This check uses no heat pump. A successful live `read` still requires a paired physical device.

## Home Assistant integration (local development)

The HACS-compatible integration is in [`custom_components/triplesolar_tls/`](custom_components/triplesolar_tls/). It targets Home Assistant Core 2026.10.4, uses only packages already included in that release, and is intentionally read-only. It creates seven sensors: operating state, hot water tank temperature, heating supply temperature, compressor frequency, electrical power, thermal power, and estimated COP. It polls every 10 seconds and marks unavailable readings accordingly. Estimated COP has no unit and is unavailable when the compressor is stopped, thermal power is zero or negative, or electrical power is zero. Triple Solar documents a 30-second communication timeout when heating or cooling is set to Modbus control; faster polling provides a margin during normal operation but does not prevent a timeout if Home Assistant stops or the network fails. Heatcurve mode should not depend on that timeout.

Its UI setup browses the local network for advertised heat pumps so you can select one. You can instead enter the heat pump's IPv4 address if multicast discovery does not show it. The setup then prompts you to enable Modbus TLS pairing mode in My Triple Solar. Home Assistant creates **its own** client certificate. The root CA, client certificate, and private key are kept in Home Assistant's local config entry storage, outside the integration folder, so HACS updates do not replace them. Do not share Home Assistant backups containing that config entry.

When an address is entered manually, the integration queries that heat pump directly for its advertised Modbus service. Pairing likewise queries the selected device's advertised pairing service. Its normal Modbus connection verifies the server certificate against the paired root CA and checks the saved device hostname.

This repository has not been published or installed on Home Assistant Green yet. The `documentation` and `issue_tracker` entries in [`manifest.json`](custom_components/triplesolar_tls/manifest.json) contain `OWNER/REPOSITORY` placeholders that must be replaced with the eventual public GitHub repository URL before HACS can install it. After publication, add that URL in HACS as a custom **Integration** repository, install it, and add **Triple Solar TLS** under Settings → Devices & services. The Green must reach the heat pump at its local IP; your Windows demo's `certs/` directory is not copied over.

Local checks:

```powershell
uv run python -m unittest discover -s tests -v
uv run python -m compileall -q custom_components
```

The code has been checked with a live TLS read using the paired demo certificates. The Home Assistant config flow, entity registration, and HACS installation still need to be verified on Green.
