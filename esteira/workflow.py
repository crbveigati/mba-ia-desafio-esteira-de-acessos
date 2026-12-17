"""O workflow (grafo do Google ADK 2) da esteira de acessos.

START -> receber -> interpretador_de_pedidos (LlmAgent) -> validar
validar --faltante-->     perguntar_rh (RequestInput) -> incorporar_resposta -> interpretador_de_pedidos
validar --admissao-->     calcular_acessos -+-> provisionar_email  --------------------+
                                            +-> provisionar_github --------------------+
                                            +-> provisionar_chat   --------------------+-> juncao_admissao -> concluir_admissao
                                            +-> provisionar_nuvem  --------------------+
                                            +-> aprovacao_gestor (RequestInput) -> provisionar_sensiveis -+
validar --desligamento--> iniciar_desligamento -+-> revogar_email / revogar_github / revogar_chat / revogar_nuvem
                                                +-> juncao_desligamento -> concluir_desligamento
"""

import asyncio
import uuid
from typing import Any

from google.adk import Event, Workflow
from google.adk.agents.context import Context
from google.adk.events import RequestInput
from google.adk.workflow import FunctionNode, JoinNode, RetryConfig

from esteira import repositorio, validacao
from esteira.agente import criar_agente
from esteira.politica import Acesso, acessos_previstos, recursos_da_politica
from esteira.sistemas import ClienteSistemas, FalhaTransitoria

# Segunda camada de repetição: se um ramo esgotar as tentativas por operação,
# o ADK reexecuta o nó inteiro. Como toda operação é idempotente, reexecutar é seguro.
REPETICAO_NO = RetryConfig(max_attempts=3, initial_delay=2.0, max_delay=10.0, jitter=0.0,
                           exceptions=[FalhaTransitoria])


def _pid(ctx: Context) -> str:
    return ctx.session.id


def _texto(node_input: Any) -> str:
    if isinstance(node_input, str):
        return node_input
    partes = getattr(node_input, "parts", None) or []
    return "\n".join(p.text for p in partes if getattr(p, "text", None)).strip()


def _entrada_agente(texto: str, conversa: list[dict[str, str]]) -> str:
    linhas = [f"Pedido do RH:\n{texto}"]
    if conversa:
        linhas.append("\nPerguntas feitas ao RH e respostas recebidas (complementam o pedido):")
        for troca in conversa:
            linhas.append(f"- Pergunta: {troca['pergunta']}\n  Resposta do RH: {troca['resposta']}")
    return "\n".join(linhas)


# ---------------------------------------------------------------------------
# Leitura do pedido
# ---------------------------------------------------------------------------

def receber(ctx: Context, node_input: Any) -> str:
    texto = _texto(node_input)
    ctx.state["texto_original"] = texto
    ctx.state["conversa"] = []
    ctx.state["pedido_parcial"] = {}
    repositorio.registrar(_pid(ctx), "pedido_recebido", {"texto": texto})
    return _entrada_agente(texto, [])


async def validar(ctx: Context, node_input: Any) -> Event:
    """Confere em código, pelo MCP, o que o agente extraiu, e decide a rota."""
    pid = _pid(ctx)
    extraido = node_input.model_dump() if hasattr(node_input, "model_dump") else dict(node_input or {})
    repositorio.registrar(pid, "pedido_extraido_pelo_agente", extraido)

    # Mantém o que já foi conferido em rodadas anteriores quando o agente não repetir.
    anterior = dict(ctx.state.get("pedido_parcial") or {})
    combinado = {c: extraido.get(c) or anterior.get(c) for c in validacao.CAMPOS}
    resultado = await validacao.validar(combinado, pid)
    ctx.state["pedido_parcial"] = {c: resultado.pedido.get(c) for c in validacao.CAMPOS if resultado.pedido.get(c)}
    repositorio.atualizar(pid, pedido=resultado.pedido)

    if not resultado.ok:
        ctx.state["pergunta"] = resultado.mensagem
        repositorio.registrar(pid, "pedido_incompleto", {"conferido": resultado.pedido, "perguntas": resultado.perguntas})
        return Event(output=resultado.mensagem, route="faltante")

    ctx.state["pedido"] = resultado.pedido
    ctx.state["gestor"] = resultado.gestor
    repositorio.registrar(pid, "pedido_estruturado", {"pedido": resultado.pedido, "gestor": resultado.gestor})
    return Event(output=resultado.pedido, route=resultado.pedido["tipo"])


async def perguntar_rh(ctx: Context, node_input: Any):
    pid = _pid(ctx)
    pendencia = {"id": uuid.uuid4().hex, "tipo": "dado_faltante", "mensagem": str(node_input)}
    repositorio.atualizar(pid, situacao="aguardando_resposta", pendencia=pendencia)
    repositorio.registrar(pid, "pergunta_ao_rh", pendencia)
    yield RequestInput(interrupt_id=pendencia["id"], message=pendencia["mensagem"], payload=pendencia)


