"""Turn the raw user-guide captures into the images docs/user_guide/ shows.

The captures are taken in a browser at twice the screen's resolution (see capture_helpers.js): a
1440 x 900 console saved as 2880 x 1800 PNGs, with numbered boxes drawn on the real page. This script
crops each one to the part a step is about, scales whole-window shots down to 1800 pixels wide, and
writes WebP (full colour; a 256-colour PNG loses small marks such as the green status dot).

    python scripts/user_guide/build_images.py --raw <folder of raw PNGs> [--out docs/user_guide/images]

IMAGES below is the list: the published name, the raw capture it comes from, and the crop. A crop
is (left, top, right, bottom) in raw pixels, or "card" for the sign-in pages, where the light card
in the middle of the page is found and kept with a margin. Prints each image's size and the width the
guide shows it at (half the pixel width, so the console appears at its real size, at most 900).
Changes: writes the images in --out.
"""
from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image

MAX_WIDTH = 1800
SHOW_MAX = 900

# (published name, raw capture, crop)
IMAGES: "list[tuple[str, str, object]]" = [
    ("sign-in", "01-sign-in", "card"),
    ("create-account-link", "02-create-account-link", "card"),
    ("register-form", "03-register-form", "card"),
    ("verify-code", "04-verify-code", "card"),
    ("console-overview", "10-console-overview", None),
    ("connect-form", "20-connect-form", None),
    ("connect-saved-key", "21-connect-saved-key", None),
    ("duo-passcode", "22-duo-passcode", None),
    ("connected-card", "23-connected-card", None),
    ("api-keys-dialog", "30-api-keys-dialog", None),
    ("cluster-models-dialog", "31-cluster-models-dialog", None),
    ("data-menu", "40-data-menu", None),
    ("folder-upload-progress", "43-folder-upload-progress", None),
    ("folder-chip", "44-folder-chip", None),
    ("uploads-panel", "45-uploads-panel", None),
    ("new-chat-button", "50-new-chat-button", None),
    ("mention-dataset", "51-mention-dataset", None),
    ("ask-question", "52-ask-question", None),
    ("after-send", "53-after-send", None),
    ("plan-card", "55-plan-card", (0, 0, 1008, 1330)),
    ("plan-not-available", "55b-plan-not-available", (0, 0, 1008, 1500)),
    ("plan-panel", "57-plan-panel", None),
    ("plan-edit-value", "58-plan-edit-value", None),
    ("reply-change", "59-reply-change", (0, 1000, 1008, 1648)),
    ("plan-revised", "59b-plan-revised", (930, 150, 2880, 1800)),
    ("run-this-plan", "60a-run-this-plan", (0, 300, 1008, 1648)),
    ("run-in-progress", "65-run-in-progress", None),
    ("run-card-open", "66-run-card-open", None),
    ("run-answer", "67-run-answer", None),
    ("run-results-block", "68-run-results-block", None),
    ("results-panel", "69-results-panel", None),
    ("preview-figure", "70b-preview-figure", (0, 0, 2880, 940)),
    ("preview-table", "70c-preview-table", (0, 0, 894, 400)),
    ("preview-pdf", "70d-preview-pdf", None),
    ("rerun-step", "71-rerun-step", (0, 280, 880, 672)),
    ("chat-menu", "90-chat-menu", None),
    ("files-datasets", "60-files-datasets", None),
    ("dataset-preview", "61-dataset-preview", None),
    ("dataset-metadata", "62-dataset-metadata", None),
    ("files-shared", "63-files-shared", (0, 0, 2340, 900)),
    ("files-outputs", "64-files-outputs", None),
    ("runs-list", "72-runs-list", None),
    ("run-usage", "73-run-usage", None),
    ("account-usage", "80-account-usage", None),
    ("account-budget", "81-account-budget", None),
    ("account-storage", "82-account-storage", None),
    ("account-password", "83-account-password", None),
    ("mcp-section", "85-mcp-section", None),
    ("mcp-token-created", "86-mcp-token-created", None),
    ("system-graph", "70-system-graph", None),
    ("system-runs", "71-system-runs", None),
]


def card_box(im: Image.Image, margin: int = 90) -> "tuple[int, int, int, int]":
    """The light card in the middle of a sign-in page, with a margin for the number badges."""
    px = im.convert("L").load()
    w, h = im.size

    def light(x: int, y: int) -> bool:
        return px[x, y] >= 242

    rows = [y for y in range(0, h, 4) if sum(light(x, y) for x in range(w // 3, 2 * w // 3, 8)) > (w // 3) // 8 * 0.6]
    cols = [x for x in range(0, w, 4) if sum(light(x, y) for y in range(h // 3, 2 * h // 3, 8)) > (h // 3) // 8 * 0.4]
    top, bottom = min(rows), max(rows)
    left, right = min(cols), max(cols)
    return max(0, left - margin), max(0, top - margin), min(w, right + margin), min(h, bottom + margin)


def build(raw: Path, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    for name, src, crop in IMAGES:
        im = Image.open(raw / f"{src}.png").convert("RGB")
        if crop == "card":
            im = im.crop(card_box(im))
        elif crop:
            x0, y0, x1, y1 = crop
            im = im.crop((x0, y0, min(x1, im.width), min(y1, im.height)))
        show = min(SHOW_MAX, im.width // 2)
        if im.width > MAX_WIDTH:
            im = im.resize((MAX_WIDTH, round(im.height * MAX_WIDTH / im.width)), Image.LANCZOS)
        dest = out / f"{name}.webp"
        im.save(dest, "WEBP", quality=88, method=6)
        print(f"{name:24s} {im.width:5d}x{im.height:<5d} {dest.stat().st_size // 1024:4d} KB  show {show}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--raw", type=Path, required=True, help="folder of the raw PNG captures")
    ap.add_argument("--out", type=Path, default=Path(__file__).resolve().parents[2] / "docs/user_guide/images")
    a = ap.parse_args()
    build(a.raw, a.out)


if __name__ == "__main__":
    main()
