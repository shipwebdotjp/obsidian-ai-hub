"""Speech-to-text for the agent composer.

The server transcribes a short recording and returns plain text. Audio is not
persisted and no transcript row is stored: the composer sends the confirmed
message through the existing agent run API.

See ``docs/stt/specification.md``.
"""
