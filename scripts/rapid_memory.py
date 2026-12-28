"""Measure what the RapidOCR engine costs in memory, and what dropping it gives back (Windows).

    uv run python scripts/rapid_memory.py [--pages 1] [--cycles 5]

Each cycle loads the engine, reads synthetic pages, then drops it. Several cycles show whether
reloading it in a long-running program leaks.
"""

from __future__ import annotations

import argparse
import ctypes
import time
from ctypes import wintypes

from PIL import Image, ImageDraw, ImageFont

from informant.sources import scan_ocr


class Counters(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [
        (name, ctypes.c_size_t)
        for name in ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                     "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
                     "PagefileUsage", "PeakPagefileUsage", "PrivateUsage")]


def memory(label: str) -> None:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    query = kernel32.K32GetProcessMemoryInfo
    query.argtypes = [wintypes.HANDLE, ctypes.POINTER(Counters), wintypes.DWORD]
    c = Counters(cb=ctypes.sizeof(Counters))
    if not query(kernel32.GetCurrentProcess(), ctypes.byref(c), c.cb):
        raise ctypes.WinError(ctypes.get_last_error())
    mb = 1024 * 1024
    print(f"{label:<34} resident {c.WorkingSetSize / mb:6.0f} MB   private {c.PrivateUsage / mb:6.0f} MB"
          f"   peak resident {c.PeakWorkingSetSize / mb:6.0f} MB", flush=True)


def page(number: int) -> Image.Image:
    """An A4 page of accounts-like rows. Later pages are a little shorter, as real scans vary."""
    width = scan_ocr.RAPID_WIDTH
    img = Image.new("L", (width, round(width * 1.414) - 40 * (number % 5)), 255)
    draw = ImageDraw.Draw(img)
    font = ImageFont.load_default(size=30)
    for i, y in enumerate(range(100, img.height - 100, 52)):
        draw.text((110, y), f"Balance sheet item number {i + number}", fill=0, font=font)
        draw.text((1050, y), f"{1234567 + 991 * i:,}", fill=0, font=font)
        draw.text((1360, y), f"({7654321 - 887 * i:,})", fill=0, font=font)
    return img


def main() -> None:
    args = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    args.add_argument("--pages", type=int, default=1, help="pages read per cycle")
    args.add_argument("--cycles", type=int, default=5, help="load, read, drop: how many times")
    opts = args.parse_args()

    images = [page(n) for n in range(opts.pages)]
    import numpy  # noqa: F401  (libraries stay loaded after the engine goes: count them first)
    import onnxruntime  # noqa: F401
    import rapidocr  # noqa: F401

    memory("libraries imported, no engine")
    for cycle in range(1, opts.cycles + 1):
        start = time.perf_counter()
        words = scan_ocr.rapid_words(images[0])
        first = time.perf_counter() - start
        for img in images[1:]:
            scan_ocr.rapid_words(img)
        memory(f"cycle {cycle}: {opts.pages} page(s) read")
        scan_ocr.release_rapid()
        time.sleep(1)
        memory(f"cycle {cycle}: engine dropped")
        print(f"    load + first page {first:.1f} s, {len(words)} words")


if __name__ == "__main__":
    main()
