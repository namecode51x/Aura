"""Prueba REAL de las skills nuevas con el cerebro ya configurado.

- Usa el MISMO camino que la app: ``aura.llm.LLMClient`` + Credential Manager.
- No imprime ni registra la clave.
- Mide tiempo y RSS del proceso antes/después.
- Si no hay clave, lo dice y termina sin inventar resultados.

Uso: .venv/Scripts/python.exe scripts/real_skills_smoke.py
"""

from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aura import config, llm, secrets  # noqa: E402
from aura.skill_registry import SkillContext  # noqa: E402
from aura.skills import daily_digest, email_draft  # noqa: E402


def rss_mb() -> float:
    try:
        import psutil

        return psutil.Process().memory_info().rss / 1048576.0
    except Exception:
        return -1.0


def main() -> int:
    store = secrets.SecretStore()
    client = llm.LLMClient(store, config.Settings())
    providers = client.configured_providers()
    print("proveedores listos:", providers)
    if not providers:
        print("SIN CEREBRO: no hay clave guardada; no se prueba la red.")
        return 1

    before = rss_mb()
    context = SkillContext(data={"llm_client": client})

    start = time.monotonic()
    digest = daily_digest.execute({}, context)
    digest_seconds = time.monotonic() - start
    print(f"\n[daily_digest] {digest_seconds:.2f}s success={digest.success} "
          f"verified={digest.verified}")
    print("  resumen:", digest.summary[:400])

    start = time.monotonic()
    draft = email_draft.execute(
        {"recipient": "cliente@example.com", "subject": "Seguimiento",
         "body_prompt": "Confirma que el informe queda para el viernes",
         "target_language": "es"}, context)
    draft_seconds = time.monotonic() - start
    print(f"\n[email_draft] {draft_seconds:.2f}s success={draft.success} "
          f"verified={draft.verified} approval={draft.requires_approval}")
    print("  resumen:", draft.summary[:400])

    after = rss_mb()
    print(f"\nRSS antes: {before:.1f} MB · después: {after:.1f} MB "
          f"(delta {after - before:+.1f} MB)")
    meta = getattr(client, "last_usage", None)
    if meta:
        print("último uso reportado por el proveedor:", meta)
    return 0 if (digest.success and draft.success) else 2


if __name__ == "__main__":
    raise SystemExit(main())
