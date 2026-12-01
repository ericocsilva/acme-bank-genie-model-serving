# 05b - Caminho C: Supervisor Agent (Agent Bricks)

> ⚠️ **Legacy e Cross-Geo:** a documentação marca o Supervisor Agent como *legacy* ("not recommended for new systems") e recomenda Genie Agents e Genie One para novos projetos (doc 08). Em Azure Brazil South, ele só funciona com **Cross-Geo processing** habilitado (doc 06). A demo o mantém para quem já o usa e para comparação.

O Supervisor Agent é a forma **low-code** de orquestrar vários agentes e tools. Na demo, ele é criado pela task `criar_supervisor` (`src/06_criar_supervisor.py`), que só roda com `create_supervisor: "true"`.

## 1. Arquitetura

```text
Usuário ─► Supervisor Agent "ACME CRM Supervisor de Campanhas"  (endpoint mas-<id>-endpoint, tag acme_supervisor)
              ├── genie_campanhas         (genie_space)  ─► Genie Agent Campanhas ─► SQL + prever_sucesso_campanha ─► Model Serving
              ├── genie_carteira          (genie_space)  ─► Genie Agent Carteira e Relacionamento ─► SQL
              ├── prever_sucesso_campanha (uc_function)  ─► prever_sucesso_campanha_json ─► ai_query ─► Model Serving
              └── quem_sou_eu             (uc_function)  ─► identidade e carteira do usuário
                                           (tools uc_function: só com o preview Managed MCP Servers)
```

| Tool | Tipo | Quando o Supervisor usa |
|---|---|---|
| `genie_carteira` | `genie_space` | Perfil da carteira, contagens, penetração de produtos, cross-sell |
| `genie_campanhas` | `genie_space` | Campanhas passadas, taxas históricas e, **sem a tool UC**, também as previsões (SQL functions do doc 04) |
| `prever_sucesso_campanha` | `uc_function` | Previsão direta, com parâmetros estruturados |
| `quem_sou_eu` | `uc_function` | "Quem sou eu?" e públicos menores que o esperado (doc 07) |

**Identidade:** o Supervisor chama cada sub-agente e cada função **como o usuário que invocou o endpoint**. O usuário final precisa de acesso a cada sub-agente (CAN RUN nos Genie Agents, `EXECUTE` nas funções), e os row filters valem por usuário. Para quem invoca: **CAN QUERY** no agente (**Agents → ⋮ → Manage permissions**).

### Aprendizados do teste

- **Tool `uc_function`**: no workspace da demo, o Supervisor só registra a função quando o preview **Managed MCP Servers** está habilitado. Sem o preview, toda chamada ao Supervisor falha com `Failed to register UC function tool ... Verify the function exists and is accessible`. Por isso o script testa o MCP de funções antes e só adiciona as tools UC se ele responder.
- **Função escalar**: para a tool `uc_function`, use uma função **escalar**. A demo usa `prever_sucesso_campanha_json` e `quem_sou_eu`, que retornam JSON. As versões *table-valued* ficam para o Genie.
- **Instruções explícitas**: diga ao Supervisor para **não escrever código** e usar somente as tools listadas. Quando a tool de previsão estava indisponível e as instruções ainda a citavam, o Supervisor tentou improvisar uma chamada HTTP em Python.
- **Um especialista por domínio**: as descrições das tools `genie_space` definem o domínio de cada Genie Agent. O Supervisor divide a pergunta e manda cada parte ao especialista certo (seção 3).
- **Chamada síncrona longa**: uma resposta com várias tools leva de 30 a 90 s. Use timeout HTTP de vários minutos no cliente.
- **Achar o endpoint sem a API do Supervisor**: a API `/api/2.1/supervisor-agents` exige o escopo OAuth `supervisor-agents`, que Databricks Apps não aceita. O script aplica a tag `acme_supervisor=<nome>` no endpoint, e o app o encontra listando endpoints (escopo `model-serving`).

## 2. Criação (o que o script faz)

