"""Conferência do pedido extraído pelo agente contra o diretório (via MCP).

O agente propõe; este código confere. Time, cargo e nível só seguem adiante
se existirem no diretório; a pessoa do desligamento precisa estar ativa nele.
Quando algo falta ou não existe, devolve a pergunta a fazer ao RH.
"""

from dataclasses import dataclass, field
from typing import Any

from esteira import diretorio
from esteira.normalizacao import email_corporativo, normalizar_nivel, slug, variantes_cargo

CAMPOS = ("tipo", "pessoa", "time", "cargo", "nivel")


@dataclass
class Resultado:
    ok: bool
    pedido: dict[str, Any]  # o que já foi conferido
    perguntas: list[str] = field(default_factory=list)
    gestor: dict[str, Any] | None = None

    @property
    def mensagem(self) -> str:
        return " ".join(self.perguntas)


def _tipo(valor: Any) -> str | None:
    if not valor:
        return None
    texto = slug(str(valor))
    if texto.startswith("admiss") or texto in ("contratacao", "entrada"):
        return "admissao"
    if texto.startswith("deslig") or texto in ("demissao", "saida"):
        return "desligamento"
    return None


async def validar(extraido: dict[str, Any], pedido_id: str) -> Resultado:
    tipo = _tipo(extraido.get("tipo"))
    pessoa = (extraido.get("pessoa") or "").strip() or None
    conferido: dict[str, Any] = {"tipo": tipo, "pessoa": pessoa}
    perguntas: list[str] = []
    quem = pessoa or "a pessoa"

    if tipo is None:
        perguntas.append(f"O pedido de {quem} é de admissão ou de desligamento?")
    if pessoa is None:
        perguntas.append("Qual é o nome completo da pessoa?")
    elif tipo == "admissao":
        try:
            conferido["email"] = email_corporativo(pessoa)
        except ValueError:
            conferido["pessoa"] = None
            perguntas.append(f"Qual é o nome completo (nome e sobrenome) de {pessoa}?")

    if tipo == "desligamento" and pessoa:
        achado = await diretorio.consultar("consultar_colaborador", {"nome_ou_email": pessoa}, pedido_id)
        if not achado.get("encontrado") or achado.get("situacao") != "ativo":
            conferido["pessoa"] = None
            perguntas.append(
                f"Não encontrei {pessoa} entre os colaboradores ativos do diretório. "
                "Qual é o nome completo ou o e-mail de quem será desligado?"
            )
        else:
            conferido.update(
                pessoa=achado["nome"], email=achado["email"], time=achado.get("time"),
                cargo=achado.get("cargo"), nivel=achado.get("nivel"),
            )
        return Resultado(ok=not perguntas, pedido=conferido, perguntas=perguntas)

    if tipo != "admissao":
        return Resultado(ok=False, pedido=conferido, perguntas=perguntas)

    gestor = None
    # Time
    time_txt = extraido.get("time")
    conferido["time"] = None
    if not time_txt:
        perguntas.append(f"Qual é o time de {quem}?")
    else:
        achado = await diretorio.consultar("consultar_time", {"nome_ou_id": str(time_txt)}, pedido_id)
        if achado.get("encontrado"):
            conferido["time"] = achado["id"]
            gestor = achado.get("gestor")
        else:
            times = await diretorio.consultar("listar_times", {}, pedido_id)
            nomes = ", ".join(t["nome"] for t in times.get("times", []))
            perguntas.append(f"O time \"{time_txt}\" não existe no diretório. Qual é o time de {quem}? Times: {nomes}.")

    # Cargo e nível
    cargo_txt, nivel_txt = extraido.get("cargo"), extraido.get("nivel")
    conferido["cargo"], conferido["nivel"] = None, None
    catalogo = await diretorio.consultar("listar_cargos", {}, pedido_id)
    if not cargo_txt:
        perguntas.append(f"Qual é o cargo de {quem}?")
    else:
        procurados = variantes_cargo(str(cargo_txt))
        for cargo in catalogo.get("cargos", []):
            if procurados & (variantes_cargo(cargo["id"]) | variantes_cargo(cargo["nome"])):
                conferido["cargo"] = cargo["id"]
                break
        else:
            nomes = ", ".join(c["nome"] for c in catalogo.get("cargos", []))
            perguntas.append(f"O cargo \"{cargo_txt}\" não existe no diretório. Qual é o cargo de {quem}? Cargos: {nomes}.")
    if not nivel_txt:
        perguntas.append(f"Qual é o nível de {quem} (júnior, pleno ou sênior)?")
    else:
        nivel = normalizar_nivel(str(nivel_txt))
        if nivel in catalogo.get("niveis", []):
            conferido["nivel"] = nivel
        else:
            perguntas.append(f"O nível \"{nivel_txt}\" não existe no diretório. Qual é o nível de {quem}?")

    return Resultado(ok=not perguntas, pedido=conferido, perguntas=perguntas, gestor=gestor)
