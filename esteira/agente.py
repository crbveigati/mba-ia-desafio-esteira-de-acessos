"""O agente que lê o pedido do RH (LlmAgent com output schema e o diretório via MCP).

O agente só extrai: tipo, pessoa, time, cargo e nível. Ele não decide acesso e
não grava nada. O que ele devolve é conferido em código (esteira/validacao.py)
contra o mesmo servidor MCP antes de qualquer passo seguinte.
"""

from typing import Literal

from google.adk.agents import LlmAgent
from google.adk.tools.mcp_tool import McpToolset, StreamableHTTPConnectionParams
from google.genai import types
from pydantic import BaseModel, Field

from esteira.config import DIRETORIO_URL, MODELO_AGENTE


class PedidoExtraido(BaseModel):
    """Pedido estruturado extraído do texto do RH. Campo ausente no texto = null."""

    tipo: Literal["admissao", "desligamento"] | None = Field(
        default=None, description="admissao ou desligamento; null se o texto não deixar claro"
    )
    pessoa: str | None = Field(default=None, description="nome completo da pessoa, como escrito no pedido")
    time: str | None = Field(default=None, description="id do time no diretório (ex.: risco); null se não informado")
    cargo: str | None = Field(default=None, description="id do cargo no diretório (ex.: engenheiro-de-software)")
    nivel: str | None = Field(default=None, description="junior, pleno ou senior; null se não informado")


INSTRUCAO = """Você lê pedidos do RH da Nimbus, escritos em português, e devolve o pedido estruturado.

Campos:
- tipo: "admissao" ou "desligamento".
- pessoa: o nome completo da pessoa, exatamente como está no texto.
- time, cargo, nivel: só na admissão. No desligamento, deixe null.

Use as ferramentas do diretório para converter o que o RH escreveu nos ids oficiais:
listar_times / consultar_time para o time (ex.: "time de Risco" -> "risco") e
listar_cargos para cargo e nível (ex.: "engenheira de software plena" ->
cargo "engenheiro-de-software", nivel "pleno"; "sênior" -> "senior").

Regras obrigatórias:
- Nunca invente nem deduza um valor que o RH não escreveu. Se o time, o cargo ou
  o nível não aparecem no texto, devolva null nesse campo.
- Se o RH citar um time, cargo ou nível que não existe no diretório, devolva o
  valor como ele escreveu (sem trocar por um parecido). O sistema vai perguntar.
- Você não escolhe acessos e não cria nada: só extrai os campos.
- Quando o texto trouxer perguntas feitas ao RH e as respostas, use as respostas
  para completar ou corrigir os campos do pedido original.
"""


def _modelo():
    if MODELO_AGENTE == "fake":
        # Somente para testes locais sem chave (ferramentas/modelo_fake.py).
        from ferramentas.modelo_fake import ModeloFake

        return ModeloFake()
    from google.adk.models.google_llm import Gemini

    return Gemini(
        model=MODELO_AGENTE,
        retry_options=types.HttpRetryOptions(attempts=5, initial_delay=2.0, max_delay=30.0, exp_base=2.0),
    )


def criar_agente() -> LlmAgent:
    return LlmAgent(
        name="interpretador_de_pedidos",
        model=_modelo(),
        instruction=INSTRUCAO,
        output_schema=PedidoExtraido,
        output_key="extraido",
        tools=[
            McpToolset(
                connection_params=StreamableHTTPConnectionParams(url=DIRETORIO_URL),
                tool_filter=["listar_times", "consultar_time", "listar_cargos", "consultar_colaborador"],
            )
        ],
        generate_content_config=types.GenerateContentConfig(temperature=0),
    )