```bash
# 1. Supervisor
databricks supervisor-agents create-supervisor-agent "ACME CRM Supervisor de Campanhas" \
  --description "Orquestra os Genie Agents de Campanhas e de Carteira e o modelo de sucesso de campanha" \
  --instructions "<instruções do script>" --profile acme

# 2. Um tool genie_space por especialista
databricks supervisor-agents create-tool supervisor-agents/<id> genie_campanhas --profile acme --json '{
  "tool_type": "genie_space",
  "description": "Especialista em CAMPANHAS: histórico, taxas e PREVISÃO de sucesso (Model Serving)",
  "genie_space": {"id": "<space_id_campanhas>"}}'
databricks supervisor-agents create-tool supervisor-agents/<id> genie_carteira --profile acme --json '{
  "tool_type": "genie_space",
  "description": "Especialista em CARTEIRA E RELACIONAMENTO: perfil, penetração de produtos, cross-sell",
  "genie_space": {"id": "<space_id_carteira>"}}'

# 3. Tools de função UC (requer Managed MCP Servers)
databricks supervisor-agents create-tool supervisor-agents/<id> prever_sucesso_campanha --profile acme --json '{
  "tool_type": "uc_function",
  "description": "Prevê o sucesso de uma campanha (Model Serving). Parâmetros: p_produto, p_canal, filtros...",
  "uc_function": {"name": "<catalog>.<schema>.prever_sucesso_campanha_json"}}'
databricks supervisor-agents create-tool supervisor-agents/<id> quem_sou_eu --profile acme --json '{
  "tool_type": "uc_function",
  "description": "Identidade do usuário, UFs da carteira e clientes visíveis",
  "uc_function": {"name": "<catalog>.<schema>.quem_sou_eu"}}'

# 4. Tag para o app achar o endpoint
databricks serving-endpoints patch mas-<id>-endpoint --profile acme \
  --json '{"add_tags": [{"key": "acme_supervisor", "value": "ACME CRM Supervisor de Campanhas"}]}'
```

O script é idempotente: remove tools antigas (por exemplo, a `genie_crm` de versões anteriores) e cria só as que faltam. O endpoint do Supervisor (`mas-<id>-endpoint`) leva até ~10 minutos para ficar `READY` após a criação.

## 3. Roteiro de demo

Na UI, abra **Agents → ACME CRM Supervisor de Campanhas**. Também é possível usar o modo **Supervisor Agent** do app (doc 07) ou chamar o endpoint pela API (seção 4).

**Pergunta:** *Quem sou eu? E qual a penetração de investimento no segmento Prime e a previsão de Investimento CDB via WhatsApp para esse segmento?*

Execução real. O Supervisor usou três tools diferentes:

```text
CALL quem_sou_eu {}                    ← {"usuario":"<você>","ufs_carteira":"*","clientes_visiveis":20000}
CALL genie_carteira {"genie_query": "Qual a penetração de investimento no segmento Prime?"}
CALL prever_sucesso_campanha_json {"p_produto": "Investimento CDB", "p_canal": "WhatsApp", "p_segmento": "Prime"}
     ← tamanho 2.377, taxa 14,35%, 341 conversões, histórico 10,13%
```

> Você tem acesso à carteira completa (20.000 clientes). No Prime, a penetração de investimento é **59,6%**. Investimento CDB via WhatsApp para o Prime: taxa prevista **14,35%** (histórico 10,13%), ~341 conversões. **Sucesso provável.**

A resposta levou ~80 s. Na primeira tentativa, a função recebeu os filtros vazios como a *string* `"null"` e falhou com `CAST_INVALID_INPUT`; o Supervisor corrigiu sozinho na segunda chamada. Para evitar a tentativa extra, mantenha nas instruções e na descrição da tool a orientação "passe apenas os filtros pedidos pelo usuário". O orquestrador próprio do doc 08 remove os valores `null` antes de chamar a função.

**Pergunta (pelo app, com o token do usuário):** *Quem sou eu e qual a penetração de seguro no segmento Private?*

```text
CALL quem_sou_eu {}
CALL genie_carteira {"genie_query": "Qual a penetração de seguro no segmento Private?"}
```

> No segmento Private, a penetração de seguro é de **18,82%** (595 clientes no segmento). Resposta em ~37 s.

Com um usuário restrito (doc 07), as mesmas perguntas devolvem só os clientes da carteira dele, sem mudar nada no Supervisor.

## 4. Chamando o Supervisor por API (front próprio)

Use o token **do usuário** (doc 07) para que os sub-agentes rodem com a identidade dele:

```python
import requests
from databricks.sdk import WorkspaceClient

w = WorkspaceClient(profile="acme")   # no app: WorkspaceClient(host=..., token=<x-forwarded-access-token>, auth_type="pat")
r = requests.post(
    f"{w.config.host}/serving-endpoints/<mas-endpoint>/invocations",
    headers=w.config.authenticate(), timeout=600,
    json={"input": [{"role": "user", "content": "Preveja o sucesso de Cartão Platinum por Push App para clientes digitais"}]},
)
for item in r.json()["output"]:
    if item["type"] == "function_call":
        print("tool:", item["name"], item["arguments"])
    elif item["type"] == "message":
        print(item["content"][0]["text"])
```

A função `perguntar_supervisor` em `apps/acme_crm_assistente/acme_agente.py` faz o mesmo e extrai os passos (`function_call` e `function_call_output`).
