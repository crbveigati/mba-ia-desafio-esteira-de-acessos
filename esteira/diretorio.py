"""Cliente do diretório da Nimbus, sempre pelo servidor MCP (nunca lendo o JSON).

Cada consulta feita pelo código fica também na trilha do pedido.
"""

import asyncio
import json
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client

from esteira import repositorio
from esteira.config import DIRETORIO_URL


def _conteudo(resultado: Any) -> dict[str, Any]:
    estruturado = getattr(resultado, "structuredContent", None)
    if isinstance(estruturado, dict):
        if set(estruturado) == {"result"} and isinstance(estruturado["result"], dict):
            return estruturado["result"]
        return estruturado
    for parte in getattr(resultado, "content", []) or []:
        texto = getattr(parte, "text", None)
        if texto:
            return json.loads(texto)
    return {}


async def consultar(ferramenta: str, argumentos: dict[str, Any], pedido_id: str) -> dict[str, Any]:
    ultimo_erro: Exception | None = None
    for tentativa in range(1, 6):
        try:
            async with streamablehttp_client(DIRETORIO_URL) as (leitura, escrita, _):
                async with ClientSession(leitura, escrita) as sessao:
                    await sessao.initialize()
                    resultado = await sessao.call_tool(ferramenta, argumentos)
            if getattr(resultado, "isError", False):
                raise RuntimeError(f"ferramenta {ferramenta} devolveu erro: {resultado.content}")
            dados = _conteudo(resultado)
            repositorio.registrar(
                pedido_id,
                "consulta_diretorio",
                {"origem": "codigo", "ferramenta": ferramenta, "argumentos": argumentos, "resultado": dados},
            )
            return dados
        except Exception as erro:  # rede ou servidor MCP fora do ar
            ultimo_erro = erro
            await asyncio.sleep(0.5 * tentativa)
    repositorio.registrar(pedido_id, "erro_diretorio", {"ferramenta": ferramenta, "erro": repr(ultimo_erro)})
    raise RuntimeError(f"diretório indisponível: {ultimo_erro!r}")
