"""API HTTP da esteira (contrato do enunciado)."""

from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from esteira import repositorio
from esteira.servico import Esteira, PedidoNaoEncontrado, PendenciaInexistente, RespostaInvalida, visao_publica

estado: dict[str, Esteira] = {}


@asynccontextmanager
async def ciclo_de_vida(_: FastAPI):
    estado["esteira"] = Esteira()
    yield


app = FastAPI(title="Esteira de acessos da Nimbus", lifespan=ciclo_de_vida)


class NovoPedido(BaseModel):
    texto: str = Field(min_length=1)


class Resposta(BaseModel):
    pendencia_id: str
    resposta: dict[str, Any]


def _pedido_ou_404(pedido_id: str) -> dict[str, Any]:
    pedido = repositorio.obter(pedido_id)
    if pedido is None:
        raise HTTPException(status_code=404, detail="pedido não encontrado")
    return pedido


@app.post("/pedidos", status_code=201)
async def abrir_pedido(corpo: NovoPedido) -> dict[str, Any]:
    pedido_id = await estado["esteira"].abrir(corpo.texto)
    return visao_publica(_pedido_ou_404(pedido_id))


@app.post("/pedidos/{pedido_id}/respostas")
async def responder(pedido_id: str, corpo: Resposta) -> Any:
    _pedido_ou_404(pedido_id)
    try:
        await estado["esteira"].responder(pedido_id, corpo.pendencia_id, corpo.resposta)
    except PedidoNaoEncontrado:
        raise HTTPException(status_code=404, detail="pedido não encontrado")
    except PendenciaInexistente:
        return JSONResponse(status_code=409, content={"erro": "não existe pendência com esse id nesse pedido"})
    except RespostaInvalida as erro:
        return JSONResponse(status_code=422, content={"erro": str(erro)})
    return visao_publica(_pedido_ou_404(pedido_id))


@app.get("/pedidos/{pedido_id}")
async def consultar(pedido_id: str) -> dict[str, Any]:
    return visao_publica(_pedido_ou_404(pedido_id))


@app.get("/pedidos/{pedido_id}/trilha")
async def trilha(pedido_id: str) -> list[dict[str, Any]]:
    _pedido_ou_404(pedido_id)
    return repositorio.trilha(pedido_id)
