"""Plugin de auditoria: registra na trilha o que acontece dentro do agente.

O plugin enxerga as chamadas de ferramenta do agente (consultas ao diretório
via MCP) e os erros do modelo. A saída estruturada do agente NÃO chega ao
plugin como saída de nó, por isso o pedido extraído é gravado na trilha pelo
nó "validar" do workflow (esteira/workflow.py), e não aqui.
"""

from typing import Any

from google.adk.plugins.base_plugin import BasePlugin

from esteira import repositorio


def _id_pedido(contexto: Any) -> str | None:
    try:
        return contexto.session.id
    except Exception:
        return None


class AuditoriaPlugin(BasePlugin):
    def __init__(self) -> None:
        super().__init__(name="auditoria")

    async def after_tool_callback(self, *, tool, tool_args, tool_context, result):  # type: ignore[override]
        pedido_id = _id_pedido(tool_context)
        if pedido_id and tool.name != "set_model_response":
            repositorio.registrar(
                pedido_id,
                "consulta_diretorio",
                {"origem": "agente", "ferramenta": tool.name, "argumentos": tool_args, "resultado": result},
            )
        return None

    async def on_tool_error_callback(self, *, tool, tool_args, tool_context, error):  # type: ignore[override]
        pedido_id = _id_pedido(tool_context)
        if pedido_id:
            repositorio.registrar(pedido_id, "erro_ferramenta_agente", {"ferramenta": tool.name, "erro": repr(error)})
        return None

    async def on_model_error_callback(self, *, callback_context, llm_request, error):  # type: ignore[override]
        pedido_id = _id_pedido(callback_context)
        if pedido_id:
            repositorio.registrar(pedido_id, "erro_modelo", {"erro": repr(error)[:500]})
        return None
