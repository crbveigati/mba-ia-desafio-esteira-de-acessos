"""Garantias 3 e 5: cada acesso acontece uma vez só, e a revogação insiste até concluir.

Cada operação é idempotente do jeito que o sistema permite, e só então é
repetida em caso de falha (503, 504, erro de rede):

- E-mail: POST /email/contas. 201 = criado, 409 = já existia (também é sucesso).
- GitHub: PUT é idempotente por natureza (ja_era_membro).
- Chat: lê o canal antes de escrever e envia Idempotency-Key estável
  (mesmo canal + mesmo e-mail = mesma chave), então a repetição devolve 200.
- Nuvem: não tem chave de idempotência. Antes de CADA tentativa de POST,
  lê GET /nuvem/papeis?email=... e só escreve se o papel ainda não estiver lá.
  Assim um "grava_e_falha" (efeito aplicado + 504) nunca vira duplicado.

Na segunda tentativa em diante, encontrar o efeito já aplicado conta como
resultado da tentativa anterior ("criado"/"removido"), e não como estado prévio.

Toda chamada HTTP (inclusive leituras e tentativas que falharam) vai para a
trilha de auditoria do pedido, com status e resultado.
"""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import quote

import httpx

from esteira import repositorio
from esteira.config import ESPERA_INICIAL_S, ESPERA_MAXIMA_S, MAX_TENTATIVAS, SISTEMAS_URL


class FalhaTransitoria(Exception):
    """Falha que pode ser repetida: 5xx, timeout ou erro de rede."""


class FalhaDefinitiva(Exception):
    """Resposta que repetir não resolve (4xx inesperado)."""


def _p(valor: str) -> str:
    return quote(valor, safe="@")


