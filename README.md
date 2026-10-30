# Triple Solar heat pump 5: local Modbus TLS demo

This is a **read-only local demo** for a Triple Solar PVT heat pump 5. It pairs once, stores a client certificate, then makes one TLS connection and reads six input registers. It does not write any heat pump settings or install anything into Home Assistant.

The protocol and register addresses come from Triple Solar's [Modbus API](https://kennisbank.triplesolar.eu/modbus/modbus-api) and [pairing guide](https://kennisbank.triplesolar.eu/modbus/modbus-tls-bootstrapping-pairing). The pairing exchange follows the [manufacturer's public demo](https://gitlab.com/triple-solar/public/modbus-demo). Triple Solar advertises Modbus TLS via `_mbap-s._tcp` and its pairing service via `_ts-csr._tcp` on the local network.

## Requirements

- Python 3.11 or later on a computer connected to the heat pump's local network.
- Access to **My Triple Solar** to enable pairing mode for the first run.
- Local mDNS traffic (UDP 5353) and connectivity to the heat pump's Modbus TLS port (normally 802). Pairing also uses a temporary HTTPS port advertised via mDNS.

## Run on Windows PowerShell

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
```

Enable pairing mode in My Triple Solar and immediately run:

```powershell
.\.venv\Scripts\triplesolar-demo.exe pair
```

The pairing window lasts at most one minute. The command saves `certs/root_ca.pem`, `certs/client_cert.pem`, `certs/client_key.pem`, and `certs/device_hostname.txt`.

Then read one snapshot:

```powershell
.\.venv\Scripts\triplesolar-demo.exe read
```

The output is JSON with operating state, hot water tank and heating supply temperatures, compressor frequency, electrical power, and thermal power. Thermal power can be negative while cooling. An optional register that is unavailable appears with a `null` value and an error label. These values are from the first heat pump module; a Duo setup needs additional module registers.

To use a different private credential location, put `--certs PATH` before the command. For example:

```powershell
.\.venv\Scripts\triplesolar-demo.exe --certs C:\heatpump-certs read
```

## Certificate and network behavior

Pairing starts with a self-signed HTTPS service, so the first exchange uses trust on first use. The command prints the received root CA's SHA-256 fingerprint. Keep the computer on a trusted local network during pairing and verify the fingerprint through an independent source if Triple Solar provides one.

Later Modbus TLS connections validate the server certificate against the stored root CA and check its DNS name against the heat pump hostname saved at pairing. The key files under `certs/` are excluded from Git. Keep them private and back them up securely if needed. On Windows, protect that directory with your account's file permissions.

Discovery is limited to the same multicast network. If discovery fails, check that the computer and heat pump share a LAN/VLAN, that mDNS is allowed, and that pairing mode is still active. If pairing fails after the one-minute window, enable it again and rerun `pair`. If credentials already exist, the command refuses to overwrite them; use a new `--certs` directory to pair another device.

The demo reads each register separately because older heat pump firmware can reject a batch that includes an unimplemented register. The exact available values also depend on firmware and installation options. See the [manufacturer's register map](https://kennisbank.triplesolar.eu/modbus/modbus-api).

## Development check

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

This check uses no heat pump. A successful live `read` still requires a paired physical device. Once the local demo works, its TLS connection and register definitions can be reused in a Home Assistant custom integration.
