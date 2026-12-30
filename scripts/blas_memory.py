"""What OpenBLAS's thread count costs in private memory, and whether it changes OCR (Windows).

    uv run --extra scan python scripts/blas_memory.py [--threads default,1,2,4] [--rounds 1] [PDF ...]

Each setting runs in a fresh process, because OpenBLAS reads its variables once, when it is loaded.
"default" leaves them unset (the informant library's own choice then applies). With PDFs (scanned
accounts), their pages are read; without, synthetic ones. Every word, box and score is compared
with the first run's. Settings alternate between rounds so a busy moment doesn't favour one.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
import time

VARIABLES = ("OPENBLAS_NUM_THREADS", "OPENBLAS_DEFAULT_NUM_THREADS", "GOTO_NUM_THREADS", "OMP_NUM_THREADS")


def images(pdfs: list[str], pages: int):
    from rapid_memory import page

    from informant.sources import scan_ocr

    if not pdfs:
        yield from (page(n) for n in range(pages))
        return
    for path in pdfs:
        with open(path, "rb") as f:
            pdf = scan_ocr.ScanPdf(f.read())
        for n in range(min(pages, len(pdf))):
            img = pdf.image(n)
            if img is not None:
                yield scan_ocr.resize_width(img, scan_ocr.RAPID_WIDTH)


def child(pdfs: list[str], pages: int) -> None:
    from rapid_memory import memory

    from informant.sources import scan_ocr

    memory("scan_ocr imported")
    scan_ocr.rapid_available()
    memory("numpy, onnxruntime, rapidocr")
    digest, words, count, seconds = hashlib.sha256(), 0, 0, 0.0
    for img in images(pdfs, pages):
        start = time.perf_counter()
        found = scan_ocr.rapid_words(img)
        seconds += time.perf_counter() - start
        digest.update(repr(found).encode())
        words, count = words + len(found), count + 1
    memory("pages read")
    print(f"RESULT {count} pages, {words} words, OCR {seconds:.1f} s, digest {digest.hexdigest()[:16]}")


def main() -> None:
    args = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    args.add_argument("pdfs", nargs="*", help="scanned accounts to read")
    args.add_argument("--threads", default="default,1,2,4", help="comma-separated settings to compare")
    args.add_argument("--pages", type=int, default=3, help="synthetic pages, or pages from each PDF")
    args.add_argument("--rounds", type=int, default=1, help="times to run every setting")
    args.add_argument("--child", action="store_true", help=argparse.SUPPRESS)
    opts = args.parse_args()
    if opts.child:
        child(opts.pdfs, opts.pages)
        return
    print(f"logical processors: {os.cpu_count()}")
    settings, digests = opts.threads.split(","), set()
    for round_number in range(opts.rounds):
        for setting in settings if round_number % 2 == 0 else settings[::-1]:
            env = {k: v for k, v in os.environ.items() if k not in VARIABLES}
            if setting != "default":
                env["OPENBLAS_NUM_THREADS"] = setting
            print(f"\nOPENBLAS_NUM_THREADS: {setting} (round {round_number + 1})", flush=True)
            command = [sys.executable, __file__, "--child", "--pages", str(opts.pages), *opts.pdfs]
            out = subprocess.run(command, env=env, check=True, capture_output=True, text=True).stdout
            print(out, end="", flush=True)
            digests.add(out.rsplit("digest ", 1)[1].strip())
    print("\nOCR output identical in every run" if len(digests) == 1 else "\nOCR OUTPUT DIFFERS")


if __name__ == "__main__":
    main()
