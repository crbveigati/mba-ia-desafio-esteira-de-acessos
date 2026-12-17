"""Execução do workflow com Runner, App e sessões persistentes em SQLite."""

import asyncio
from typing import Any

from google.adk.apps import App
from google.adk.runners import Runner
from google.adk.sessions.sqlite_session_service import SqliteSessionService
from google.genai import types

from esteira import repositorio
from esteira.config import BANCO_SESSOES
from esteira.plugin import AuditoriaPlugin
from esteira.workflow import criar_workflow

NOME_APP = "esteira_nimbus"
USUARIO = "rh"
FUNCAO_PEDIR_ENTRADA = "adk_request_input"


class PedidoNaoEncontrado(Exception):
    pass


class PendenciaInexistente(Exception):
    pass


class RespostaInvalida(Exception):
    pass


class Esteira:
    def __init__(self) -> None:
        repositorio.iniciar()
        BANCO_SESSOES.parent.mkdir(parents=True, exist_ok=True)
        self.sessoes = SqliteSessionService(str(BANCO_SESSOES))
        self.app = App(name=NOME_APP, root_agent=criar_workflow(), plugins=[AuditoriaPlugin()])
        self.runner = Runner(app=self.app, session_service=self.sessoes)
        self._trava = asyncio.Lock()  # um pedido executando por vez neste processo

    async def abrir(self, texto: str) -> str:
        async with self._trava:
            sessao = await self.sessoes.create_session(app_name=NOME_APP, user_id=USUARIO)
            repositorio.criar_pedido(sessao.id, texto)
            mensagem = types.Content(role="user", parts=[types.Part(text=texto)])
            await self._executar(sessao.id, mensagem)
            return sessao.id

    async def responder(self, pedido_id: str, pendencia_id: str, resposta: dict[str, Any]) -> None:
        async with self._trava:
            atual = repositorio.obter(pedido_id)
            if atual is None:
                raise PedidoNaoEncontrado(pedido_id)
            pendencia = atual["pendencia"]
            if not pendencia or pendencia.get("id") != pendencia_id:
                raise PendenciaInexistente(pendencia_id)
            if pendencia["tipo"] == "aprovacao":
                if not isinstance(resposta.get("aprovado"), bool):
                    raise RespostaInvalida('a resposta de aprovação é {"aprovado": true} ou {"aprovado": false}')
                resposta = {"aprovado": resposta["aprovado"]}
            else:
                if not isinstance(resposta.get("texto"), str) or not resposta["texto"].strip():
                    raise RespostaInvalida('a resposta é {"texto": "..."}')
                resposta = {"texto": resposta["texto"].strip()}
            if repositorio.tomar_pendencia(pedido_id, pendencia_id) is None:
                raise PendenciaInexistente(pendencia_id)
            repositorio.registrar(pedido_id, "resposta_recebida", {"pendencia": pendencia, "resposta": resposta})
            mensagem = types.Content(
                role="user",
                parts=[types.Part(function_response=types.FunctionResponse(
                    id=pendencia_id, name=FUNCAO_PEDIR_ENTRADA, response=resposta,
                ))],
            )
            await self._executar(pedido_id, mensagem)

    async def _executar(self, pedido_id: str, mensagem: types.Content) -> None:
        erro: str | None = None
        try:
            async for evento in self.runner.run_async(user_id=USUARIO, session_id=pedido_id, new_message=mensagem):
                if getattr(evento, "error_code", None) or getattr(evento, "error_message", None):
                    erro = f"{evento.error_code}: {evento.error_message}"
        except Exception as excecao:  # noqa: BLE001
            erro = repr(excecao)
        atual = repositorio.obter(pedido_id) or {}
        if atual.get("situacao") in ("concluido",):
            return
        if erro and not atual.get("pendencia"):
            repositorio.atualizar(pedido_id, situacao="falhou", erro=erro[:1000])
            repositorio.registrar(pedido_id, "pedido_falhou", {"erro": erro[:1000]})
        elif atual.get("pendencia"):
            repositorio.atualizar(pedido_id, situacao="aguardando_resposta")
        else:
            repositorio.atualizar(pedido_id, situacao="falhou", erro=erro or "o workflow terminou sem concluir")
            repositorio.registrar(pedido_id, "pedido_falhou", {"erro": erro or "workflow terminou sem concluir"})


def visao_publica(pedido: dict[str, Any]) -> dict[str, Any]:
    situacao = pedido["situacao"]
    if situacao == "em_andamento":  # só visível durante o processamento
        situacao = "aguardando_resposta" if pedido["pendencia"] else situacao
    return {
        "pedido_id": pedido["id"],
        "situacao": situacao,
        "pendencia": pedido["pendencia"],
        "pedido": pedido["pedido"],
        "acessos": {"criados": pedido["criados"], "revogados": pedido["revogados"]},
    }
