# 08 - Orquestrador → Genie Agents especializados (Genie One, Supervisor ou agente próprio)

**Ideia:** em vez de um único Genie Agent que sabe tudo, crie **especialistas** pequenos e bem curados, cada um com suas tabelas, instruções, exemplos e SQL functions. Coloque na frente um **orquestrador** que entende a pergunta e chama o especialista certo para cada parte dela.

A demo cria dois especialistas:

| Genie Agent | Domínio | SQL functions |
|---|---|---|
| **ACME CRM - Campanhas** | Campanhas passadas, taxas históricas, **previsão** com o modelo do Model Serving | `prever_sucesso_campanha`, `pontuar_publico_campanha`, `minha_carteira` |
| **ACME CRM - Carteira e Relacionamento** | Perfil da carteira, penetração de cartão/investimento/seguro, engajamento, cross-sell | `minha_carteira` |

![Três orquestradores chamando os dois Genie Agents especialistas e a função de previsão](images/orquestrador_especialistas.png)

O orquestrador pode ser escolhido entre três opções, e todas usam a identidade do usuário (doc 07):

| Orquestrador | Como chama os especialistas | Quando usar | Brazil South |
|---|---|---|---|
| **Genie One via MCP** (`system.ai.genie_one_mcp`) | Escolhe **sozinho** o Genie Agent relevante. Sem um Genie Agent adequado, consulta as tabelas diretamente | Porta de entrada ampla, perguntas exploratórias, clientes MCP prontos (Claude, ChatGPT, Cursor) | ⚠️ Cross-Geo |
| **Agente próprio** (LLM + MCP) | Você define as tools: um Genie Agent MCP por especialista, mais Genie One e funções UC | Controle total do roteamento, do front e das regras. É o padrão recomendado para o front do banco | ✅ com LLM provisioned throughput ou external model; Genie One opcional |
| **Supervisor Agent** (Agent Bricks) | Tools `genie_space` (uma por especialista) e `uc_function` | Low-code, mas **legacy**: "not recommended for new systems" | ⚠️ Cross-Geo |

## 1. Pré-requisitos

- Workspace admin: preview **Managed MCP Servers** (para `/api/2.0/mcp/genie/...` e `/api/2.0/mcp/functions/...`).
- Genie One MCP: `EXECUTE` em `system.ai.genie_one_mcp` mais `USE CATALOG system` e `USE SCHEMA system.ai`. Um metastore admin concede:

  ```bash
  databricks grants update mcp_service system.ai.genie_one_mcp --profile acme \
    --json '{"changes": [{"principal": "crm-campanhas", "add": ["EXECUTE"]}]}'
  ```

- O endpoint beta `https://<workspace>/api/2.0/mcp/genie` (sem ID) foi **desativado em 30/11/2026**. Use a URL do Unity Gateway:
  `https://<workspace>/ai-gateway/mcp-services/system.ai.genie_one_mcp?o=<workspace-id>` (escopo OAuth `ai-gateway`).

## 2. Genie One via MCP

O Genie One expõe `genie_ask`, `genie_poll_response`, `genie_get_query_result` e `genie_cancel_response`. Assim como o Genie Agent MCP, ele é **assíncrono**: `genie_ask` devolve `status: in_progress`, e o cliente consulta `genie_poll_response` até `completed`.

```python
mcp = ag.ServidorMCP(w, f"{host}/ai-gateway/mcp-services/system.ai.genie_one_mcp?o={w.get_workspace_id()}")
estado = mcp.call_tool("genie_ask", {"question": pergunta})["structuredContent"]
while estado["status"] == "in_progress":
    time.sleep(2)
    estado = mcp.call_tool("genie_poll_response", {"conversation_id": estado["conversation_id"],
                                                   "response_id": estado["response_id"]})["structuredContent"]
print(estado["final_answer"], estado["deep_link"], estado["query_items"])
```

Para um follow-up com contexto, passe o mesmo `conversation_id` no próximo `genie_ask`. O Genie One mantém a conversa.

### Execução real

**Pergunta:** *Usando o Genie Agent ACME CRM - Carteira e Relacionamento: qual a penetração de investimento, cartão e seguro por segmento?*

O Genie One escolheu o especialista: a resposta cita o link do Genie Agent (`/genie/rooms/<id>`) e repete a regra das instruções dele sobre a carteira do usuário.

| segmento | clientes | % investimento | % cartão | % seguro |
|---|---|---|---|---|
| Varejo | 12.354 | 14,8 | 35,5 | 20,1 |
| Exclusive | 4.674 | 32,5 | 49,3 | 20,6 |
| Prime | 2.377 | 59,6 | 58,0 | 21,5 |
| Private | 595 | 62,2 | 60,8 | 18,8 |

> *"Os dados respeitam a carteira do usuário logado (row filter por UF no Unity Catalog)..."*, texto que vem das instruções do Genie Agent de Carteira.

**Pergunta genérica:** *Quantos clientes do segmento Prime existem no CRM do ACME Bank?*

O Genie One respondeu corretamente (2.377), mas consultou a tabela `clientes` **diretamente**, sem passar por um Genie Agent. Antes disso, chegou a explorar tabelas de outros schemas.

**Lição:** o roteamento do Genie One é por relevância (título, descrição e conteúdo dos Genie Agents) e não é garantido. A documentação avisa que a precisão cai em workspaces com muitos Genie Agents. Para que o especialista seja usado sempre:

