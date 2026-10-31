"""Local text-to-speech for agent messages.

``normalize`` turns Markdown into speakable text, ``engine`` talks to the
configured provider (local ``mlx_audio.server`` or an OpenAI-compatible
endpoint), ``cache`` stores completed audio, and ``service`` ties a message id
to a stream. Design: ``docs/tts/specification.md``.
"""