def incorporar_resposta(ctx: Context, node_input: Any) -> str:
    resposta = node_input.get("texto") if isinstance(node_input, dict) else str(node_input)
    conversa = list(ctx.state.get("conversa") or [])
    conversa.append({"pergunta": ctx.state.get("pergunta", ""), "resposta": str(resposta)})
    ctx.state["conversa"] = conversa
    repositorio.registrar(_pid(ctx), "resposta_do_rh", conversa[-1])
    return _entrada_agente(ctx.state["texto_original"], conversa)


# ---------------------------------------------------------------------------
# Admissão
# ---------------------------------------------------------------------------

def _acessos(ctx: Context) -> list[Acesso]:
    return [Acesso(**a) for a in ctx.state["acessos"]]


def calcular_acessos(ctx: Context) -> dict[str, Any]:
    """Garantia 1: a lista sai de dados/politica.json, calculada em código."""
    pedido = ctx.state["pedido"]
    acessos = acessos_previstos(pedido["time"], pedido["nivel"], pedido["email"])
    ctx.state["acessos"] = [a.como_dict() for a in acessos]
    resumo = {
        "nao_sensiveis": [a.rotulo for a in acessos if not a.sensivel],
        "sensiveis": [a.rotulo for a in acessos if a.sensivel],
    }
    repositorio.registrar(_pid(ctx), "acessos_calculados_pela_politica", resumo)
    return resumo


async def _criar(cliente: ClienteSistemas, acesso: Acesso, email: str) -> str:
    if acesso.sistema == "email":
        return await cliente.criar_email(acesso.recurso)
    if acesso.sistema == "github":
        return await cliente.adicionar_github(acesso.recurso, email)
    if acesso.sistema == "chat":
        return await cliente.adicionar_chat(acesso.recurso, email)
    if acesso.sistema == "nuvem":
        return await cliente.atribuir_nuvem(acesso.recurso, email)
    raise ValueError(acesso.sistema)


async def _provisionar(ctx: Context, acessos: list[Acesso]) -> dict[str, str]:
    pid, email = _pid(ctx), ctx.state["pedido"]["email"]
    async with ClienteSistemas(pid) as cliente:
        resultados = await asyncio.gather(*(_criar(cliente, a, email) for a in acessos))
    saida = {}
    for acesso, resultado in zip(acessos, resultados):
        repositorio.adicionar_acesso(pid, "criados", acesso.rotulo)
        repositorio.registrar(pid, "acesso_garantido", {"acesso": acesso.rotulo, "resultado": resultado})
        saida[acesso.rotulo] = resultado
    return saida


def _no_provisionar(sistema: str) -> FunctionNode:
    async def provisionar(ctx: Context) -> dict[str, str]:
        return await _provisionar(ctx, [a for a in _acessos(ctx) if a.sistema == sistema and not a.sensivel])

    return FunctionNode(func=provisionar, name=f"provisionar_{sistema}", retry_config=REPETICAO_NO)


async def aprovacao_gestor(ctx: Context):
    """Garantia 2: o que é sensível espera o gestor do time. Só este ramo pausa."""
    pid = _pid(ctx)
    sensiveis = [a for a in _acessos(ctx) if a.sensivel]
    if not sensiveis:
        repositorio.registrar(pid, "aprovacao_dispensada", {"motivo": "perfil sem acesso sensível"})
        yield {"necessaria": False}
        return
    gestor = ctx.state.get("gestor") or {}
    pessoa = ctx.state["pedido"]["pessoa"]
    rotulos = [a.rotulo for a in sensiveis]
    pendencia = {
        "id": uuid.uuid4().hex,
        "tipo": "aprovacao",
        "mensagem": f"{gestor.get('nome', 'Gestor')}, aprova os acessos sensíveis de {pessoa}: {', '.join(rotulos)}?",
        "gestor": gestor,
        "acessos_sensiveis": rotulos,
    }
    repositorio.atualizar(pid, situacao="aguardando_resposta", pendencia=pendencia)
    repositorio.registrar(pid, "aprovacao_solicitada", pendencia)
    yield RequestInput(interrupt_id=pendencia["id"], message=pendencia["mensagem"], payload=pendencia)


async def provisionar_sensiveis(ctx: Context, node_input: Any) -> dict[str, Any]:
    pid = _pid(ctx)
    if isinstance(node_input, dict) and node_input.get("necessaria") is False:
        return {"sensiveis": "nao_aplicavel"}
    aprovado = isinstance(node_input, dict) and node_input.get("aprovado") is True
    sensiveis = [a for a in _acessos(ctx) if a.sensivel]
    repositorio.registrar(pid, "decisao_gestor", {
        "aprovado": aprovado, "gestor": ctx.state.get("gestor"), "acessos_sensiveis": [a.rotulo for a in sensiveis],
    })
    if not aprovado:
        repositorio.registrar(pid, "sensiveis_nao_criados", {"motivo": "gestor recusou"})
        return {"sensiveis": "recusados"}
    return {"sensiveis": await _provisionar(ctx, sensiveis)}


