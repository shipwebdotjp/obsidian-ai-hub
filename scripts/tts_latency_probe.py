"""Measure TTS time-to-first-byte and total time for the configured engine.

Manual diagnostic. It does **not** touch the database or the TTS cache, but it
does call the configured provider (with ``openai_compatible`` that can cost
money). Run it when playback times out or starts slowly:

    uv run python scripts/tts_latency_probe.py
    uv run python scripts/tts_latency_probe.py --lengths 20,50,100 --repeat 2
    uv run python scripts/tts_latency_probe.py --concurrent 2

Why bypass the app's guard: the probe raises the first-chunk guard to the
request timeout so the full synthesis time is visible for streaming engines
too. Non-streaming engines (Irodori / openai_compatible) already use the
request timeout, so their TTFB equals total generation time; rows marked
``WOULD TIMEOUT`` would still be aborted by the app.
"""

from __future__ import annotations

import argparse
import asyncio
import time

from obsidian_ai_hub.tts.engine import build_engine
from obsidian_ai_hub.utils import config

BASE_TEXT = (
    "本日予定しておりました公共エリア伝道ですが、あいにくの雨のため、"
    "残念ながら中止とさせていただきます。"
)


def sample_text(length: int) -> str:
    return (BASE_TEXT * ((length // len(BASE_TEXT)) + 1))[:length]


async def measure(engine, label: str, length: int, guard: float) -> None:
    text = sample_text(length)
    started = time.perf_counter()
    first_at: float | None = None
    total_bytes = 0
    try:
        async for chunk in engine.stream(text):
            if first_at is None:
                first_at = time.perf_counter() - started
            total_bytes += len(chunk)
        total = time.perf_counter() - started
        first = first_at if first_at is not None else total
        flag = "  WOULD TIMEOUT" if first > guard else ""
        print(
            f"{label:12s} chars={length:3d} ttfb={first:6.2f}s "
            f"total={total:6.2f}s bytes={total_bytes:7d}{flag}"
        )
    except Exception as exc:  # noqa: BLE001 - a probe must report, not crash
        print(f"{label:12s} chars={length:3d} ERROR {type(exc).__name__}: {exc}")


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--lengths",
        default="20,50,100",
        help="comma-separated sample lengths in characters (default: 20,50,100)",
    )
    parser.add_argument(
        "--repeat", type=int, default=1, help="measure each length N times"
    )
    parser.add_argument(
        "--concurrent",
        type=int,
        default=1,
        help="run N requests in parallel per length (simulates progressive prefetch)",
    )
    args = parser.parse_args()
    lengths = [int(value) for value in args.lengths.split(",") if value.strip()]

    engine = build_engine()
    streaming = bool(getattr(engine, "_stream", True))
    guard = float(config.TTS_FIRST_CHUNK_TIMEOUT_SECONDS)
    print(
        f"engine={engine.identity.engine} provider={engine.identity.provider} "
        f"model={engine.identity.model}"
    )
    print(
        f"streaming={streaming} first_chunk_timeout={guard:.1f}s "
        f"request_timeout={float(config.TTS_REQUEST_TIMEOUT_SECONDS):.1f}s"
    )
    if not streaming:
        print(
            "note: this engine returns one complete file, so ttfb == total "
            "generation time"
        )
    if engine.identity.provider != "mlx_audio":
        print("note: this calls the configured remote provider (may cost money)")
    print()

    # Deliberately bypass the app's first-chunk guard for measurement.
    engine._first_chunk_timeout = float(config.TTS_REQUEST_TIMEOUT_SECONDS)  # noqa: SLF001

    for round_index in range(max(1, args.repeat)):
        for length in lengths:
            if args.concurrent > 1:
                await asyncio.gather(
                    *[
                        measure(
                            engine,
                            f"r{round_index + 1}/c{index + 1}",
                            length,
                            guard,
                        )
                        for index in range(args.concurrent)
                    ]
                )
            else:
                await measure(engine, f"r{round_index + 1}", length, guard)


if __name__ == "__main__":
    asyncio.run(main())
