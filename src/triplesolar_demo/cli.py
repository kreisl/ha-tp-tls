"""Command line entry point for the local demo."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from pymodbus.exceptions import ModbusException

from .pairing import pair
from .reader import read_once


def main() -> int:
    parser = argparse.ArgumentParser(description="Read-only Triple Solar heat pump 5 Modbus TLS demo")
    parser.add_argument("--certs", type=Path, default=Path("certs"), help="Private credential directory (default: ./certs)")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("pair", help="Pair during the one-minute My Triple Solar window")
    commands.add_parser("read", help="Read status registers once over verified TLS")
    args = parser.parse_args()
    try:
        if args.command == "pair":
            hostname, fingerprint = pair(args.certs)
            print(f"Paired with {hostname}\nRoot CA SHA-256: {fingerprint}\nCredentials saved in {args.certs}")
        else:
            print(json.dumps(read_once(args.certs), indent=2, ensure_ascii=False))
    except (RuntimeError, FileNotFoundError, FileExistsError, ValueError, OSError, ModbusException) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
