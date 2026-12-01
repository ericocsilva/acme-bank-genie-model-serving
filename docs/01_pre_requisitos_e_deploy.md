# 01 - Pré-requisitos e deploy (Declarative Automation Bundles)

Todo o ambiente da demo é publicado por um único bundle (`databricks.yml`). O mesmo código pode ser publicado em qualquer workspace trocando o *target* ou as variáveis.

## 1. Pré-requisitos

| Item | Detalhe |
|---|---|
| Databricks CLI | >= 0.250 (`databricks --version`) |
| Workspace | Unity Catalog habilitado, jobs serverless e SQL Warehouse **serverless** |
| Permissões | `CREATE SCHEMA` no catálogo, permissão para criar endpoints de Model Serving e Genie Agents |
| Previews (Admin → Previews) | **Managed MCP Servers** (docs 05, 05b e 08); **user authorization** para Databricks Apps (doc 07) |
| Grants de metastore admin | `EXECUTE` em `system.ai.genie_one_mcp` para usar o Genie One via MCP (doc 08) |
| Cross-Geo (apenas Brazil South) | Supervisor Agent (doc 05b) e Genie One (doc 08). Ver doc 06 |

## 2. Autenticação

```bash
databricks auth login --host https://<seu-workspace>.azuredatabricks.net --profile acme
databricks current-user me --profile acme
```

## 3. Configure o target

O target `dev` não fixa o workspace: o host vem do perfil da CLI (`--profile`). Informe `catalog` e `warehouse_id` de uma destas formas:

- Na linha de comando: `--var="catalog=<catalogo>" --var="warehouse_id=<id>"`.
- Em um arquivo local, fora do git, lido automaticamente pela CLI:

  ```bash
  mkdir -p .databricks/bundle/dev
  cat > .databricks/bundle/dev/variable-overrides.json <<'EOF'
  {"catalog": "<catalogo>", "warehouse_id": "<warehouse_id>"}
  EOF
  ```

Para um ambiente fixo, como o target `brazil`, substitua os placeholders `<...>` em `databricks.yml`.

Variáveis disponíveis:

| Variável | Para que serve | Padrão |
|---|---|---|
| `catalog` | Catálogo onde o schema será criado | *(obrigatória)* |
| `schema` | Schema da demo | `acme_crm` |
| `warehouse_id` | SQL Warehouse serverless do Genie Agent | *(obrigatória)* |
| `model_endpoint_name` | Nome do endpoint de Model Serving | `acme-campaign-success` |
| `num_clientes` | Quantidade de clientes fictícios | `20000` |
| `create_supervisor` | `"true"` cria o Supervisor Agent | `"false"` |
| `genie_title` / `genie_title_carteira` / `supervisor_name` | Nomes dos agentes | `ACME CRM - Campanhas` / `ACME CRM - Carteira e Relacionamento` / `ACME CRM Supervisor de Campanhas` |
| `principal_restrito` / `uf_restrita` | Usuário, SP ou grupo que verá só uma UF (doc 07) | vazio / `RJ` |
| `llm_endpoint` | LLM orquestrador do app | `databricks-claude-sonnet-4-5` |
| `app_name` | Nome do Databricks App | `acme-crm-assistente` |

Para descobrir o ID do warehouse:

```bash
databricks warehouses list --profile acme
```

> No target `dev` (`mode: development`), o schema recebe o prefixo do usuário, por exemplo `dev_<usuario>_acme_crm`, e o job recebe o prefixo `[dev <usuario>]`. Isso isola o ambiente de cada desenvolvedor. O target `brazil` usa `mode: production` e mantém os nomes sem prefixo.

## 4. Deploy e execução

```bash
# valida a configuração
databricks bundle validate -t dev --profile acme

# cria o schema e o job no workspace
databricks bundle deploy -t dev --profile acme

# executa o setup completo (~20-30 min na primeira vez, por causa do build do endpoint)
databricks bundle run acme_setup -t dev --profile acme
```

Para outro workspace, como Brazil South sem Cross-Geo:

