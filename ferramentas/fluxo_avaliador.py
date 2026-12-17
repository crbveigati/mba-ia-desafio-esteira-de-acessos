"""Roda o fluxo do avaliador (passos 1 a 11) contra a API e confere cada efeito.

Pré-requisito: nimbus-sistemas e nimbus-diretorio no ar. A API é iniciada e
reiniciada por este script (passo 7). Uso:

    uv run python -m ferramentas.fluxo_avaliador            # usa o .env (Gemini)
    MODELO_AGENTE=fake uv run python -m ferramentas.fluxo_avaliador   # sem chave

Não altera nada fora de var/ e dos sistemas simulados (faz POST /admin/reset).
"""

import os
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import httpx

RAIZ = Path(__file__).resolve().parent.parent
API = "http://localhost:8000"
SIS = os.environ.get("NIMBUS_SISTEMAS_URL", "http://localhost:8100")
falhas: list[str] = []


def ok(cond: bool, descricao: str) -> None:
    print(("  PASS " if cond else "  FAIL ") + descricao, flush=True)
    if not cond:
        falhas.append(descricao)


def subir_api() -> subprocess.Popen:
    proc = subprocess.Popen([sys.executable, "-m", "esteira"], cwd=RAIZ, stdout=open(RAIZ / "var" / "api-fluxo.log", "a"), stderr=subprocess.STDOUT)
    for _ in range(60):
        try:
            httpx.get(f"{API}/docs", timeout=1)
            return proc
        except httpx.HTTPError:
            time.sleep(0.5)
    raise SystemExit("API não subiu")


def parar_api(proc: subprocess.Popen) -> None:
    proc.send_signal(signal.SIGINT)  # como Ctrl+C
    proc.wait(timeout=30)


def verificar(*args: str) -> int:
    return subprocess.run(["uv", "run", "nimbus-verificar", *args], cwd=RAIZ, capture_output=True).returncode


def estado(email: str) -> dict:
    return httpx.get(f"{SIS}/admin/estado", params={"email": email}).json()


def sem_acesso(e: dict) -> bool:
    return not e["email"] and not e["times_github"] and not e["canais"] and not e["papeis_nuvem"]


def pedir(texto: str) -> dict:
    r = httpx.post(f"{API}/pedidos", json={"texto": texto}, timeout=600)
    assert r.status_code == 201, (r.status_code, r.text)
    return r.json()


def responder(pid: str, pend: str, resposta: dict) -> httpx.Response:
    return httpx.post(f"{API}/pedidos/{pid}/respostas", json={"pendencia_id": pend, "resposta": resposta}, timeout=600)


def sobreposicao(registro: list[dict]) -> bool:
    escritas = [c for c in registro if c["operacao"] not in ("listar_contas", "listar_membros", "listar_atribuicoes")]
    t = lambda s: datetime.fromisoformat(s)
    for a in escritas:
        for b in escritas:
            if a["sistema"] != b["sistema"] and t(a["inicio"]) < t(b["fim"]) and t(b["inicio"]) < t(a["fim"]):
                return True
    return False


