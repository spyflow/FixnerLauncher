"""Utilidades de contexto SSL con respaldo a certifi (p. ej. Python de python.org en macOS)."""

from __future__ import annotations

import ssl


def create_ssl_context() -> ssl.SSLContext:
    """Devuelve un SSLContext con certificados CA validos."""
    context = ssl.create_default_context()
    if context.cert_store_stats().get("x509_ca", 0) == 0:
        try:
            import certifi
        except ImportError:
            return context
        context.load_verify_locations(cafile=certifi.where())
    return context
