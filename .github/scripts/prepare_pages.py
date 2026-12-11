"""Copy the tracked site, resizing the large JPEGs only in the Pages artifact."""

import io
import shutil
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageOps

MAX_IMAGE_BYTES = 96 * 1024
MAX_IMAGE_EDGE = 1440
MAX_SITE_BYTES = 950_000_000
REQUIRED_FILES = (
    Path("index.html"),
    Path("data/network.enc"),
    Path("data/live.enc"),
    Path("data/hourly-observations.enc"),
)


def copy_jpeg(source: Path, destination: Path) -> None:
    if source.stat().st_size <= MAX_IMAGE_BYTES:
        shutil.copyfile(source, destination)
        return

    try:
        with Image.open(source) as original:
            image = ImageOps.exif_transpose(original).convert("RGB")
    except OSError:
        print(f"Keeping original asset that could not be resized: {source}", file=sys.stderr)
        shutil.copyfile(source, destination)
        return
    image.thumbnail((MAX_IMAGE_EDGE, MAX_IMAGE_EDGE), Image.Resampling.LANCZOS)
    while True:
        with io.BytesIO() as encoded:
            image.save(encoded, format="JPEG", quality=76, optimize=True)
            if encoded.tell() <= MAX_IMAGE_BYTES:
                destination.write_bytes(encoded.getbuffer())
                return
        image.thumbnail(
            (max(1, image.width * 4 // 5), max(1, image.height * 4 // 5)),
            Image.Resampling.LANCZOS,
        )


def prepare_site(destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=False)
    tracked = subprocess.check_output(["git", "ls-files", "-z"]).split(b"\0")
    total_bytes = 0
    for entry in tracked:
        if not entry:
            continue
        source = Path(entry.decode("utf-8"))
        if source.parts[0] in {".github", ".gitignore"}:
            continue
        if source.is_symlink() or not source.is_file():
            raise ValueError(f"Pages expects a regular file: {source}")

        target = destination / source
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.parts[0] == "m" and source.suffix.lower() in {".jpg", ".jpeg"}:
            copy_jpeg(source, target)
        else:
            shutil.copyfile(source, target)
        total_bytes += target.stat().st_size

    missing = [str(path) for path in REQUIRED_FILES if not (destination / path).is_file()]
    if missing:
        raise ValueError(f"Missing required Pages files: {', '.join(missing)}")
    if total_bytes > MAX_SITE_BYTES:
        raise ValueError(f"Pages files total {total_bytes:,} bytes; limit is {MAX_SITE_BYTES:,}")
    print(f"Prepared {total_bytes:,} bytes for GitHub Pages")


if __name__ == "__main__":
    prepare_site(Path(sys.argv[1]))
