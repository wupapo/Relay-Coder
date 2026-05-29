"""
Structured logging with API key masking.

All log output automatically redacts API keys and sensitive data.
"""

from __future__ import annotations

import logging
import re
import sys
from pathlib import Path
from typing import Optional

import structlog


# Patterns to match API keys from all providers
_API_KEY_PATTERN = re.compile(r"(sk-or-v1-[a-zA-Z0-9]{10,})")       # OpenRouter
_ANTHROPIC_KEY_PATTERN = re.compile(r"(sk-ant-[a-zA-Z0-9-]{10,})")  # Anthropic
_OPENAI_KEY_PATTERN = re.compile(r"(sk-proj-[a-zA-Z0-9]{10,})")     # OpenAI project keys
_GENERIC_KEY_PATTERN = re.compile(r"(sk-[a-zA-Z0-9]{20,})")         # Any sk- key
_GROQ_KEY_PATTERN = re.compile(r"(gsk_[a-zA-Z0-9]{40,})")           # Groq
_GEMINI_KEY_PATTERN = re.compile(r"(AIzaSy[a-zA-Z0-9_-]{35})")      # Gemini / Google AI


def _mask_sensitive(value: str) -> str:
    """Mask API keys and sensitive values in strings."""
    result = _API_KEY_PATTERN.sub(lambda m: m.group()[:12] + "****", value)
    result = _ANTHROPIC_KEY_PATTERN.sub(lambda m: m.group()[:10] + "****", result)
    result = _OPENAI_KEY_PATTERN.sub(lambda m: m.group()[:10] + "****", result)
    result = _GROQ_KEY_PATTERN.sub(lambda m: m.group()[:8] + "****", result)
    result = _GEMINI_KEY_PATTERN.sub(lambda m: m.group()[:10] + "****", result)
    result = _GENERIC_KEY_PATTERN.sub(lambda m: m.group()[:8] + "****", result)
    return result


def _mask_event_dict(logger, method_name, event_dict):
    """Structlog processor that masks sensitive data in all log fields."""
    for key, value in event_dict.items():
        if isinstance(value, str):
            event_dict[key] = _mask_sensitive(value)
        elif isinstance(value, dict):
            event_dict[key] = {
                k: _mask_sensitive(str(v)) if isinstance(v, str) else v
                for k, v in value.items()
            }
    return event_dict


def setup_logging(
    level: str = "INFO",
    log_dir: Optional[Path] = None,
    session_id: Optional[str] = None,
) -> structlog.stdlib.BoundLogger:
    """
    Configure structured logging with console and optional file output.

    Args:
        level: Log level (DEBUG, INFO, WARNING, ERROR)
        log_dir: Directory for log files (optional)
        session_id: Session ID for log file naming

    Returns:
        Configured logger instance
    """
    log_level = getattr(logging, level.upper(), logging.INFO)

    # Shared processors
    shared_processors = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
        _mask_event_dict,
    ]

    # Configure structlog
    structlog.configure(
        processors=[
            *shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        context_class=dict,
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    # Console handler with colored output
    console_handler = logging.StreamHandler(sys.stderr)
    console_handler.setLevel(log_level)
    console_formatter = structlog.stdlib.ProcessorFormatter(
        processor=structlog.dev.ConsoleRenderer(colors=True),
        foreign_pre_chain=shared_processors,
    )
    console_handler.setFormatter(console_formatter)

    # Root logger setup
    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(console_handler)
    root_logger.setLevel(log_level)

    # File handler (if log_dir provided)
    if log_dir:
        log_dir.mkdir(parents=True, exist_ok=True)
        filename = f"relaycoder_{session_id}.log" if session_id else "relaycoder.log"
        file_handler = logging.FileHandler(log_dir / filename)
        file_handler.setLevel(logging.DEBUG)  # Always capture debug to file
        file_formatter = structlog.stdlib.ProcessorFormatter(
            processor=structlog.processors.JSONRenderer(),
            foreign_pre_chain=shared_processors,
        )
        file_handler.setFormatter(file_formatter)
        root_logger.addHandler(file_handler)

    # Suppress noisy third-party loggers
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)

    return structlog.get_logger("relaycoder")


def get_logger(name: str = "relaycoder") -> structlog.stdlib.BoundLogger:
    """Get a named logger instance."""
    return structlog.get_logger(name)
