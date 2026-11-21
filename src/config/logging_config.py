import json
import logging
import os
import sys


class JsonFormatter(logging.Formatter):
    """Simple JSON formatter for Cloud Logging."""

    def format(self, record):
        log_record = {
            "severity": record.levelname,
            "message": record.getMessage(),
            "logger": record.name,
            "timestamp": self.formatTime(record, self.datefmt),
        }
        if record.exc_info:
            log_record["exception"] = self.formatException(record.exc_info)

        # Add extra fields if present
        if hasattr(record, "gcs_uri"):
            log_record["gcs_uri"] = record.gcs_uri

        return json.dumps(log_record)

def setup_logging(level=logging.INFO):
    """Configure logging for the app."""
    # Cloud Run (standard) or Local
    is_cloud = os.environ.get("K_SERVICE") is not None

    handler = logging.StreamHandler(sys.stdout)
    if is_cloud:
        handler.setFormatter(JsonFormatter())
    else:
        # Standard readable format for local
        formatter = logging.Formatter(
            "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S"
        )
        handler.setFormatter(formatter)

    root = logging.getLogger()
    root.setLevel(level)
    # Remove existing handlers to avoid duplicates
    for h in root.handlers[:]:
        root.removeHandler(h)
    root.addHandler(handler)

    # Silence noisy loggers
    logging.getLogger("google").setLevel(logging.WARNING)
    logging.getLogger("urllib3").setLevel(logging.WARNING)