```bash
databricks bundle deploy -t brazil --profile acme-br \
  --var="catalog=<catalogo>" --var="warehouse_id=<warehouse_id>"
databricks bundle run acme_setup -t brazil --profile acme-br
```

## 5. O que o job `acme_setup` faz

![Tasks do job acme_setup, em ordem](images/job_setup.png)

| Task | Script | Resultado |
|---|---|---|
| `gerar_dados` | `src/01_gerar_dados.py` | Tabelas `clientes`, `campanhas` e `historico_contatos` (dados fictícios) |
| `treinar_modelo` | `src/02_treinar_modelo.py` | Modelo `modelo_sucesso_campanha` no UC, com alias `champion` |
| `publicar_endpoint` | `src/03_publicar_endpoint.py` | Endpoint de Model Serving (CPU Small, scale-to-zero) |
| `criar_funcoes` | `src/04_criar_funcoes.py` | Funções `prever_sucesso_campanha` e `pontuar_publico_campanha` (`ai_query`) |
| `aplicar_seguranca` | `src/04b_seguranca_carteira.py` | `acesso_carteira`, row filter e máscara em `clientes`, `quem_sou_eu()` e `minha_carteira()` |
| `criar_genie_agent` | `src/05_criar_genie_agent.py` | Genie Agents **Campanhas** (com as funções do modelo) e **Carteira e Relacionamento** |
| `criar_supervisor` | `src/06_criar_supervisor.py` | (opcional) Supervisor Agent com os dois Genie Agents e as funções UC |

O Databricks App (`resources/app.yml`) é criado pelo `bundle deploy`. Para publicar o código e iniciar o app, rode `databricks bundle run acme_assistente`.

Todas as tasks são **idempotentes**: rodar o job de novo atualiza os recursos sem duplicá-los.

Para rodar só uma parte do job, use `--only`. Por exemplo, para pular dados, modelo e endpoint:

```bash
databricks bundle run acme_setup --only "criar_funcoes+" --profile acme
```

> **Por que o Genie Agent e o endpoint são criados pelo job, e não como recursos do bundle?** O bundle suporta `genie_spaces` e `model_serving_endpoints`. Porém o Genie exige que as tabelas já existam, e o endpoint exige uma versão de modelo registrada. No primeiro deploy nenhum dos dois existe ainda. Criar esses recursos no job mantém o fluxo em um único `deploy` + `run`. Depois do primeiro setup, você pode trazê-los para o bundle com `databricks bundle generate genie-space --existing-id <id>`, se preferir.

## 6. Permissões para os usuários finais

Para que outros usuários usem o Genie Agent, conceda:

```sql
GRANT USE CATALOG ON CATALOG <catalog> TO `crm-campanhas`;
GRANT USE SCHEMA, SELECT ON SCHEMA <catalog>.<schema> TO `crm-campanhas`;
GRANT EXECUTE ON FUNCTION <catalog>.<schema>.prever_sucesso_campanha TO `crm-campanhas`;
GRANT EXECUTE ON FUNCTION <catalog>.<schema>.pontuar_publico_campanha TO `crm-campanhas`;
```

Conceda também:

- **CAN QUERY** no endpoint `acme-campaign-success` (Serving → endpoint → Permissions), porque o `ai_query` roda com a identidade de quem pergunta.
- **CAN RUN** nos dois Genie Agents e **CAN USE** no SQL Warehouse.
- `EXECUTE` em `minha_carteira` e `quem_sou_eu`, e uma linha em `acesso_carteira` com a carteira do usuário ou do grupo. **Sem linha, o usuário não vê nenhum cliente** (doc 07).
- Para o app: **CAN USE** no app `acme-crm-assistente`. Para o Supervisor: **CAN QUERY** no agente.

## 7. Limpeza

```bash
databricks bundle destroy -t dev --profile acme      # remove o schema (tabelas, modelo, funções) e o job
databricks serving-endpoints delete acme-campaign-success --profile acme
```

`bundle destroy` também remove o app. Remova os Genie Agents e o Supervisor pela UI, ou com `databricks genie trash-space <id>` e `databricks supervisor-agents delete-supervisor-agent supervisor-agents/<id>`.
