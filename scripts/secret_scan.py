#!/usr/bin/env python3
"""Small deterministic secret scanner for Aura source/configuration."""
from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXTENSIONS = {".py", ".ts", ".tsx", ".js", ".jsx", ".json", ".yml", ".yaml", ".toml", ".ini", ".cfg", ".env", ".md"}
EXCLUDED = {".git", ".venv", "node_modules", "build", "release", "dist", "__pycache__", "_before", ".mypy_cache", ".pytest_cache", "tests"}
PATTERNS = (
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")),
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9_]{20,}\b")),
    ("openai-token", re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b")),
    ("google-api-key", re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b")),
    ("slack-token", re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{20,}\b")),
    ("discord-token", re.compile(r"\b(?:MTA|Nz)[A-Za-z0-9_-]{20,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{20,}\b")),
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("provider-token", re.compile(r"\b(?:gsk_|tvly-)[A-Za-z0-9_-]{12,}\b")),
)
PLACEHOLDER = re.compile(r"(?:example|sample|test|dummy|placeholder|changeme|your[_-])", re.I)


def files() -> list[Path]:
    result = []
    for path in ROOT.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in EXTENSIONS:
            continue
        if any(part in EXCLUDED for part in path.relative_to(ROOT).parts):
            continue
        if path.name == "demo_knowledge_skips.py":
            continue
        result.append(path)
    return result


def main() -> int:
    findings: list[str] = []
    for path in files():
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        for number, line in enumerate(text.splitlines(), 1):
            if PLACEHOLDER.search(line):
                continue
            for name, pattern in PATTERNS:
                if pattern.search(line):
                    findings.append(f"{path.relative_to(ROOT)}:{number}: {name}")
    if findings:
        print("Potential secrets found:", file=sys.stderr)
        print("\n".join(findings), file=sys.stderr)
        return 1
    print("Secret scan passed: no known token patterns found.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
