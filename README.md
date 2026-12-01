# ACME Bank - Genie Agents chamando Model Serving, com identidade ponta a ponta (SQL, MCP, Genie One, Supervisor e App)

Demo de um **CRM agêntico**. O time de campanhas descreve um público em linguagem natural, e um **Genie Agent** monta esse público e chama um **modelo de propensão publicado no Model Serving** para prever se a campanha vai dar certo. O fluxo dispensa polling no front, MCP customizado e service principal: cada consulta roda com a identidade do analista.

A demo responde às perguntas em aberto:

1. *Dá para chamar um endpoint de Model Serving de dentro de um Genie Agent?* **Sim.** Uma função SQL do Unity Catalog com `ai_query` é registrada no Genie Agent como *SQL function*.
2. *Dá para usar o Genie Agent via MCP / Supervisor Agent, e isso está disponível em Brazil South?* A demo mostra os dois padrões e indica o que roda nativamente em Brazil South (ver [doc 06](docs/06_disponibilidade_brazil_south.md)).
3. *Como passar a identidade do analista de ponta a ponta, sem service principal?* Um Databricks App com **user authorization** (on-behalf-of-user) chama LLM, Genie One, Genie Agents e o modelo com o token do usuário. Row filter e máscara no Unity Catalog mostram a diferença por usuário ([doc 07](docs/07_identidade_ponta_a_ponta.md)).
4. *Como ter uma porta de entrada única que chama Genie Agents especializados?* Genie One via MCP, um orquestrador próprio ou o Supervisor escolhem entre dois Genie Agents especialistas: Campanhas e Carteira ([doc 08](docs/08_genie_one_e_agentes_especializados.md)).

Todos os dados são **fictícios**.

## Arquitetura

![Arquitetura da demo: quatro caminhos de entrada, Genie One e dois Genie Agents especialistas, Unity Catalog com row filter por carteira e Model Serving](docs/images/arquitetura.png)

Fonte do diagrama: [`docs/images/src/arquitetura.mmd`](docs/images/src/arquitetura.mmd). Para regenerar as imagens, veja [`docs/images/README.md`](docs/images/README.md).

| Caminho | Para quem | Brazil South sem Cross-Geo | Doc |
|---|---|---|---|
| **A. Genie Agent + SQL function** | Usuário de negócio na UI do Genie (ou via API do Genie) | ✅ | [04](docs/04_genie_agent_com_model_serving.md) |
| **B. Genie MCP + UC Functions MCP** | Front ou agente próprio do banco, no lugar da chamada REST com polling | ✅ com LLM provisioned throughput ou external model | [05](docs/05_genie_via_mcp.md) |
| **C. Supervisor Agent** | Orquestração low-code multi-agente (legacy) | ⚠️ exige Cross-Geo | [05b](docs/05b_supervisor_agent.md) |
| **D. Databricks App + user authorization** | Front do banco com identidade ponta a ponta; orquestra Genie One, Genie Agents e o modelo | ✅ no modo "sem Genie One" com LLM na região; Genie One e Supervisor exigem Cross-Geo | [07](docs/07_identidade_ponta_a_ponta.md), [08](docs/08_genie_one_e_agentes_especializados.md) |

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
| 07 | [Identidade ponta a ponta (OBO)](docs/07_identidade_ponta_a_ponta.md) | Row filter por carteira, `quem_sou_eu()`, Databricks App com user authorization (caminho D) |
| 08 | [Genie One e Genie Agents especializados](docs/08_genie_one_e_agentes_especializados.md) | Genie One via MCP, orquestrador próprio e Supervisor chamando dois especialistas |

## Início rápido

```bash
databricks auth login --host https://<workspace>.azuredatabricks.net --profile acme
databricks bundle deploy -t dev --profile acme --var="catalog=<catalogo>" --var="warehouse_id=<id>"
databricks bundle run acme_setup -t dev --profile acme
```

No fim do job, os logs mostram as URLs dos Genie Agents e dos MCPs. Para publicar o app do caminho D:

```bash
databricks bundle run acme_assistente -t dev --profile acme
```

## Estrutura

```text
databricks.yml                 # bundle: variáveis e targets (dev, brazil)
resources/
  schema.yml                   # schema UC
  setup_job.yml                # job serverless que monta toda a demo
  app.yml                      # Databricks App com user_api_scopes (caminho D)
src/
  01_gerar_dados.py            # dados fictícios de CRM
  02_treinar_modelo.py         # modelo de propensão → UC (alias champion)
  03_publicar_endpoint.py      # Model Serving (create/update idempotente)
  04_criar_funcoes.py          # funções SQL com ai_query
  04b_seguranca_carteira.py    # row filter + máscara por carteira, quem_sou_eu()
  05_criar_genie_agent.py      # Genie Agents Campanhas e Carteira
  06_criar_supervisor.py       # (opcional) Supervisor Agent com os dois Genie Agents
  notebooks/demo_mcp_agent.py  # demo do caminho B (MCP)
  notebooks/demo_genie_one_orquestrador.py  # Genie One + especialistas (doc 08)
apps/acme_crm_assistente/      # app FastAPI: identidade do usuário de ponta a ponta
docs/                          # passo a passo (pt-BR)
  images/                      # diagramas PNG + fontes Mermaid (src/)
```
