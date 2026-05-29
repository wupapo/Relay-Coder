"""
Input sanitization and safe file handling.

Prevents path traversal, destructive commands, and unsafe inputs.
"""

from __future__ import annotations

import re
from pathlib import Path


# Allowed file extensions for code files
ALLOWED_EXTENSIONS: set[str] = {
    ".py", ".js", ".ts", ".jsx", ".tsx", ".html", ".css",
    ".json", ".yaml", ".yml", ".toml", ".cfg", ".ini",
    ".md", ".txt", ".rst", ".csv",
    ".sh", ".bash",
    ".sql", ".graphql",
    ".go", ".rs", ".java", ".c", ".cpp", ".h", ".hpp",
    ".rb", ".php", ".swift", ".kt",
    ".dockerfile", ".env", ".gitignore",
    ".xml", ".svg",
}

# Dangerous shell patterns that should never be executed
DANGEROUS_PATTERNS: list[re.Pattern] = [
    re.compile(r"\brm\s+-rf\s+/", re.IGNORECASE),         # rm -rf /
    re.compile(r"\brm\s+-rf\s+~", re.IGNORECASE),         # rm -rf ~
    re.compile(r":\(\)\s*\{\s*:\|\:\s*&\s*\}\s*;", re.IGNORECASE),  # fork bomb
    re.compile(r"\bmkfs\b", re.IGNORECASE),                 # format disk
    re.compile(r"\bdd\s+if=.*of=/dev/", re.IGNORECASE),    # dd to device
    re.compile(r">\s*/dev/sd[a-z]", re.IGNORECASE),        # write to disk device
    re.compile(r"\bcurl\b.*\|\s*\bbash\b", re.IGNORECASE), # curl | bash
    re.compile(r"\bwget\b.*\|\s*\bsh\b", re.IGNORECASE),   # wget | sh
    re.compile(r"\bchmod\s+777\s+/", re.IGNORECASE),       # chmod 777 /
    re.compile(r"\bshutdown\b", re.IGNORECASE),             # shutdown
    re.compile(r"\breboot\b", re.IGNORECASE),               # reboot
    # Python-specific dangerous patterns
    re.compile(r"\bshutil\.rmtree\b"),                       # recursive delete via Python
    re.compile(r"\bos\.remove\b"),                           # file delete via os
    re.compile(r"\bos\.unlink\b"),                           # file unlink via os
    re.compile(r"\bos\.rmdir\b"),                            # dir delete via os
    re.compile(r"\bos\.system\b"),                           # shell exec via os.system
    re.compile(r"\bsubprocess\.(call|run|Popen)\b"),         # subprocess execution
    re.compile(r"\b__import__\s*\("),                        # dynamic import for evasion
    re.compile(r"\bexec\s*\("),                              # exec() call
    re.compile(r"\beval\s*\("),                              # eval() call
    re.compile(r"\bsocket\.\w+"),                            # socket-level network access
    re.compile(r"\bctypes\b"),                               # ctypes FFI access
]

# Maximum input lengths
MAX_TASK_LENGTH = 50_000  # 50k characters
MAX_FILE_CONTENT_LENGTH = 1_000_000  # 1MB text
MAX_FILENAME_LENGTH = 255


def sanitize_path(path: str | Path, base_dir: Path) -> Path:
    """
    Sanitize a file path to prevent directory traversal.

    Args:
        path: The path to sanitize
        base_dir: The base directory paths must stay within

    Returns:
        Resolved safe path

    Raises:
        ValueError: If path attempts directory traversal
    """
    base_dir = base_dir.resolve()
    target = (base_dir / path).resolve()

    if not str(target).startswith(str(base_dir)):
        raise ValueError(
            f"Path traversal detected: '{path}' escapes base directory"
        )

    return target


def validate_filename(filename: str) -> str:
    """
    Validate and sanitize a filename.

    Args:
        filename: The filename to validate

    Returns:
        Sanitized filename

    Raises:
        ValueError: If filename is invalid
    """
    if not filename or len(filename) > MAX_FILENAME_LENGTH:
        raise ValueError(f"Invalid filename length: {len(filename) if filename else 0}")

    # Remove null bytes and control characters
    cleaned = re.sub(r"[\x00-\x1f\x7f]", "", filename)

    # Block absolute paths
    if cleaned.startswith("/") or cleaned.startswith("\\"):
        raise ValueError("Absolute paths not allowed in filenames")

    # Block path traversal
    if ".." in cleaned:
        raise ValueError("Path traversal (..) not allowed in filenames")

    return cleaned


def check_file_extension(filename: str) -> bool:
    """Check if a file extension is in the allowlist."""
    path = Path(filename)
    # Allow files without extensions (Makefile, Dockerfile, etc.)
    if not path.suffix:
        return True
    return path.suffix.lower() in ALLOWED_EXTENSIONS


def sanitize_task_input(text: str) -> str:
    """
    Sanitize user task input.

    Args:
        text: Raw user input

    Returns:
        Sanitized text

    Raises:
        ValueError: If input is too long or empty
    """
    if not text or not text.strip():
        raise ValueError("Task input cannot be empty")

    text = text.strip()

    if len(text) > MAX_TASK_LENGTH:
        raise ValueError(
            f"Task input too long: {len(text)} chars (max {MAX_TASK_LENGTH})"
        )

    return text


def check_dangerous_command(command: str) -> list[str]:
    """
    Check a command string for dangerous patterns.

    Args:
        command: Shell command to check

    Returns:
        List of matched dangerous patterns (empty if safe)
    """
    matches = []
    for pattern in DANGEROUS_PATTERNS:
        if pattern.search(command):
            matches.append(pattern.pattern)
    return matches


def sanitize_llm_output(text: str) -> str:
    """
    Clean LLM output for safe processing.

    Removes common artifacts while preserving code content.
    """
    if not text:
        return ""

    # Remove null bytes
    text = text.replace("\x00", "")

    # Normalize line endings
    text = text.replace("\r\n", "\n").replace("\r", "\n")

    return text
