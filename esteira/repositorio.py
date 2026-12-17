"""Persistência da esteira em SQLite: o estado público de cada pedido e a trilha.

As sessões do ADK (o histórico de eventos do workflow, que permite retomar uma
pausa depois de reiniciar a API) ficam em outro arquivo SQLite, gerenciado pelo
SqliteSessionService. Aqui fica só o que a API devolve e a trilha de auditoria.
"""

import json
import sqlite3
import threading
from datetime import datetime
from typing import Any

from esteira.config import BANCO_ESTEIRA

_trava = threading.Lock()


def _agora() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def _conexao() -> sqlite3.Connection:
    BANCO_ESTEIRA.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(BANCO_ESTEIRA, timeout=30)
    con.row_factory = sqlite3.Row
    return con


def _json(valor: Any) -> str:
    return json.dumps(valor, ensure_ascii=False, default=str)


def iniciar() -> None:
    with _trava, _conexao() as con:
        con.executescript(
            """
            CREATE TABLE IF NOT EXISTS pedidos (
                id TEXT PRIMARY KEY,
                criado_em TEXT NOT NULL,
                texto TEXT NOT NULL,
                situacao TEXT NOT NULL,
                pendencia TEXT,
                pedido TEXT,
                criados TEXT NOT NULL DEFAULT '[]',
                revogados TEXT NOT NULL DEFAULT '[]',
                erro TEXT
            );
            CREATE TABLE IF NOT EXISTS trilha (
                seq INTEGER PRIMARY KEY AUTOINCREMENT,
                pedido_id TEXT NOT NULL,
                horario TEXT NOT NULL,
                etapa TEXT NOT NULL,
                detalhe TEXT
            );
            CREATE INDEX IF NOT EXISTS trilha_pedido ON trilha (pedido_id, seq);
            """
        )


def criar_pedido(pedido_id: str, texto: str) -> None:
    with _trava, _conexao() as con:
        con.execute(
            "INSERT INTO pedidos (id, criado_em, texto, situacao) VALUES (?, ?, ?, ?)",
            (pedido_id, _agora(), texto, "em_andamento"),
        )


def obter(pedido_id: str) -> dict[str, Any] | None:
    with _trava, _conexao() as con:
        linha = con.execute("SELECT * FROM pedidos WHERE id = ?", (pedido_id,)).fetchone()
    if linha is None:
        return None
    return {
        "id": linha["id"],
        "texto": linha["texto"],
        "situacao": linha["situacao"],
        "pendencia": json.loads(linha["pendencia"]) if linha["pendencia"] else None,
        "pedido": json.loads(linha["pedido"]) if linha["pedido"] else None,
        "criados": json.loads(linha["criados"]),
        "revogados": json.loads(linha["revogados"]),
        "erro": linha["erro"],
    }


_CAMPOS = {"situacao", "pendencia", "pedido", "erro"}


def atualizar(pedido_id: str, **campos: Any) -> None:
    desconhecidos = set(campos) - _CAMPOS
    if desconhecidos:
        raise ValueError(f"campos desconhecidos: {desconhecidos}")
    sets, valores = [], []
    for nome, valor in campos.items():
        sets.append(f"{nome} = ?")
        valores.append(_json(valor) if nome in ("pendencia", "pedido") and valor is not None else valor)
    with _trava, _conexao() as con:
        con.execute(f"UPDATE pedidos SET {', '.join(sets)} WHERE id = ?", (*valores, pedido_id))


def tomar_pendencia(pedido_id: str, pendencia_id: str) -> dict[str, Any] | None:
    """Consome a pendência de forma atômica: só uma resposta consegue tomá-la."""
    with _trava, _conexao() as con:
        linha = con.execute("SELECT pendencia FROM pedidos WHERE id = ?", (pedido_id,)).fetchone()
        if linha is None or not linha["pendencia"]:
            return None
        pendencia = json.loads(linha["pendencia"])
        if pendencia.get("id") != pendencia_id:
            return None
        con.execute(
            "UPDATE pedidos SET pendencia = NULL, situacao = 'em_andamento' WHERE id = ?",
            (pedido_id,),
        )
    return pendencia


def devolver_pendencia(pedido_id: str, pendencia: dict[str, Any]) -> None:
    atualizar(pedido_id, pendencia=pendencia, situacao="aguardando_resposta")


def adicionar_acesso(pedido_id: str, lista: str, item: str) -> None:
    if lista not in ("criados", "revogados"):
        raise ValueError(lista)
    with _trava, _conexao() as con:
        linha = con.execute(f"SELECT {lista} FROM pedidos WHERE id = ?", (pedido_id,)).fetchone()
        if linha is None:
            return
        itens = json.loads(linha[lista])
        if item not in itens:
            itens.append(item)
            con.execute(f"UPDATE pedidos SET {lista} = ? WHERE id = ?", (_json(itens), pedido_id))


def registrar(pedido_id: str, etapa: str, detalhe: Any = None) -> None:
    """Acrescenta um item à trilha de auditoria do pedido."""
    with _trava, _conexao() as con:
        con.execute(
            "INSERT INTO trilha (pedido_id, horario, etapa, detalhe) VALUES (?, ?, ?, ?)",
            (pedido_id, _agora(), etapa, _json(detalhe)),
        )


def trilha(pedido_id: str) -> list[dict[str, Any]]:
    with _trava, _conexao() as con:
        linhas = con.execute(
            "SELECT horario, etapa, detalhe FROM trilha WHERE pedido_id = ? ORDER BY seq",
            (pedido_id,),
        ).fetchall()
    return [
        {"horario": l["horario"], "etapa": l["etapa"], "detalhe": json.loads(l["detalhe"]) if l["detalhe"] else None}
        for l in linhas
    ]
