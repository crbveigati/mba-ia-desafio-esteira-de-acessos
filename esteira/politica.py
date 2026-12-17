"""Garantia 1: quem decide acesso é a política.

A lista de acessos é calculada aqui, em código, a partir de dados/politica.json,
somando os blocos todos + por_time[time] + por_nivel[nivel]. O modelo não
participa: ele só entrega time e nível, já conferidos no diretório.
"""

import json
from dataclasses import asdict, dataclass
from typing import Any

from esteira.config import CAMINHO_POLITICA

# Bloco da política -> sistema da Nimbus.
SISTEMA_DO_BLOCO = {"times_github": "github", "canais": "chat", "papeis_nuvem": "nuvem"}


@dataclass(frozen=True)
class Acesso:
    sistema: str  # email | github | chat | nuvem
    recurso: str  # endereço, time do GitHub, canal ou papel
    sensivel: bool

    @property
    def rotulo(self) -> str:
        return f"{self.sistema}:{self.recurso}"

    def como_dict(self) -> dict[str, Any]:
        return asdict(self)


def carregar_politica() -> dict[str, Any]:
    with CAMINHO_POLITICA.open(encoding="utf-8") as arquivo:
        return json.load(arquivo)


def _sensiveis(politica: dict[str, Any]) -> set[tuple[str, str]]:
    marcados = set()
    for bloco, recursos in politica.get("sensiveis", {}).items():
        sistema = SISTEMA_DO_BLOCO.get(bloco, bloco)
        if isinstance(recursos, list):
            marcados.update((sistema, r) for r in recursos)
        elif recursos is True:
            marcados.add((sistema, "*"))
    return marcados


def acessos_previstos(time: str, nivel: str, email: str) -> list[Acesso]:
    """Soma os três blocos da política e marca os sensíveis."""
    politica = carregar_politica()
    if time not in politica.get("por_time", {}):
        raise ValueError(f"time sem bloco na política: {time}")
    if nivel not in politica.get("por_nivel", {}):
        raise ValueError(f"nível sem bloco na política: {nivel}")
    camadas = (politica.get("todos", {}), politica["por_time"][time], politica["por_nivel"][nivel])
    sensiveis = _sensiveis(politica)

    acessos: list[Acesso] = []
    if any(camada.get("email", False) for camada in camadas):
        acessos.append(Acesso("email", email, ("email", "*") in sensiveis))
    for bloco, sistema in SISTEMA_DO_BLOCO.items():
        vistos: list[str] = []
        for camada in camadas:
            for recurso in camada.get(bloco, []):
                if recurso not in vistos:
                    vistos.append(recurso)
        for recurso in vistos:
            acessos.append(Acesso(sistema, recurso, (sistema, recurso) in sensiveis))
    return acessos


def recursos_da_politica() -> dict[str, list[str]]:
    """Todos os times do GitHub e canais citados em qualquer bloco (para o desligamento)."""
    politica = carregar_politica()
    blocos = [politica.get("todos", {})]
    blocos += list(politica.get("por_time", {}).values())
    blocos += list(politica.get("por_nivel", {}).values())
    saida: dict[str, list[str]] = {"times_github": [], "canais": []}
    for bloco in blocos:
        for chave in saida:
            for recurso in bloco.get(chave, []):
                if recurso not in saida[chave]:
                    saida[chave].append(recurso)
    for chave, recursos in politica.get("sensiveis", {}).items():
        if chave in saida and isinstance(recursos, list):
            for recurso in recursos:
                if recurso not in saida[chave]:
                    saida[chave].append(recurso)
    return saida
