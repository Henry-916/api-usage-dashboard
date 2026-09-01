from __future__ import annotations

import re
import shutil
import tempfile
from pathlib import Path
from urllib.request import Request, urlopen

PROJECT_ROOT = Path(__file__).resolve().parents[1]
VENDOR = PROJECT_ROOT / "app" / "static" / "vendor"

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
KEEP = ("latin", "latin-ext")
REQUIRED_FAMILIES = {
    "Inter": {400, 500, 600, 700},
    "JetBrains Mono": {500, 600, 700},
    "Plus Jakarta Sans": {600, 700, 800},
}
CHART_URL = "https://cdn.jsdelivr.net/npm/chart.js@4.5.1/dist/chart.umd.min.js"
CSS_URL = (
    "https://fonts.googleapis.com/css2?"
    "family=Inter:wght@400;500;600;700"
    "&family=JetBrains+Mono:wght@500;600;700"
    "&family=Plus+Jakarta+Sans:wght@600;700;800&display=swap"
)
BLOCK_RE = re.compile(r"/\*\s*([\w-]+)\s*\*/\s*(@font-face\s*\{[^}]*\})")
URL_RE = re.compile(r"url\((['\"]?)(https://fonts\.gstatic\.com/[^)'\"]+)\1\)")
FAMILY_RE = re.compile(r"font-family:\s*['\"]([^'\"]+)['\"]")
WEIGHT_RE = re.compile(r"font-weight:\s*(\d+)")


def get(url: str) -> bytes:
    req = Request(url, headers={"User-Agent": UA})
    with urlopen(req, timeout=60) as response:
        return response.read()


def parse_font_faces(css: str) -> list[tuple[str, str, str, int, str]]:
    blocks = BLOCK_RE.findall(css)
    if not blocks:
        raise RuntimeError("Google Fonts CSS did not contain subset-commented @font-face blocks")

    faces: list[tuple[str, str, str, int, str]] = []
    found: set[tuple[str, int, str]] = set()
    for subset, block in blocks:
        if subset not in KEEP:
            continue
        url_match = URL_RE.search(block)
        family_match = FAMILY_RE.search(block)
        weight_match = WEIGHT_RE.search(block)
        if not url_match or not family_match or not weight_match:
            raise RuntimeError(f"Unrecognized @font-face block for subset {subset!r}")
        url = url_match.group(2)
        family = family_match.group(1)
        weight = int(weight_match.group(1))
        faces.append((subset, block, url, weight, family))
        found.add((family, weight, subset))

    missing = [
        f"{family} {weight} {subset}"
        for family, weights in REQUIRED_FAMILIES.items()
        for weight in sorted(weights)
        for subset in KEEP
        if (family, weight, subset) not in found
    ]
    if missing:
        raise RuntimeError("Google Fonts CSS missing required faces: " + ", ".join(missing))
    return faces


def write_staging(tmp: Path) -> tuple[int, int]:
    chart = get(CHART_URL)
    if len(chart) < 10_000 or b"Chart" not in chart:
        raise RuntimeError("Chart.js download was empty or did not look like Chart.js")
    (tmp / "chart.umd.min.js").write_bytes(chart)

    css = get(CSS_URL).decode("utf-8")
    faces = parse_font_faces(css)
    font_dir = tmp / "fonts"
    font_dir.mkdir()
    out: list[str] = []
    seen: dict[str, str] = {}
    for subset, block, url, weight, family in faces:
        if url not in seen:
            original_name = url.rsplit("/", 1)[-1]
            name = f"{family.replace(' ', '')}-{weight}-{subset}-{original_name}"
            payload = get(url)
            if not payload:
                raise RuntimeError(f"Empty font download for {name}")
            (font_dir / name).write_bytes(payload)
            seen[url] = name
        out.append(block.replace(url, f"./fonts/{seen[url]}"))

    (tmp / "fonts.css").write_text(
        "/* Vendored from Google Fonts (latin + latin-ext subsets).\n"
        "   Regenerate with scripts/vendor_assets.py. CJK falls back to system fonts. */\n\n"
        + "\n\n".join(out)
        + "\n",
        encoding="utf-8",
    )
    return len(chart), len(seen)


def remove_dir(path: Path) -> bool:
    """Best-effort rmtree: a locked leftover must not abort an otherwise fine publish."""
    if not path.exists():
        return True
    try:
        shutil.rmtree(path)
        return True
    except OSError as exc:
        print(f"warning: could not remove {path}: {exc}")
        return False


def replace_dir(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    staging = dest.with_name(dest.name + ".new")
    backup = dest.with_name(dest.name + ".old")
    if not remove_dir(staging):
        raise RuntimeError(f"staging directory {staging} is in use")
    shutil.copytree(src, staging)
    if not remove_dir(backup):
        # A stale backup we cannot delete would also block dest.replace(backup),
        # so move this run's backup aside instead of failing the publish.
        index = 1
        while backup.exists():
            backup = dest.with_name(f"{dest.name}.old{index}")
            index += 1
    replaced = dest.exists()
    if replaced:
        dest.replace(backup)
    try:
        staging.replace(dest)
    except Exception:
        if replaced and backup.exists() and not dest.exists():
            backup.replace(dest)
        raise
    # The swap already succeeded; a locked file in the backup (Windows dev server
    # still serving the old bundle) must not fail the publish.
    remove_dir(backup)


def publish(tmp: Path) -> None:
    replace_dir(tmp, VENDOR)


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="vendor-assets-") as raw:
        tmp = Path(raw)
        chart_bytes, font_files = write_staging(tmp)
        publish(tmp)
    print("chart.umd.min.js", chart_bytes, "bytes")
    print("kept faces: required latin + latin-ext | woff2 files:", font_files)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
