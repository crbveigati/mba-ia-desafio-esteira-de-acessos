# Esteira de acessos da Nimbus

Solução do desafio **"Acesso na medida: a esteira de acessos da Nimbus"** (MBA Full Cycle, módulo Desenvolvimento de Agentes com IA), feita com **Google ADK 2.16.1** (versão exata fixada no `pyproject.toml`).

> O modelo lê o pedido, a política decide o acesso e o código garante que ele aconteça uma vez só.

O enunciado original está no repositório base: https://github.com/devfullcycle/mba-ia-desafio-esteira-de-acessos

## Arquitetura

```
POST /pedidos ──► Runner (App + SqliteSessionService + AuditoriaPlugin) ──► Workflow "esteira_de_acessos"

START ─► receber ─► interpretador_de_pedidos (LlmAgent + MCP) ─► validar
                         ▲                                         │
                         │                          ┌──────────────┼───────────────────────┐
                         │                    "faltante"      "admissao"            "desligamento"
                         │                          ▼              ▼                       ▼
              incorporar_resposta ◄── perguntar_rh       calcular_acessos        iniciar_desligamento
                                     (RequestInput)            │                        │
                     ┌──────────────┬──────────────┬───────────┼──────────────┐    ┌────┼────┬────────┬────────┐
                     ▼              ▼              ▼           ▼              ▼    ▼    ▼    ▼        ▼        │
             provisionar_email provisionar_github provisionar_chat provisionar_nuvem aprovacao_gestor   revogar_email/github/chat/nuvem
                     │              │              │           │        (RequestInput)        │
                     │              │              │           │              ▼               ▼
                     │              │              │           │      provisionar_sensiveis  juncao_desligamento (JoinNode)
                     └──────────────┴──────────────┴───────────┴──────────────┘               ▼
                                              juncao_admissao (JoinNode)              concluir_desligamento
                                                     ▼
                                              concluir_admissao
```

O grafo está em `esteira/workflow.py` (função `criar_workflow`). Cada nó e o motivo da escolha:

| Nó | Tipo | O que faz e por quê |
|---|---|---|
| `receber` | FunctionNode | Guarda o texto original no estado da sessão e abre a trilha. Código, porque não há nada a interpretar. |
| `interpretador_de_pedidos` | **LlmAgent** (`esteira/agente.py`) | Único ponto com modelo. `output_schema=PedidoExtraido` (tipo, pessoa, time, cargo, nível) e `McpToolset` apontando para `http://localhost:8765/mcp` (`listar_times`, `consultar_time`, `listar_cargos`, `consultar_colaborador`) para converter "time de Risco" e "engenheira plena" nos ids do diretório. Ele só extrai; não escolhe acesso nem grava nada. |
| `validar` | FunctionNode | Confere **em código, pelo mesmo servidor MCP** (`esteira/diretorio.py`, `esteira/validacao.py`), o que o agente devolveu: time existe (e quem é o gestor), cargo e nível existem, a pessoa do desligamento está ativa. Calcula o e-mail pela regra 3. Emite a rota `faltante`, `admissao` ou `desligamento`. Código porque conferir não é decisão de modelo: um modelo pequeno troca cargo e nível. |
| `perguntar_rh` | FunctionNode com `RequestInput` | Pendência `dado_faltante`. Pausa o workflow antes de qualquer criação. |
| `incorporar_resposta` | FunctionNode | Junta pergunta e resposta ao texto original e devolve ao agente (laço). Um time inexistente ("Jurídico") volta a `validar` e gera nova pergunta. |
| `calcular_acessos` | FunctionNode | Aplica `dados/politica.json` (`esteira/politica.py`) e separa sensíveis. |
| `provisionar_{email,github,chat,nuvem}` | 4 FunctionNodes em paralelo | Um ramo por sistema, cada um com a semântica de idempotência daquele sistema (`esteira/sistemas.py`). `RetryConfig` do ADK como segunda camada de repetição. |
| `aprovacao_gestor` | FunctionNode com `RequestInput` | Ramo irmão dos quatro acima. No ADK, um nó que espera humano pausa **só o próprio ramo**: os não sensíveis são criados enquanto a decisão não chega. Sem sensíveis, passa direto. |
| `provisionar_sensiveis` | FunctionNode | Recebe `{"aprovado": true/false}`; cria os sensíveis só com aprovação; registra a decisão do gestor na trilha. |
| `juncao_admissao` / `juncao_desligamento` | JoinNode | Barreira: o pedido só conclui quando todos os ramos terminam. |
| `iniciar_desligamento`, `revogar_*`, `concluir_*` | FunctionNodes | Revogação nos quatro sistemas em paralelo, com todos os times/canais citados na política. |

Demais peças:

