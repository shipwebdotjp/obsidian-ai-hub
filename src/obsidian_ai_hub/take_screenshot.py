import logging
import subprocess
from datetime import datetime
from pathlib import Path
from obsidian_ai_hub.utils import config

logger = logging.getLogger(__name__)


def get_unique_path(directory: Path, base_filename: str) -> Path:
    """
    If the target filename already exists, append a numeric suffix rather than overwriting.
    """
    path = directory / base_filename
    if not path.exists():
        return path

    stem = path.stem
    suffix = path.suffix
    counter = 1
    while True:
        new_path = directory / f"{stem}_{counter}{suffix}"
        if not new_path.exists():
            return new_path
        counter += 1


def _image_format(target_path: Path) -> str:
    suffix = target_path.suffix.lower()
    if suffix in {".jpg", ".jpeg"}:
        return "jpg"
    return "png"


def capture_screen(target_path: Path, display: int = 1, window_id: int | None = None):
    """
    Captures a macOS screenshot for a specific display or window and saves it to the target_path.

    The output format follows the target suffix: ``.jpg`` / ``.jpeg`` produce JPEG,
    otherwise PNG.
    """
    target_path.parent.mkdir(parents=True, exist_ok=True)
    image_format = _image_format(target_path)

    # Run screencapture via subprocess.run, not through a shell.
    if window_id is not None:
        cmd = [
            "screencapture",
            "-t",
            image_format,
            "-x",
            "-o",
            "-l",
            str(window_id),
            str(target_path),
        ]
        logger.info(f"Taking screenshot of window {window_id} to {target_path}")
    else:
        cmd = [
            "screencapture",
            "-t",
            image_format,
            "-x",
            "-D",
            str(display),
            str(target_path),
        ]
        logger.info(f"Taking screenshot on display {display} to {target_path}")

    try:
        subprocess.run(cmd, check=True, shell=False)
        logger.info("Screenshot captured successfully.")
    except subprocess.CalledProcessError as e:
        logger.error(f"Failed to capture screenshot: {e}")
        raise
    return str(target_path)


def main(display: int = 1, window_id: int | None = None):
    """
    Captures a macOS screenshot and saves it into the Obsidian inbox.
    """
    inbox_path = config.INBOX_PATH
    if not inbox_path.exists():
        logger.info(f"Creating inbox directory: {inbox_path}")
        inbox_path.mkdir(parents=True, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"screen_{timestamp}.png"
    target_path = get_unique_path(inbox_path, filename)

    return capture_screen(target_path, display, window_id)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description="Capture screenshot")
    parser.add_argument("--display", type=int, default=1, help="Display index")
    parser.add_argument(
        "--window-id", type=int, default=None, help="Window ID to capture"
    )
    args = parser.parse_args()
    main(display=args.display, window_id=args.window_id)
