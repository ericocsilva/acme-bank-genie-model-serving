# 05b - Caminho C: Supervisor Agent (Agent Bricks)

> ⚠️ **Azure Brazil South:** o Supervisor Agent só funciona com **Cross-Geo processing** habilitado, e a documentação o marca como *legacy* ("not recommended for new systems"). Ver doc 06.

> Desde a última revisão, a demo registra **dois** Genie Agents especializados (`genie_campanhas` e `genie_carteira`) e a função `quem_sou_eu`. A execução com os dois especialistas e a comparação com Genie One e um orquestrador próprio estão no [doc 08](08_genie_one_e_agentes_especializados.md). Para saber como o Supervisor propaga a identidade do usuário, veja o [doc 07](07_identidade_ponta_a_ponta.md).

O Supervisor Agent é a forma **low-code** de orquestrar vários agentes e tools. Na demo, ele é criado pela task `criar_supervisor` (`src/06_criar_supervisor.py`), que só roda com `create_supervisor: "true"`.

## 1. Arquitetura

```text
Usuário ─► Supervisor Agent "ACME CRM Supervisor de Campanhas"  (endpoint mas-<id>-endpoint)
              ├── tool genie_crm               (genie_space) ─► Genie Agent ─► SQL + prever_sucesso_campanha ─► Model Serving
              └── tool prever_sucesso_campanha (uc_function) ─► prever_sucesso_campanha_json ─► ai_query ─► Model Serving
                                                                  (só com o preview Managed MCP Servers)
```

| Tool | Tipo | Quando o Supervisor usa |
|---|---|---|
| `genie_crm` | `genie_space` | Perguntas sobre dados e, **sem a tool UC**, também as previsões. O Genie tem as SQL functions do doc 04 |
| `prever_sucesso_campanha` | `uc_function` | Previsão direta, com parâmetros estruturados |

### Aprendizados do teste

- **Tool `uc_function`**: no workspace da demo, o Supervisor só registra a função quando o preview **Managed MCP Servers** está habilitado. Sem o preview, toda chamada ao Supervisor falha com `Failed to register UC function tool ... Verify the function exists and is accessible`. Por isso o script testa o MCP de funções antes e só adiciona a tool se ele responder.
- **Função escalar**: para a tool `uc_function`, use uma função **escalar**. A demo usa `prever_sucesso_campanha_json`, que retorna um JSON. A versão *table-valued* fica para o Genie.
- **Instruções explícitas**: diga ao Supervisor para **não escrever código** e usar somente as tools listadas. Quando a tool de previsão estava indisponível e as instruções ainda a citavam, o Supervisor tentou improvisar uma chamada HTTP em Python.
- **Genie em chat mode**: a tool `genie_space` chama o Genie Agent como sub-agente. O Supervisor reescreve a pergunta (`genie_query`) e recebe a tabela de resultado.

## 2. Criação (o que o script faz)

```bash
# 1. Supervisor
databricks supervisor-agents create-supervisor-agent "ACME CRM Supervisor de Campanhas" \
  --description "Orquestra o Genie Agent de CRM e o modelo de sucesso de campanha" \
  --instructions "<instruções do script>" --profile acme

# 2. Tool Genie
databricks supervisor-agents create-tool supervisor-agents/<id> genie_crm --profile acme --json '{
  "tool_type": "genie_space",
  "description": "Genie Agent de CRM do ACME Bank: clientes, campanhas e PREVISÃO de sucesso (Model Serving)",
  "genie_space": {"id": "<space_id>"}}'

# 3. Tool função UC (requer Managed MCP Servers)
databricks supervisor-agents create-tool supervisor-agents/<id> prever_sucesso_campanha --profile acme --json '{
  "tool_type": "uc_function",
  "description": "Prevê o sucesso de uma campanha (Model Serving). Parâmetros: p_produto, p_canal, filtros...",
  "uc_function": {"name": "<catalog>.<schema>.prever_sucesso_campanha_json"}}'
```

O endpoint do Supervisor (`mas-<id>-endpoint`) leva até ~10 minutos para ficar `READY` após a criação.

## 3. Roteiro de demo

Na UI, abra **Agents → ACME CRM Supervisor de Campanhas** e faça a pergunta abaixo, ou chame o endpoint pela API.

**Pergunta:** *Quantos clientes Prime temos em SP e qual a previsão de sucesso de uma campanha de Investimento CDB via WhatsApp para esse público?*

Execução real (resumida). O Supervisor decompôs a pergunta em **duas chamadas** ao Genie:

```text
CALL genie_crm {"genie_query": "Quantos clientes do segmento Prime temos no estado de SP?"}
  ← | qtd_clientes | 711 |
CALL genie_crm {"genie_query": "Preveja o sucesso de uma campanha de Investimento CDB via WhatsApp para clientes do segmento Prime no estado de SP"}
  ← | Investimento CDB | WhatsApp | 711 | 0.1402 | 99.7 | 0.1013 | Sucesso provável: acima do histórico |
```

Resposta final:

> **Clientes Prime em SP:** 711 clientes.
> **Previsão - Investimento CDB via WhatsApp:** taxa prevista **14,02%**, ~**100** conversões, histórico de 10,13%. **Sucesso provável**: 38% acima do histórico.

### Com a tool `uc_function` (Managed MCP Servers habilitado)

**Pergunta:** *Preveja o sucesso de uma campanha de Seguro de Vida pelo Gerente para clientes acima de 50 anos do segmento Exclusive.*

```text
CALL <catalog>__<schema>__prever_sucesso_campanha_json
     {"p_produto": "Seguro de Vida", "p_canal": "Gerente", "p_segmento": "Exclusive", "p_idade_min": 50}
```

> Público de **1.286** clientes, taxa prevista **21,66%**, ~**279** conversões. Não há histórico de Seguro de Vida via Gerente, então a previsão vem apenas do modelo.

Nesse teste, a primeira tentativa do Supervisor passou os filtros vazios como a *string* `"null"`. Ele corrigiu sozinho na segunda chamada, enviando só os parâmetros informados. Para evitar a tentativa extra, mantenha nas instruções e na descrição da tool a orientação "passe apenas os filtros pedidos pelo usuário".

## 4. Chamando o Supervisor por API (front próprio)

```python
from databricks.sdk import WorkspaceClient
import requests

w = WorkspaceClient(profile="acme")
r = requests.post(
    f"{w.config.host}/serving-endpoints/<mas-endpoint>/invocations",
    headers=w.config.authenticate(),
    json={"input": [{"role": "user", "content": "Preveja o sucesso de Cartão Platinum por Push App para clientes digitais"}]},
)
for item in r.json()["output"]:
    if item["type"] == "message":
        print(item["content"][0]["text"])
```
