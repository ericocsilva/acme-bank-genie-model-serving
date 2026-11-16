# ACME Bank - Genie Agent chamando Model Serving (via SQL, MCP e Supervisor Agent)

Demo de um **CRM agêntico**. O time de campanhas descreve um público em linguagem natural, e o **Genie Agent** monta esse público e chama um **modelo de propensão publicado no Model Serving** para prever se a campanha vai dar certo. O fluxo dispensa front customizado, polling e MCP customizado.

A demo responde às duas perguntas em aberto:

1. *Dá para chamar um endpoint de Model Serving de dentro de um Genie Agent?* **Sim.** Uma função SQL do Unity Catalog com `ai_query` é registrada no Genie Agent como *SQL function*.
2. *Dá para usar o Genie Agent via MCP / Supervisor Agent, e isso está disponível em Brazil South?* A demo mostra os dois padrões e indica o que roda nativamente em Brazil South (ver [doc 06](docs/06_disponibilidade_brazil_south.md)).

Todos os dados são **fictícios**.

## Arquitetura

```mermaid
flowchart LR
  U[Analista de CRM] -->|pergunta em linguagem natural| G

  subgraph A["Caminho A · Genie Agent (nativo em Brazil South)"]
    G[Genie Agent<br/>ACME CRM - Campanhas] -->|SQL| T[(clientes · campanhas<br/>historico_contatos)]
    G -->|SQL function| F[prever_sucesso_campanha<br/>pontuar_publico_campanha]
  end

  F -->|ai_query| MS[Model Serving<br/>acme-campaign-success<br/>CPU · scale-to-zero]
  MS --- UC[(UC Model<br/>modelo_sucesso_campanha@champion)]

  subgraph B["Caminho B · Agente próprio via MCP gerenciado"]
    AG[Agente / front próprio<br/>notebook demo_mcp_agent] -->|MCP| M1[Genie Agent MCP<br/>/api/2.0/mcp/genie/id]
    AG -->|MCP| M2[UC Functions MCP<br/>/api/2.0/mcp/functions/...]
  end
  M1 --> G
  M2 --> F

  subgraph C["Caminho C · Supervisor Agent (Cross-Geo em Brazil South)"]
    S[Supervisor Agent] -->|tool genie_space| G
    S -->|tool uc_function| F
  end
```

| Caminho | Para quem | Brazil South sem Cross-Geo | Doc |
|---|---|---|---|
| **A. Genie Agent + SQL function** | Usuário de negócio na UI do Genie (ou via API do Genie) | ✅ | [04](docs/04_genie_agent_com_model_serving.md) |
| **B. Genie MCP + UC Functions MCP** | Front ou agente próprio do banco, no lugar da chamada REST com polling | ✅ com LLM provisioned throughput ou external model | [05](docs/05_genie_via_mcp.md) |
| **C. Supervisor Agent** | Orquestração low-code multi-agente | ⚠️ exige Cross-Geo | [05b](docs/05b_supervisor_agent.md) |

## Passo a passo

| # | Documento | Conteúdo |
|---|---|---|
| 01 | [Pré-requisitos e deploy](docs/01_pre_requisitos_e_deploy.md) | Bundle (DABs), variáveis, deploy em outros workspaces, permissões e limpeza |
| 02 | [Dados e modelo](docs/02_dados_e_modelo.md) | Dados fictícios, treino e registro no Unity Catalog |
| 03 | [Model Serving e `ai_query`](docs/03_model_serving_e_ai_query.md) | Endpoint e as funções SQL que chamam o modelo |
| 04 | [Genie Agent + Model Serving](docs/04_genie_agent_com_model_serving.md) | Roteiro de demo na UI do Genie (caminho A) |
| 05 | [Genie via MCP](docs/05_genie_via_mcp.md) | Agente consumindo MCP gerenciado (caminho B) |
| 05b | [Supervisor Agent](docs/05b_supervisor_agent.md) | Multi-agente low-code (caminho C) |
| 06 | [Disponibilidade em Brazil South](docs/06_disponibilidade_brazil_south.md) | Matriz de recursos, Cross-Geo e a melhor opção fora da região |

## Início rápido

```bash
databricks auth login --host https://<workspace>.azuredatabricks.net --profile acme
databricks bundle deploy -t dev --profile acme --var="catalog=<catalogo>" --var="warehouse_id=<id>"
databricks bundle run acme_setup -t dev --profile acme
```

No fim do job, os logs mostram a URL do Genie Agent e a URL do MCP.

## Estrutura

```text
databricks.yml                 # bundle: variáveis e targets (dev, brazil)
resources/
  schema.yml                   # schema UC
  setup_job.yml                # job serverless que monta toda a demo
src/
  01_gerar_dados.py            # dados fictícios de CRM
  02_treinar_modelo.py         # modelo de propensão → UC (alias champion)
  03_publicar_endpoint.py      # Model Serving (create/update idempotente)
  04_criar_funcoes.py          # funções SQL com ai_query
  05_criar_genie_agent.py      # Genie Agent com tabelas + SQL functions
  06_criar_supervisor.py       # (opcional) Supervisor Agent
  notebooks/demo_mcp_agent.py  # demo do caminho B (MCP)
docs/                          # passo a passo
```
