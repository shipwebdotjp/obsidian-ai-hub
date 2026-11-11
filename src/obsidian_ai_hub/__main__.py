"""Module entrypoint for ``python -m obsidian_ai_hub``.

The resident ``--hitl-worker`` process is routed straight to the HITL worker
entrypoint so it does not import the full CLI module graph (embeddings, torch,
Whisper, ...) just to idle. Any other invocation, including ``--hitl-worker``
combined with further flags, keeps using the regular CLI.
"""

import sys

if __name__ == "__main__":
    if sys.argv[1:] == ["--hitl-worker"]:
        from obsidian_ai_hub.hitl.worker import main as hitl_worker_main

        raise SystemExit(hitl_worker_main())

    from obsidian_ai_hub.main import main

    main()
