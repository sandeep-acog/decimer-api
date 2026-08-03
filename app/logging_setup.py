"""Application logger.

Configured directly rather than through logging.basicConfig(): TensorFlow pulls in
absl.logging, which attaches a handler to the root logger, and basicConfig() is a
no-op once root has handlers.
"""
import logging
import sys

logger = logging.getLogger("decimer-api")

if not logger.handlers:
    logger.setLevel(logging.INFO)
    _handler = logging.StreamHandler(sys.stdout)
    _handler.setFormatter(
        logging.Formatter("%(asctime)s [%(name)s] %(message)s", datefmt="%H:%M:%S")
    )
    logger.addHandler(_handler)
    logger.propagate = False