- **API** (`esteira/api.py`, FastAPI) e **execução** (`esteira/servico.py`): `Runner` + `App` + `SqliteSessionService` (`var/esteira-sessoes-adk.db`). Uma chamada devolve quando o workflow conclui ou pausa. Responder uma pendência = enviar ao Runner uma mensagem com `FunctionResponse(id=<pendencia_id>, name="adk_request_input", response=...)`: é assim que um cliente fora do `adk web` responde a uma pausa pendente; o Runner localiza a invocação pelo id e o workflow é reidratado a partir dos eventos persistidos.
- **Estado público e trilha** (`esteira/repositorio.py`, SQLite em `var/esteira.db`): situação, pendência, pedido, criados/revogados e a trilha, que sobrevivem a reinícios.
- **Plugin** (`esteira/plugin.py`, `AuditoriaPlugin`): grava na trilha as chamadas de ferramenta MCP feitas pelo agente e os erros do modelo.

### Limitações do framework encontradas e como contornei

1. **A saída do agente não chega ao plugin como saída de nó.** O pedido extraído é gravado na trilha pelo nó `validar` (etapas `pedido_extraido_pelo_agente` e `pedido_estruturado`), não pelo plugin.
2. **A resposta a um `RequestInput` vira a entrada do nó seguinte, e só ela.** Os dados do pedido (pessoa, e-mail, acessos, gestor) são lidos de `ctx.state` (persistido na sessão), nunca da entrada do nó.
3. **Pausa só do ramo.** Aproveitada de propósito: a aprovação é um ramo irmão dos quatro provisionamentos, então eles terminam antes de a API devolver a pendência.
4. **409 numa resposta repetida.** Para não depender de como o ADK trata uma resposta para uma pausa já respondida, a pendência é consumida de forma atômica em `repositorio.tomar_pendencia` antes de retomar o Runner; a segunda resposta não acha pendência e recebe 409 sem tocar em nada.

## Garantias

### Garantia 1: quem decide acesso é a política

- `esteira/politica.py`, função `acessos_previstos(time, nivel, email)`: soma `todos` + `por_time[time]` + `por_nivel[nivel]` lidos de `dados/politica.json` e marca os sensíveis pelo bloco `sensiveis`:

```python
camadas = (politica.get("todos", {}), politica["por_time"][time], politica["por_nivel"][nivel])
...
acessos.append(Acesso(sistema, recurso, (sistema, recurso) in sensiveis))
```

- `esteira/workflow.py`, nó `calcular_acessos` chama essa função com time e nível **já conferidos no diretório** por `esteira/validacao.py`. O modelo só fornece texto; ele não tem ferramenta de escrita nem lista de acessos. Nenhum módulo da solução importa `nimbus/` (`grep -r "from nimbus\|import nimbus" esteira ferramentas` não encontra nada).

### Garantia 2: nada sensível sem o gestor

- `esteira/workflow.py`, nó `aprovacao_gestor`: se há sensíveis, grava a pendência `aprovacao` com o gestor do time (vindo de `consultar_time` no MCP) e os acessos em questão, e faz `yield RequestInput(...)`. Os nós `provisionar_*` filtram `not a.sensivel`; só `provisionar_sensiveis` cria sensíveis, e apenas com `node_input.get("aprovado") is True`:

```python
aprovado = isinstance(node_input, dict) and node_input.get("aprovado") is True
...
if not aprovado:
    repositorio.registrar(pid, "sensiveis_nao_criados", {"motivo": "gestor recusou"})
    return {"sensiveis": "recusados"}
```

- Sobrevive ao reinício: sessões do ADK em SQLite (`esteira/servico.py`, `SqliteSessionService`) e pendência em `var/esteira.db`. A retomada usa o id da pendência como `FunctionResponse.id` (`Esteira.responder`). Resposta repetida: `repositorio.tomar_pendencia` + `PendenciaInexistente` → 409.

### Garantia 3: cada acesso acontece uma vez só

`esteira/sistemas.py`, classe `ClienteSistemas`. Toda operação é idempotente **antes** de ser repetida (`_insistir`, backoff exponencial, repete só 5xx/erro de rede):

- e-mail (`criar_email`): `409` é sucesso;
- GitHub (`adicionar_github`): PUT idempotente;
- chat (`adicionar_chat`): lê o canal antes e envia `Idempotency-Key: esteira:{canal}:{email}`, estável entre tentativas;
- nuvem (`atribuir_nuvem`): sem chave de idempotência, então **lê antes de cada tentativa de escrita**:

```python
if any(a.get("papel") == papel for a in await self._papeis(email, n)):
    return "criado" if n > 1 else "ja_existia"
r = await self._chamar("nuvem", "POST", "/nuvem/papeis", n, corpo={"email": email, "papel": papel})
```

Com `grava_e_falha` (efeito aplicado + 504) a releitura encontra o papel e não escreve de novo; nada é criado em duplicado para depois limpar. A garantia é do código HTTP; o modelo não participa desta etapa.

### Garantia 4: os quatro sistemas em paralelo

`esteira/workflow.py`, `criar_workflow`: quatro arestas saindo de `calcular_acessos` para `provisionar_{email,github,chat,nuvem}`, todas entrando em `JoinNode(name="juncao_admissao")`:

```python
for sistema in SISTEMAS:  # Garantia 4: quatro ramos paralelos + junção
    edges.append((no_calcular, _no_provisionar(sistema), juncao_admissao))
edges.append((no_calcular, no_aprovacao, no_sensiveis, juncao_admissao))
edges.append((juncao_admissao, concluir_admissao))
```

