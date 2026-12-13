"""Shared argparse types used by both CLI surfaces."""

from __future__ import annotations

import argparse
import re
from datetime import datetime


def validate_date(value: str) -> str:
    """argparse type for ``YYYY-MM-DD``."""
    try:
        parsed = datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"Invalid date format: {value}. Expected YYYY-MM-DD"
        )
    return parsed.strftime("%Y-%m-%d")


def validate_month(value: str) -> str:
    """argparse type for ``YYYY-MM``."""
    if not re.match(r"^\d{4}-\d{2}$", value):
        raise argparse.ArgumentTypeError(
            f"Invalid month format: {value}. Expected YYYY-MM"
        )
    try:
        datetime.strptime(value, "%Y-%m")
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"Invalid month format: {value}. Expected YYYY-MM"
        )
    return value


def positive_seconds(value: str) -> float:
    """argparse type for a strictly positive number of seconds."""
    try:
        seconds = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"Invalid seconds: {value}")
    if seconds <= 0:
        raise argparse.ArgumentTypeError("Seconds must be greater than 0")
    return seconds


def positive_int(value: str) -> int:
    """argparse type for a strictly positive integer."""
    try:
        number = int(value)
    except ValueError:
        raise argparse.ArgumentTypeError(f"Invalid integer: {value}")
    if number <= 0:
        raise argparse.ArgumentTypeError("Value must be greater than 0")
    return number
