"""TheInformant: company research into structured JSON."""

import os

# One OpenBLAS thread. numpy's copy of OpenBLAS reserves about 32 MB of private memory per thread
# as it loads: about 600 MB on a 20-thread machine, held for the life of a long-running program.
# The OCR does no matrix maths, and its output and speed were unchanged (scripts/blas_memory.py).
# OpenBLAS reads this once, so it is set here: pytesseract and RapidOCR both import numpy.
# setdefault: a value you have set yourself wins.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
