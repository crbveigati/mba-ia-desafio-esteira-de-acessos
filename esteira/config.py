"""Configuração lida do ambiente (e do arquivo .env, que fica fora do Git)."""

import os
from pathlib import Path

from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent
load_dotenv(RAIZ / ".env")

# Modelo Gemini do agente que lê o pedido. A chave vem de GOOGLE_API_KEY.
MODELO_AGENTE = os.getenv("MODELO_AGENTE", "gemini-2.5-flash")

SISTEMAS_URL = os.getenv("NIMBUS_SISTEMAS_URL", "http://localhost:8100").rstrip("/")
DIRETORIO_URL = os.getenv("NIMBUS_DIRETORIO_URL", "http://localhost:8765/mcp")

VAR = RAIZ / "var"
BANCO_ESTEIRA = Path(os.getenv("ESTEIRA_BANCO", str(VAR / "esteira.db")))
BANCO_SESSOES = Path(os.getenv("ESTEIRA_BANCO_SESSOES", str(VAR / "esteira-sessoes-adk.db")))
CAMINHO_POLITICA = RAIZ / "dados" / "politica.json"

API_HOST = os.getenv("ESTEIRA_HOST", "127.0.0.1")
API_PORTA = int(os.getenv("ESTEIRA_PORTA", "8000"))

# Política de repetição das chamadas aos sistemas (por operação).
MAX_TENTATIVAS = int(os.getenv("ESTEIRA_MAX_TENTATIVAS", "40"))
ESPERA_INICIAL_S = float(os.getenv("ESTEIRA_ESPERA_INICIAL_S", "0.2"))
ESPERA_MAXIMA_S = float(os.getenv("ESTEIRA_ESPERA_MAXIMA_S", "2.0"))
