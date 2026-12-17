"""Funções determinísticas de texto: e-mail corporativo, cargo e nível."""

import re
import unicodedata


def sem_acentos(texto: str) -> str:
    decomposto = unicodedata.normalize("NFKD", texto)
    return "".join(c for c in decomposto if not unicodedata.combining(c))


def normalizar(texto: str) -> str:
    return re.sub(r"\s+", " ", sem_acentos(texto).casefold()).strip()


def slug(texto: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", normalizar(texto)).strip("-")


def email_corporativo(nome: str) -> str:
    """Regra 3: primeiro nome + último sobrenome, minúsculas, sem acentos, @nimbus.dev."""
    partes = [re.sub(r"[^a-z]", "", p) for p in normalizar(nome).split(" ")]
    partes = [p for p in partes if p]
    if len(partes) < 2:
        raise ValueError("é preciso o nome e ao menos um sobrenome")
    return f"{partes[0]}.{partes[-1]}@nimbus.dev"


def variantes_cargo(texto: str) -> set[str]:
    """Slug do cargo e a variante no masculino (engenheira -> engenheiro)."""
    base = slug(texto)
    palavras = base.split("-")
    masculino = [p[:-1] + "o" if p.endswith("a") and len(p) > 3 and p not in ("analista",) else p for p in palavras]
    return {base, "-".join(masculino)}


_NIVEIS = {
    "junior": "junior", "jr": "junior",
    "pleno": "pleno", "plena": "pleno", "pl": "pleno",
    "senior": "senior", "sr": "senior",
}


def normalizar_nivel(texto: str) -> str:
    chave = slug(texto).replace("-", "")
    return _NIVEIS.get(chave, chave)
