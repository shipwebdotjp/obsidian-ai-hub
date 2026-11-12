"""CLI wrapper for the backup synchronization service."""

from obsidian_ai_hub.backup.service import (
    BackupError,
    BackupReport,
    BackupTargetResult,
    run_backup,
)

__all__ = ["BackupError", "BackupReport", "BackupTargetResult", "main"]


def main() -> BackupReport:
    """Synchronize configured folders using rsync.

    Mirrors each configured source into its destination. If any rsync
    invocation fails the script exits with a non-zero code raised as
    :class:`BackupError`, which carries the per-target report.
    """
    return run_backup()


if __name__ == "__main__":
    main()
