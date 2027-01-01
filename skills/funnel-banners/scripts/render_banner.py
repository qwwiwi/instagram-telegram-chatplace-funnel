#!/usr/bin/env python3
"""Render a funnel banner from an HTML template to HTML and, optionally, PNG.

Two formats: the delivery banner 1280x720 (default) and, with ``--square``, the Instagram DM picture
1080x1080 (Instagram crops a 16:9 picture in the DM to a square).

Usage:
    python3 render_banner.py out_dir --brand "Your Brand" --pill "ТВОЙ ПОДАРОК" \
        --title1 "Доступ" --title2 "открыт" --sub "Гайд «Первый AI-агент»" \
        --hint "забирай по кнопке ниже" [--cover cover.jpg] [--png]
    python3 render_banner.py out_dir --square [--pill "БЕСПЛАТНЫЙ ГАЙД"] \\
        [--hint "жми «Хочу гайд» ↓"] [--cover cover.jpg] [--png]

``--png`` needs a Chromium/Chrome binary: it is searched in the usual places; if it is elsewhere, pass it
in the ``CHROME_BIN`` environment variable (for example the path printed by ``which chromium``). Without ``--png`` only ``banner.html`` is written,
and you can open it in a browser and take a screenshot of that size yourself.

The output files carry no secrets and no upload happens here: ChatPlace takes media from a PUBLIC url,
so host the finished jpg yourself (see SKILL.md).
"""
from __future__ import annotations

import argparse
import html
import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

LOG = logging.getLogger("render_banner")

ASSETS = Path(__file__).resolve().parent.parent / "assets"
TEMPLATE = ASSETS / "delivery-template.html"
SQUARE_TEMPLATE = ASSETS / "ig-square-template.html"
SIZE = (1280, 720)
SQUARE_SIZE = (1080, 1080)
PLACEHOLDERS = ("BRAND", "PILL", "TITLE_1", "TITLE_2", "SUB", "HINT")
SQUARE_PLACEHOLDERS = ("PILL", "COVER_NOTE", "HINT")


CHROME_NAMES = ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "chrome")
CHROME_APPS = (Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
               Path("/Applications/Chromium.app/Contents/MacOS/Chromium"))


def find_chrome() -> str:
    """Return the browser to render with, or an empty string.

    ``CHROME_BIN`` wins and is never silently replaced; without it the usual install places are searched.
    """
    configured = os.environ.get("CHROME_BIN", "")
    if configured:
        return configured if shutil.which(configured) else ""
    for name in CHROME_NAMES:
        found = shutil.which(name)
        if found:
            return found
    return next((str(app) for app in CHROME_APPS if app.is_file()), "")


def fill_template(template: str, values: dict[str, str], names: tuple[str, ...] = PLACEHOLDERS) -> str:
    """Fill ``{{NAME}}`` placeholders with HTML-escaped values.

    Args:
        template: HTML with placeholders.
        values: Mapping placeholder name -> text.
        names: Placeholders the template must get.

    Returns:
        Filled HTML.

    Raises:
        ValueError: If a placeholder has no value or one remains unfilled.
    """
    out = template
    for name in names:
        if name not in values:
            raise ValueError(f"нет значения для {{{{{name}}}}}")
        out = out.replace("{{" + name + "}}", html.escape(values[name]))
    if "{{" in out:
        raise ValueError("в шаблоне остались незаполненные поля")
    return out


def screenshot(chrome: str, html_path: Path, png_path: Path, size: tuple[int, int] = SIZE) -> None:
    """Take a screenshot of the given size with headless Chrome/Chromium."""
    cmd = [chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars",
           f"--window-size={size[0]},{size[1]}", "--virtual-time-budget=4000",
           f"--screenshot={png_path}", html_path.resolve().as_uri()]
    proc = subprocess.run(cmd, capture_output=True, timeout=120, check=False)
    if proc.returncode != 0 or not png_path.is_file():
        raise RuntimeError(f"браузер не сделал скриншот (код {proc.returncode})")


def main(argv: list[str] | None = None) -> int:
    """CLI entry point; returns the exit code."""
    logging.basicConfig(level=logging.INFO, format="[render_banner] %(message)s")
    ap = argparse.ArgumentParser(description="Render a funnel banner")
    ap.add_argument("out_dir", type=Path)
    ap.add_argument("--square", action="store_true", help="Instagram DM picture 1080x1080")
    ap.add_argument("--brand", default="", help="delivery banner: required")
    ap.add_argument("--pill", default="")
    ap.add_argument("--title1", default="Доступ")
    ap.add_argument("--title2", default="открыт")
    ap.add_argument("--sub", default="", help="delivery banner: material name, for example Гайд «Первый AI-агент»")
    ap.add_argument("--hint", default="")
    ap.add_argument("--cover", type=Path, default=None, help="cover image (jpg/png), for --square a 16:9 one")
    ap.add_argument("--png", action="store_true", help="also render banner.png (needs CHROME_BIN)")
    args = ap.parse_args(argv)

    if not args.square and not (args.brand and args.sub):
        print("Ошибка: для баннера выдачи нужны --brand и --sub", file=sys.stderr)
        return 1
    size = SQUARE_SIZE if args.square else SIZE
    try:
        if args.square:
            page = fill_template(SQUARE_TEMPLATE.read_text(encoding="utf-8"), {
                "PILL": args.pill or "БЕСПЛАТНЫЙ ГАЙД",
                "COVER_NOTE": "" if args.cover else "здесь ваша обложка 16:9",
                "HINT": args.hint or "жми «Хочу гайд» ↓"}, SQUARE_PLACEHOLDERS)
        else:
            page = fill_template(TEMPLATE.read_text(encoding="utf-8"), {
                "BRAND": args.brand, "PILL": args.pill or "ТВОЙ ПОДАРОК", "TITLE_1": args.title1,
                "TITLE_2": args.title2, "SUB": args.sub, "HINT": args.hint or "забирай по кнопке ниже"})
    except ValueError as exc:
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    args.out_dir.mkdir(parents=True, exist_ok=True)
    if args.cover is None:
        page = page.replace('url("cover.jpg")', "none")  # a cover left by an earlier render must not show up
    else:
        if not args.cover.is_file():
            print(f"Ошибка: обложка не найдена: {args.cover}", file=sys.stderr)
            return 1
        target = args.out_dir / "cover.jpg"
        if args.cover.resolve() != target.resolve():
            shutil.copyfile(args.cover, target)
    html_path = args.out_dir / "banner.html"
    html_path.write_text(page, encoding="utf-8")
    LOG.info("written %s", html_path)
    if args.png:
        chrome = find_chrome()
        if not chrome:
            print("Ошибка: не нашёл Chrome или Chromium. Установите или задайте CHROME_BIN – путь к нему",
                  file=sys.stderr)
            return 1
        try:
            screenshot(chrome, html_path, args.out_dir / "banner.png", size)
        except (RuntimeError, subprocess.TimeoutExpired) as exc:
            print(f"Ошибка: {exc}", file=sys.stderr)
            return 1
        LOG.info("written %s", args.out_dir / "banner.png")
    return 0


if __name__ == "__main__":
    sys.exit(main())