Os nós são `async` e o ADK agenda ramos irmãos como tarefas concorrentes; dentro de um ramo, os recursos do mesmo sistema também saem juntos (`asyncio.gather` em `_provisionar`). No `GET /admin/registro`, as escritas de sistemas diferentes aparecem com intervalos sobrepostos (a admissão da Carla leva cerca de 1 s em vez de 8 × 800 ms).

### Garantia 5: desligamento não deixa sobra

`esteira/workflow.py`, `_revogar` + `esteira/sistemas.py`: revoga o e-mail, **todos** os times do GitHub e canais citados em qualquer bloco da política (`politica.recursos_da_politica`, inclusive os sensíveis), e todas as atribuições de nuvem da pessoa (`remover_nuvem` relê até não sobrar nenhuma). Cada remoção é por e-mail ou id da própria pessoa, então ninguém mais é tocado. Com um sistema fora do ar, `_insistir` repete (`ESTEIRA_MAX_TENTATIVAS`, padrão 40) e, se esgotar, o `RetryConfig` do nó reexecuta o ramo, o que é seguro porque toda operação é idempotente (`404` de remoção = já removido).

### Trilha de auditoria

`GET /pedidos/{id}/trilha` lê `var/esteira.db` (`esteira/repositorio.py`, `registrar` / `trilha`). Etapas: `pedido_recebido`, `consulta_diretorio` (origem código ou agente), `pedido_extraido_pelo_agente`, `pedido_incompleto`, `pergunta_ao_rh`, `resposta_recebida`, `resposta_do_rh`, `pedido_estruturado`, `acessos_calculados_pela_politica`, `aprovacao_solicitada`, `decisao_gestor`, `chamada_sistema` (método, caminho, tentativa, status, resultado), `acesso_garantido`, `revogacao_concluida`, `pedido_concluido`, `pedido_falhou`, `erro_modelo`.

## Como rodar

### Pré-requisitos

- Python 3.12+ e [uv](https://docs.astral.sh/uv/).
- Uma chave do Google AI Studio (Gemini).

### Variáveis do `.env`

```bash
cp .env.example .env
```

| Variável | Para quê | Padrão |
|---|---|---|
| `GOOGLE_API_KEY` | chave do Google AI Studio | (vazia, obrigatória) |
| `GOOGLE_GENAI_USE_VERTEXAI` | usar AI Studio, não Vertex | `FALSE` |
| `MODELO_AGENTE` | modelo Gemini do agente | `gemini-2.5-flash` |
| `NIMBUS_SISTEMAS_URL` | sistemas simulados | `http://localhost:8100` |
| `NIMBUS_DIRETORIO_URL` | diretório MCP | `http://localhost:8765/mcp` |

Opcionais: `ESTEIRA_PORTA` (8000), `ESTEIRA_MAX_TENTATIVAS` (40), `ESTEIRA_BANCO` e `ESTEIRA_BANCO_SESSOES` (arquivos em `var/`). O fluxo do avaliador faz algumas dezenas de chamadas ao modelo; se a cota diária do modelo acabar, troque `MODELO_AGENTE` por outro Gemini com cota disponível.

### Subir (três terminais, a partir da raiz do projeto)

```bash
uv sync
uv run nimbus-sistemas      # terminal 1: http://localhost:8100
uv run nimbus-diretorio     # terminal 2: http://localhost:8765/mcp
uv run python -m esteira    # terminal 3: API em http://localhost:8000
```

Para reiniciar a API, Ctrl+C no terminal 3 e o mesmo comando de novo. Pedidos e pendências ficam em `var/` (fora do Git); para começar do zero, apague `var/esteira.db` e `var/esteira-sessoes-adk.db` com a API parada.

### Exemplo

```bash
curl -s -X POST localhost:8000/pedidos -H 'Content-Type: application/json' \
  -d '{"texto": "Admissão da Beatriz Nunes, engenheira de software sênior no time de Plataforma, entra dia 01/04."}'
curl -s -X POST localhost:8000/pedidos/<pedido_id>/respostas -H 'Content-Type: application/json' \
  -d '{"pendencia_id": "<id da pendência>", "resposta": {"aprovado": false}}'
curl -s localhost:8000/pedidos/<pedido_id>/trilha
```

### Roteiro automático (opcional)

`ferramentas/fluxo_avaliador.py` sobe a API, executa os passos 1 a 11 do fluxo do avaliador (inclusive o reinício do passo 7) e confere cada efeito com `nimbus-verificar`, `/admin/estado` e `/admin/registro`. Com os dois serviços da Nimbus no ar e a API parada:

```bash
uv run python -m ferramentas.fluxo_avaliador                       # com o Gemini do .env
MODELO_AGENTE=fake uv run python -m ferramentas.fluxo_avaliador    # sem chave
```

`MODELO_AGENTE=fake` usa `ferramentas/modelo_fake.py`, um `BaseLlm` de teste baseado em expressões regulares que só existe para exercitar o workflow, a API, a retomada e as falhas sem gastar cota. Não faz parte da solução nem do fluxo do avaliador, que usa Gemini.