- dê **títulos e descrições** claros e com o vocabulário do negócio a cada Genie Agent;
- compartilhe com cada usuário **só** os Genie Agents do domínio dele;
- use o **Genie Agent MCP** diretamente quando o domínio já é conhecido (seção 3).

## 3. Agente próprio: Genie One + especialistas + modelo (recomendado)

`apps/acme_crm_assistente/acme_agente.py` (classe `Orquestrador`) é usado pelo App (doc 07) e pelo notebook `src/notebooks/demo_genie_one_orquestrador.py`. O LLM recebe cinco tools:

| Tool | Por trás | Observação |
|---|---|---|
| `consultar_genie_carteira` | Genie Agent MCP (Carteira) | Encapsula `query_space` + `poll_response`: o LLM não lida com polling |
| `consultar_genie_campanhas` | Genie Agent MCP (Campanhas) | Idem |
| `consultar_genie_one` | Genie One MCP | Para perguntas amplas que não cabem em um especialista. Desligue com `usar_genie_one=False` para ficar 100% em Brazil South |
| `prever_sucesso_campanha` | UC Functions MCP → `ai_query` → Model Serving | Previsão direta. No App, a mesma função é chamada por SQL (doc 07, limites de escopo) |
| `quem_sou_eu` | UC Functions MCP | Identidade e carteira do usuário. No App, via SQL |

Encapsular cada Genie Agent em **uma** tool (`pergunta → resposta`) é o principal ganho em relação ao doc 05. As descrições das tools definem o domínio de cada especialista, e o polling e o resumo do resultado (texto, SQL e linhas) ficam no código.

### Execução real

**Pergunta:** *Quantos clientes de alta renda ainda não têm investimento e qual a previsão de uma campanha de Investimento CDB por Push App para esse público?*

O LLM dividiu a pergunta entre os dois especialistas:

```text
→ consultar_genie_carteira({"pergunta": "Quantos clientes de alta renda ainda não têm investimento?"})      [20,5 s]
← Há 1.180 clientes de alta renda sem investimento (renda_mensal >= 15.000 e possui_investimento = 0)
   SQL: SELECT COUNT(*) ... FROM ...clientes WHERE renda_mensal >= 15000 AND possui_investimento = 0

→ consultar_genie_campanhas({"pergunta": "Qual a previsão de sucesso de uma campanha de Investimento CDB por Push App
                                          para clientes de alta renda sem investimento?"})                    [55,5 s]
← Público 2.974, taxa prevista 13,23%, 393,5 conversões, histórico 8,71%: "Sucesso provável: acima do histórico"
   SQL: SELECT * FROM ...prever_sucesso_campanha(p_produto => 'Investimento CDB', p_canal => 'Push App', p_renda_min => 15000)
```

> **Clientes de alta renda sem investimento:** 1.180.
> **Investimento CDB por Push App:** público de 2.974, taxa prevista **13,23%**, ~394 conversões, histórico de 8,71%. **Sucesso provável.**
> *Nota: o público da previsão (2.974) é maior porque a função não filtra quem já tem investimento.*

O próprio LLM apontou essa diferença de público. Ela mostra um limite útil para discutir com o cliente: a função de previsão só aceita os filtros que tem como parâmetros. Para prever "alta renda **sem** investimento", acrescente um parâmetro (por exemplo, `p_sem_produto`) à função. Com isso, todos os orquestradores ganham o filtro de uma vez.

## 4. Supervisor Agent com dois especialistas

`src/06_criar_supervisor.py` agora registra as tools `genie_campanhas`, `genie_carteira`, `prever_sucesso_campanha` e `quem_sou_eu`. Execução real:

**Pergunta:** *Quem sou eu? E qual a penetração de investimento no segmento Prime e a previsão de Investimento CDB via WhatsApp para esse segmento?*

```text
CALL quem_sou_eu {}                                   ← {"usuario":"<você>","ufs_carteira":"*","clientes_visiveis":20000}
CALL genie_carteira {"genie_query": "Qual a penetração de investimento no segmento Prime?"}
CALL prever_sucesso_campanha_json {"p_produto": "Investimento CDB", "p_canal": "WhatsApp", "p_segmento": "Prime"}
                                                      ← tamanho 2.377, taxa 14,35%, 341 conversões, histórico 10,13%
```

> Você tem acesso à carteira completa (20.000 clientes). No Prime, a penetração de investimento é **59,6%**. Investimento CDB via WhatsApp para o Prime: taxa prevista **14,35%** (histórico 10,13%), ~341 conversões. **Sucesso provável.**

Resposta em ~80 s. Como no doc 05b, a primeira chamada da função passou os filtros vazios como a *string* `"null"` e falhou; o Supervisor corrigiu sozinho na segunda. O orquestrador próprio evita esse erro removendo valores `null`/vazios antes de chamar a tool.

## 5. Como escolher

- **Para o front do banco:** use o **agente próprio** em um Databricks App, com user authorization. É o que oferece controle de roteamento, identidade ponta a ponta e funciona em Brazil South sem Cross-Geo (sem a tool do Genie One).
- **Para usuários de negócio em ferramentas de IA** (Claude, ChatGPT, Cursor, Slack): use o **Genie One MCP**. Os usuários entram com a conta Databricks e os mesmos Genie Agents e row filters valem para eles.
- **Supervisor Agent:** só para quem já o usa. Para novos projetos, a Databricks recomenda Genie Agents e Genie One.
