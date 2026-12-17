"""Modelo falso, SÓ para testar a esteira sem chave do Gemini (MODELO_AGENTE=fake).

Não é usado no fluxo do avaliador. Ele imita o agente com expressões regulares
sobre as frases do enunciado, para exercitar o caminho real do LlmAgent no
workflow (output schema, loop de perguntas, aprovação, retomada) sem cota.
"""

import json
import re
from collections.abc import AsyncGenerator

from google.adk.models import BaseLlm, LlmRequest, LlmResponse
from google.genai import types

_CARGOS = [
    (r"engenheir[oa]s? de software", "engenheiro-de-software"),
    (r"engenheir[oa]s? de dados", "engenheiro-de-dados"),
    (r"analistas? de produto", "analista-de-produto"),
]
_NIVEIS = [(r"\bplen[oa]\b", "pleno"), (r"\bs[êe]nior\b", "senior"), (r"\bj[úu]nior\b", "junior")]


def extrair(texto: str) -> dict:
    tipo = "desligamento" if re.search(r"deslig", texto, re.I) else ("admissao" if re.search(r"admiss", texto, re.I) else None)
    pessoa = None
    m = re.search(r"(?:Admiss[ãa]o|Desligamento)\s+d[aoe]s?\s+([A-ZÁÉÍÓÚÂÊÔÃÕ][\wÀ-ú]+(?:\s+[A-ZÁÉÍÓÚÂÊÔÃÕ][\wÀ-ú]+)+)", texto)
    if m:
        pessoa = m.group(1).strip()
    times = re.findall(r"time\s+(?:de\s+|do\s+|da\s+)?([A-ZÁÉÍÓÚ][\wÀ-ú]+)", texto)
    cargo = next((cid for pad, cid in _CARGOS if re.search(pad, texto, re.I)), None)
    nivel = next((nid for pad, nid in _NIVEIS if re.search(pad, texto, re.I)), None)
    if tipo == "desligamento":
        return {"tipo": tipo, "pessoa": pessoa, "time": None, "cargo": None, "nivel": None}
    return {"tipo": tipo, "pessoa": pessoa, "time": times[-1] if times else None, "cargo": cargo, "nivel": nivel}


class ModeloFake(BaseLlm):
    model: str = "fake"

    async def generate_content_async(self, llm_request: LlmRequest, stream: bool = False) -> AsyncGenerator[LlmResponse, None]:
        textos = [p.text for c in llm_request.contents for p in (c.parts or []) if p.text]
        dados = extrair(textos[-1] if textos else "")
        yield LlmResponse(content=types.Content(role="model", parts=[types.Part(text=json.dumps(dados, ensure_ascii=False))]))