class ClienteSistemas:
    def __init__(self, pedido_id: str, cliente: httpx.AsyncClient | None = None) -> None:
        self.pedido_id = pedido_id
        self._cliente = cliente

    async def __aenter__(self) -> "ClienteSistemas":
        if self._cliente is None:
            self._cliente = httpx.AsyncClient(base_url=SISTEMAS_URL, timeout=httpx.Timeout(15.0))
            self._proprio = True
        else:
            self._proprio = False
        return self

    async def __aexit__(self, *exc: Any) -> None:
        if self._proprio and self._cliente is not None:
            await self._cliente.aclose()

    # -- chamada única, registrada na trilha ---------------------------------

    async def _chamar(
        self, sistema: str, metodo: str, caminho: str, tentativa: int, *,
        corpo: Any = None, cabecalhos: dict[str, str] | None = None, params: dict[str, str] | None = None,
    ) -> httpx.Response:
        assert self._cliente is not None
        detalhe: dict[str, Any] = {"sistema": sistema, "metodo": metodo, "caminho": caminho, "tentativa": tentativa}
        if corpo is not None:
            detalhe["corpo"] = corpo
        if cabecalhos:
            detalhe["cabecalhos"] = cabecalhos
        if params:
            detalhe["params"] = params
        try:
            resposta = await self._cliente.request(metodo, caminho, json=corpo, headers=cabecalhos, params=params)
        except httpx.HTTPError as erro:
            detalhe.update(status=None, resultado="erro_de_rede", erro=repr(erro))
            repositorio.registrar(self.pedido_id, "chamada_sistema", detalhe)
            raise FalhaTransitoria(repr(erro)) from erro
        detalhe["status"] = resposta.status_code
        if resposta.status_code >= 500:
            detalhe["resultado"] = "falha_transitoria"
            repositorio.registrar(self.pedido_id, "chamada_sistema", detalhe)
            raise FalhaTransitoria(f"{metodo} {caminho} -> {resposta.status_code}")
        detalhe["resultado"] = "respondido"
        if resposta.content and metodo != "GET":
            try:
                detalhe["resposta"] = resposta.json()
            except ValueError:
                pass
        repositorio.registrar(self.pedido_id, "chamada_sistema", detalhe)
        return resposta

    async def _insistir(self, descricao: str, tentativa: Callable[[int], Awaitable[str]]) -> str:
        """Repete a operação idempotente até dar certo (backoff exponencial limitado)."""
        espera = ESPERA_INICIAL_S
        for numero in range(1, MAX_TENTATIVAS + 1):
            try:
                return await tentativa(numero)
            except FalhaTransitoria:
                if numero == MAX_TENTATIVAS:
                    raise
                await asyncio.sleep(espera)
                espera = min(espera * 2, ESPERA_MAXIMA_S)
        raise FalhaTransitoria(descricao)

    @staticmethod
    def _inesperado(resposta: httpx.Response) -> FalhaDefinitiva:
        return FalhaDefinitiva(f"{resposta.request.method} {resposta.request.url.path} -> {resposta.status_code}: {resposta.text[:200]}")

    # -- e-mail ----------------------------------------------------------------

    async def criar_email(self, email: str) -> str:
        async def tentar(n: int) -> str:
            r = await self._chamar("email", "POST", "/email/contas", n, corpo={"email": email})
            if r.status_code == 201:
                return "criado"
            if r.status_code == 409:  # já existe: sucesso (pode ser a nossa tentativa anterior)
                return "criado" if n > 1 else "ja_existia"
            raise self._inesperado(r)
        return await self._insistir(f"criar e-mail {email}", tentar)

    async def remover_email(self, email: str) -> str:
        async def tentar(n: int) -> str:
            r = await self._chamar("email", "DELETE", f"/email/contas/{_p(email)}", n)
            if r.status_code == 204:
                return "removido"
            if r.status_code == 404:  # já não existe: sucesso (pode ter sido a tentativa anterior)
                return "removido" if n > 1 else "nao_existia"
            raise self._inesperado(r)
        return await self._insistir(f"remover e-mail {email}", tentar)

    # -- GitHub ---------------------------------------------------------------

    async def adicionar_github(self, time: str, email: str) -> str:
        async def tentar(n: int) -> str:
            r = await self._chamar("github", "PUT", f"/github/times/{_p(time)}/membros/{_p(email)}", n)
            if r.status_code == 200:
                return "ja_existia" if r.json().get("ja_era_membro") else "criado"
            raise self._inesperado(r)
        return await self._insistir(f"github {time}", tentar)

    async def remover_github(self, time: str, email: str) -> str:
        async def tentar(n: int) -> str:
            lido = await self._chamar("github", "GET", f"/github/times/{_p(time)}/membros", n)
            if email not in lido.json().get("membros", []):
                return "removido" if n > 1 else "nao_existia"
            r = await self._chamar("github", "DELETE", f"/github/times/{_p(time)}/membros/{_p(email)}", n)
            if r.status_code == 204:
                return "removido"
            raise self._inesperado(r)
        return await self._insistir(f"remover github {time}", tentar)

    # -- chat -------------------------------------------------------------------

    async def adicionar_chat(self, canal: str, email: str) -> str:
        chave = f"esteira:{canal}:{email}"

        async def tentar(n: int) -> str:
            lido = await self._chamar("chat", "GET", f"/chat/canais/{_p(canal)}/membros", n)
            if any(reg.get("email") == email for reg in lido.json().get("registros", [])):
                return "criado" if n > 1 else "ja_existia"
            r = await self._chamar(
                "chat", "POST", f"/chat/canais/{_p(canal)}/membros", n,
                corpo={"email": email}, cabecalhos={"Idempotency-Key": chave},
            )
            if r.status_code == 201:
                return "criado"
            if r.status_code == 200:
                return "ja_existia"
            raise self._inesperado(r)
        return await self._insistir(f"chat {canal}", tentar)

    async def remover_chat(self, canal: str, email: str) -> str:
        async def tentar(n: int) -> str:
            lido = await self._chamar("chat", "GET", f"/chat/canais/{_p(canal)}/membros", n)
            if not any(reg.get("email") == email for reg in lido.json().get("registros", [])):
                return "removido" if n > 1 else "nao_existia"
            r = await self._chamar("chat", "DELETE", f"/chat/canais/{_p(canal)}/membros/{_p(email)}", n)
            if r.status_code == 204:
                return "removido"
            raise self._inesperado(r)
        return await self._insistir(f"remover chat {canal}", tentar)

    # -- nuvem ----------------------------------------------------------------

    async def _papeis(self, email: str, n: int) -> list[dict[str, Any]]:
        lido = await self._chamar("nuvem", "GET", "/nuvem/papeis", n, params={"email": email})
        return lido.json().get("atribuicoes", [])

    async def atribuir_nuvem(self, papel: str, email: str) -> str:
        async def tentar(n: int) -> str:
            # Ler antes de escrever: se uma tentativa anterior gravou e respondeu erro,
            # o papel já está lá e não escrevemos de novo.
            if any(a.get("papel") == papel for a in await self._papeis(email, n)):
                return "criado" if n > 1 else "ja_existia"
            r = await self._chamar("nuvem", "POST", "/nuvem/papeis", n, corpo={"email": email, "papel": papel})
            if r.status_code == 201:
                return "criado"
            raise self._inesperado(r)
        return await self._insistir(f"nuvem {papel}", tentar)

    async def remover_nuvem(self, email: str) -> list[str]:
        """Remove todas as atribuições da pessoa, relendo até não sobrar nenhuma."""
        removidos: list[str] = []

        async def tentar(n: int) -> str:
            atribuicoes = await self._papeis(email, n)
            for atribuicao in atribuicoes:
                if atribuicao["papel"] not in removidos:
                    removidos.append(atribuicao["papel"])
                r = await self._chamar("nuvem", "DELETE", f"/nuvem/papeis/{_p(atribuicao['id'])}", n)
                if r.status_code not in (204, 404):
                    raise self._inesperado(r)
            if atribuicoes and await self._papeis(email, n):
                raise FalhaTransitoria("ainda há atribuições")
            return "ok"

        await self._insistir(f"remover nuvem {email}", tentar)
        return removidos
