"""Module entrypoint for ``python -m obsidian_ai_hub``.

The resident ``--hitl-worker`` process is routed straight to the HITL worker
entrypoint so it does not import the full CLI module graph (embeddings, torch,
Whisper, ...) just to idle. The subcommand form ``hitl worker`` gets the same
shortcut. Any other invocation goes through the regular CLI router.
"""

import sys

if __name__ == "__main__":
    argv = sys.argv[1:]
    if argv == ["--hitl-worker"] or argv == ["hitl", "worker"]:
        from obsidian_ai_hub.hitl.worker import main as hitl_worker_main

        raise SystemExit(hitl_worker_main())

    from obsidian_ai_hub.cli import main as cli_main

    raise SystemExit(cli_main())
