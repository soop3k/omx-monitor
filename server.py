#!/usr/bin/env python3
"""Command-line entry point for OMX Agent Monitor."""

import argparse
from pathlib import Path

from monitor.http import serve
from monitor.service import Monitor


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", action="append", default=[], help="Project root; repeatable")
    parser.add_argument("--codex-home", action="append", default=[], help="Additional Codex home")
    parser.add_argument("--days", type=int, default=7, help="History window in days")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--include-codex", action="store_true", help="Include non-verified Codex threads")
    config = parser.parse_args()
    if not config.root:
        config.root = [str(Path.home() / "work"), str(Path.home() / "projects")]
    if config.days < 0 or not 1 <= config.port <= 65535:
        parser.error("days must be non-negative and port must be between 1 and 65535")
    return config


def main():
    config = parse_args()
    serve(Monitor(config), config.port)


if __name__ == "__main__":
    main()
