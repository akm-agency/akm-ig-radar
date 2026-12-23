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
TARGET_SITE_BYTES = 900_000_000  # Leave headroom for incoming assets and an encrypted-data refresh.
MIN_IMAGE_BYTES = 48 * 1024  # Do not silently make preview images arbitrarily small.
REQUIRED_FILES = (
    Path("index.html"),
    Path("data/network.enc"),
    Path("data/live.enc"),
    Path("data/hourly-observations.enc"),
)


def copy_jpeg(source: Path, destination: Path, max_bytes: int) -> None:
    if source.stat().st_size <= max_bytes:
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
            if encoded.tell() <= max_bytes:
                destination.write_bytes(encoded.getbuffer())
                return
        image.thumbnail(
            (max(1, image.width * 4 // 5), max(1, image.height * 4 // 5)),
            Image.Resampling.LANCZOS,
        )


def is_preview_jpeg(source: Path) -> bool:
    return source.parts[0] == "m" and source.suffix.lower() in {".jpg", ".jpeg"}


def image_budget(sources: list[Path]) -> int:
    """Find the largest per-preview cap that fits the artifact budget."""
    fixed_bytes = 0
    jpeg_sizes = []
    for source in sources:
        size = source.stat().st_size
        if is_preview_jpeg(source):
            jpeg_sizes.append(size)
        else:
            fixed_bytes += size

    def projected(cap: int) -> int:
        return fixed_bytes + sum(min(size, cap) for size in jpeg_sizes)

    if projected(MAX_IMAGE_BYTES) <= TARGET_SITE_BYTES:
        return MAX_IMAGE_BYTES
    # Preserve the quality floor even if it cannot meet the soft target;
    # the existing hard budget still fails closed at the end of the build.
    lo, hi = MIN_IMAGE_BYTES, MAX_IMAGE_BYTES
    if projected(lo) > TARGET_SITE_BYTES:
        return lo
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if projected(mid) <= TARGET_SITE_BYTES:
            lo = mid
        else:
            hi = mid - 1
    return lo


def prepare_site(destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=False)
    tracked = subprocess.check_output(["git", "ls-files", "-z"]).split(b"\0")
    sources = []
    for entry in tracked:
        if not entry:
            continue
        source = Path(entry.decode("utf-8"))
        if source.parts[0] in {".github", ".gitignore"}:
            continue
        if source.is_symlink() or not source.is_file():
            raise ValueError(f"Pages expects a regular file: {source}")
        sources.append(source)

    cap = image_budget(sources)
    print(f"Pages JPEG preview cap: {cap:,} bytes (target {TARGET_SITE_BYTES:,})", flush=True)
    total_bytes = 0
    for source in sources:
        target = destination / source
        target.parent.mkdir(parents=True, exist_ok=True)
        if is_preview_jpeg(source):
            copy_jpeg(source, target, cap)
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
