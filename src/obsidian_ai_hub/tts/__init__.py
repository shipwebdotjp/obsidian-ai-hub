"""Local text-to-speech for agent messages.

``normalize`` turns Markdown into speakable text, ``engine`` talks to the local
``mlx_audio.server``, ``cache`` stores completed audio, and ``service`` ties a
message id to a stream. Design: ``docs/tts/specification.md``.
"""
