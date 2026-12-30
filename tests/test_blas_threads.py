"""The library limits OpenBLAS to one thread before anything can load numpy (about 600 MB of private
memory on a 20-thread machine). Each case needs a fresh process: OpenBLAS reads the variable once."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest


def run(code: str, threads: str | None = None) -> str:
    env = {k: v for k, v in os.environ.items() if k != "OPENBLAS_NUM_THREADS"}
    if threads is not None:
        env["OPENBLAS_NUM_THREADS"] = threads
    return subprocess.run([sys.executable, "-c", code], env=env, check=True, capture_output=True,
                          text=True).stdout.strip()


# The modules that import pytesseract (which imports numpy) or RapidOCR.
@pytest.mark.parametrize("module", ["scan_ocr", "accounts_pdf", "overseas_reasons"])
def test_one_blas_thread_before_numpy_can_load(module):
    code = (f"import os, sys; import informant.sources.{module}; "
            "print(os.environ.get('OPENBLAS_NUM_THREADS'), 'numpy' in sys.modules)")
    assert run(code) == "1 False"


def test_a_thread_count_already_set_is_kept():
    code = "import os, informant; print(os.environ['OPENBLAS_NUM_THREADS'])"
    assert run(code, threads="4") == "4"


def test_numpys_openblas_really_starts_one_thread():
    """Asks the DLL itself, so a numpy that stops reading the variable is noticed."""
    pytest.importorskip("numpy")
    code = """
import ctypes, pathlib
import informant, numpy
libs = pathlib.Path(numpy.__file__).parent.parent / "numpy.libs"
dll = next(libs.glob("libscipy_openblas64_*.dll"), None)
print(ctypes.CDLL(str(dll)).scipy_openblas_get_num_threads64_() if dll else "none")
"""
    threads = run(code)
    if threads == "none":
        pytest.skip("this numpy doesn't bundle OpenBLAS the way the Windows wheels do")
    assert threads == "1"