def concluir_admissao(ctx: Context, node_input: Any) -> dict[str, Any]:
    pid = _pid(ctx)
    repositorio.atualizar(pid, situacao="concluido", pendencia=None)
    repositorio.registrar(pid, "pedido_concluido", {"ramos": node_input})
    return {"situacao": "concluido"}


# ---------------------------------------------------------------------------
# Desligamento
# ---------------------------------------------------------------------------

def iniciar_desligamento(ctx: Context) -> dict[str, Any]:
    alvo = {"email": ctx.state["pedido"]["email"], **recursos_da_politica()}
    repositorio.registrar(_pid(ctx), "revogacao_planejada", alvo)
    return alvo


async def _revogar(ctx: Context, sistema: str) -> dict[str, str]:
    pid, email = _pid(ctx), ctx.state["pedido"]["email"]
    recursos = recursos_da_politica()
    async with ClienteSistemas(pid) as cliente:
        if sistema == "email":
            pares = [(email, cliente.remover_email(email))]
        elif sistema == "github":
            pares = [(t, cliente.remover_github(t, email)) for t in recursos["times_github"]]
        elif sistema == "chat":
            pares = [(c, cliente.remover_chat(c, email)) for c in recursos["canais"]]
        else:
            papeis = await cliente.remover_nuvem(email)
            pares = []
            for papel in papeis:
                repositorio.adicionar_acesso(pid, "revogados", f"nuvem:{papel}")
            repositorio.registrar(pid, "revogacao_concluida", {"sistema": "nuvem", "removidos": papeis})
            return {f"nuvem:{p}": "removido" for p in papeis}
        resultados = await asyncio.gather(*(c for _, c in pares))
    saida = {}
    for (recurso, _), resultado in zip(pares, resultados):
        if resultado == "removido":
            repositorio.adicionar_acesso(pid, "revogados", f"{sistema}:{recurso}")
        saida[f"{sistema}:{recurso}"] = resultado
    repositorio.registrar(pid, "revogacao_concluida", {"sistema": sistema, "resultados": saida})
    return saida


def _no_revogar(sistema: str) -> FunctionNode:
    async def revogar(ctx: Context) -> dict[str, str]:
        return await _revogar(ctx, sistema)

    return FunctionNode(func=revogar, name=f"revogar_{sistema}", retry_config=REPETICAO_NO)


def concluir_desligamento(ctx: Context, node_input: Any) -> dict[str, Any]:
    pid = _pid(ctx)
    repositorio.atualizar(pid, situacao="concluido", pendencia=None)
    repositorio.registrar(pid, "pedido_concluido", {"ramos": node_input})
    return {"situacao": "concluido"}


# ---------------------------------------------------------------------------
# Grafo
# ---------------------------------------------------------------------------

SISTEMAS = ("email", "github", "chat", "nuvem")


def criar_workflow() -> Workflow:
    interpretador = criar_agente()
    no_validar = FunctionNode(func=validar, name="validar")
    no_calcular = FunctionNode(func=calcular_acessos, name="calcular_acessos")
    no_aprovacao = FunctionNode(func=aprovacao_gestor, name="aprovacao_gestor")
    no_sensiveis = FunctionNode(func=provisionar_sensiveis, name="provisionar_sensiveis", retry_config=REPETICAO_NO)
    no_iniciar_desl = FunctionNode(func=iniciar_desligamento, name="iniciar_desligamento")
    juncao_admissao = JoinNode(name="juncao_admissao")
    juncao_desligamento = JoinNode(name="juncao_desligamento")

    edges: list[Any] = [
        ("START", receber, interpretador, no_validar),
        (no_validar, {"faltante": perguntar_rh, "admissao": no_calcular, "desligamento": no_iniciar_desl}),
        (perguntar_rh, incorporar_resposta, interpretador),
    ]
    for sistema in SISTEMAS:  # Garantia 4: quatro ramos paralelos + junção
        edges.append((no_calcular, _no_provisionar(sistema), juncao_admissao))
    edges.append((no_calcular, no_aprovacao, no_sensiveis, juncao_admissao))
    edges.append((juncao_admissao, concluir_admissao))
    for sistema in SISTEMAS:  # Garantia 5: revogação nos quatro sistemas, em paralelo
        edges.append((no_iniciar_desl, _no_revogar(sistema), juncao_desligamento))
    edges.append((juncao_desligamento, concluir_desligamento))
    return Workflow(name="esteira_de_acessos", edges=edges)