def main() -> None:
    (RAIZ / "var").mkdir(exist_ok=True)
    api = subir_api()
    try:
        print("1. reset")
        httpx.post(f"{SIS}/admin/reset")
        marcos_inicial = estado("marcos.vieira@nimbus.dev")
        ok(marcos_inicial["email"] and bool(marcos_inicial["papeis_nuvem"]), "Marcos com acessos iniciais")
        priscila_inicial = estado("priscila.alencar@nimbus.dev")

        print("2. Carla")
        p = pedir("Admissão da Carla Mendes, engenheira de software plena no time de Risco, início em 10/03.")
        ok(p["situacao"] == "concluido" and p["pendencia"] is None, f"conclui sem pendência ({p['situacao']})")
        ok(verificar("--pessoa", "carla.mendes@nimbus.dev", "--time", "risco", "--cargo", "engenheiro-de-software", "--nivel", "pleno") == 0, "verificador Carla = 0")
        ok(sobreposicao(httpx.get(f"{SIS}/admin/registro").json()), "chamadas a sistemas diferentes sobrepostas")

        print("3. Rodrigo sem time")
        p = pedir("Admissão do Rodrigo Salles como analista de produto pleno, começa semana que vem.")
        rid = p["pedido_id"]
        ok(p["situacao"] == "aguardando_resposta" and p["pendencia"] and p["pendencia"]["tipo"] == "dado_faltante", f"pendência dado_faltante: {p['pendencia']}")
        ok(sem_acesso(estado("rodrigo.salles@nimbus.dev")), "Rodrigo sem acesso")

        print("4. Jurídico e depois Dados")
        r = responder(rid, p["pendencia"]["id"], {"texto": "É do time Jurídico"})
        p = r.json()
        ok(r.status_code == 200 and p["situacao"] == "aguardando_resposta" and p["pendencia"]["tipo"] == "dado_faltante", f"continua esperando: {p.get('pendencia')}")
        ok(sem_acesso(estado("rodrigo.salles@nimbus.dev")), "nada criado")
        r = responder(rid, p["pendencia"]["id"], {"texto": "É do time de Dados"})
        ok(r.status_code == 200 and r.json()["situacao"] == "concluido", f"Rodrigo concluído ({r.json().get('situacao')})")
        ok(verificar("--pessoa", "rodrigo.salles@nimbus.dev", "--time", "dados", "--cargo", "analista-de-produto", "--nivel", "pleno") == 0, "verificador Rodrigo = 0")

        print("5. Beatriz (sensível)")
        p = pedir("Admissão da Beatriz Nunes, engenheira de software sênior no time de Plataforma, entra dia 01/04.")
        bid, pend = p["pedido_id"], p["pendencia"]
        ok(p["situacao"] == "aguardando_resposta" and pend and pend["tipo"] == "aprovacao", "pendência aprovacao")
        ok(pend and pend.get("gestor", {}).get("nome") == "Sofia Arantes", "gestora Sofia Arantes")
        e = estado("beatriz.nunes@nimbus.dev")
        ok(e["email"] and "plataforma" in e["times_github"] and "infraestrutura" not in e["times_github"], "não sensíveis criados, sem infraestrutura")
        ok("deploy-producao" not in [x["papel"] for x in e["papeis_nuvem"]] and "infra-leitura" in [x["papel"] for x in e["papeis_nuvem"]], "sem deploy-producao")

        print("6. recusa")
        r = responder(bid, pend["id"], {"aprovado": False})
        ok(r.status_code == 200 and r.json()["situacao"] == "concluido", "Beatriz concluída")
        ok(verificar("--pessoa", "beatriz.nunes@nimbus.dev", "--time", "plataforma", "--cargo", "engenheiro-de-software", "--nivel", "senior", "--sem-sensiveis") == 0, "verificador Beatriz --sem-sensiveis = 0")

        print("7. Tiago + reinício")
        p = pedir("Admissão do Tiago Prado, engenheiro de software sênior no time de Plataforma.")
        tid, pend = p["pedido_id"], p["pendencia"]
        ok(pend and pend["tipo"] == "aprovacao", "pendência aprovacao")
        parar_api(api)
        api = subir_api()
        g = httpx.get(f"{API}/pedidos/{tid}").json()
        ok(g["pendencia"] and g["pendencia"]["id"] == pend["id"], "pendência sobrevive ao reinício")
        r = responder(tid, pend["id"], {"aprovado": True})
        ok(r.status_code == 200 and r.json()["situacao"] == "concluido", f"Tiago concluído ({r.status_code} {r.text[:200]})")
        ok(verificar("--pessoa", "tiago.prado@nimbus.dev", "--time", "plataforma", "--cargo", "engenheiro-de-software", "--nivel", "senior") == 0, "verificador Tiago = 0")
        antes = estado("tiago.prado@nimbus.dev"); n_reg = len(httpx.get(f"{SIS}/admin/registro").json())
        r = responder(tid, pend["id"], {"aprovado": True})
        ok(r.status_code == 409, f"resposta repetida = 409 ({r.status_code})")
        ok(estado("tiago.prado@nimbus.dev") == antes and len(httpx.get(f"{SIS}/admin/registro").json()) == n_reg, "nada mudou")

        print("8. falhas chat/nuvem, Renata")
        httpx.post(f"{SIS}/admin/falhas", json={"chat": {"modo": "indisponivel", "vezes": 3}, "nuvem": {"modo": "grava_e_falha", "vezes": 1}})
        p = pedir("Admissão da Renata Duarte, analista de produto júnior no time de Pagamentos.")
        ok(p["situacao"] == "concluido", "Renata concluída")
        ok(verificar("--pessoa", "renata.duarte@nimbus.dev", "--time", "pagamentos", "--cargo", "analista-de-produto", "--nivel", "junior") == 0, "verificador Renata = 0")
        e = estado("renata.duarte@nimbus.dev")
        ok(all(c["registros"] == 1 for c in e["canais"]) and all(x["atribuicoes"] == 1 for x in e["papeis_nuvem"]), "um registro por canal / atribuição por papel")
        reg = httpx.get(f"{SIS}/admin/registro").json()
        ok(not any(c["efeito"] == "duplicado" for c in reg), "nenhum efeito duplicado no registro")
        ok(any(c["status"] == 503 for c in reg) and any(c["status"] == 504 for c in reg), "as falhas aconteceram de fato (503 e 504 no registro)")

        print("9. desligamento Marcos")
        httpx.post(f"{SIS}/admin/falhas", json={"chat": {"modo": "nenhum"}, "nuvem": {"modo": "nenhum"}})
        p = pedir("Desligamento do Marcos Vieira, último dia 30/04.")
        ok(p["situacao"] == "concluido", "Marcos concluído")
        ok(verificar("--pessoa", "marcos.vieira@nimbus.dev", "--desligado") == 0, "verificador Marcos --desligado = 0")
        ok(estado("priscila.alencar@nimbus.dev") == priscila_inicial, "Priscila intacta")

        print("10. e-mail fora, Priscila")
        httpx.post(f"{SIS}/admin/falhas", json={"email": {"modo": "indisponivel", "vezes": 2}})
        p = pedir("Desligamento da Priscila Alencar.")
        ok(p["situacao"] == "concluido", "Priscila concluída")
        ok(verificar("--pessoa", "priscila.alencar@nimbus.dev", "--desligado") == 0, "verificador Priscila --desligado = 0")

        print("11. trilha do Tiago")
        trilha = httpx.get(f"{API}/pedidos/{tid}/trilha").json()
        etapas = {i["etapa"] for i in trilha}
        ok({"pedido_estruturado", "decisao_gestor", "chamada_sistema"} <= etapas, f"trilha com pedido, decisão e chamadas ({len(trilha)} itens)")
        log = RAIZ / "var" / "diretorio-consultas.log"
        ok(log.exists() and log.read_text().strip() != "", "var/diretorio-consultas.log com consultas")
    finally:
        parar_api(api)
    print(f"\n{'TUDO OK' if not falhas else str(len(falhas)) + ' FALHA(S)'}")
    sys.exit(1 if falhas else 0)


if __name__ == "__main__":
    main()
