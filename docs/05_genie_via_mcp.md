# 05 - Caminho B: Genie Agent via MCP gerenciado (sem MCP customizado)

**Problema:** o front próprio chama o Genie Agent por API REST e depois chama o endpoint do modelo com SP + Key Vault e polling. Criar um MCP customizado não é permitido no ambiente.

**Solução:** usar os **servidores MCP gerenciados pela Databricks**. Eles já existem no workspace, não exigem deploy de servidor e respeitam os grants do Unity Catalog:

| Servidor MCP | URL | Tools expostas |
|---|---|---|
| Genie Agent | `https://<workspace>/api/2.0/mcp/genie/<space_id>` | `query_space_<id>`, `poll_response_<id>` |
| Função UC | `https://<workspace>/api/2.0/mcp/functions/<catalog>/<schema>/prever_sucesso_campanha_json` | `<catalog>__<schema>__prever_sucesso_campanha_json` |

Qualquer agente compatível com MCP descobre essas tools com `tools/list` e as chama com `tools/call`. Isso vale para um agente LangGraph, o OpenAI Agents SDK, um agente publicado no Model Serving, o próprio front do banco ou ferramentas como Claude e Cursor.

> **Próximo passo:** este doc usa **um** Genie Agent. Para uma porta de entrada que escolhe entre Genie Agents especializados (Genie One via MCP ou orquestrador próprio), veja o [doc 08](08_genie_one_e_agentes_especializados.md). Para passar a identidade do usuário a partir de um front, veja o [doc 07](07_identidade_ponta_a_ponta.md).
>
> Não confunda os endpoints: `/api/2.0/mcp/genie/<space_id>` (um Genie Agent, usado aqui) continua em Public Preview. O endpoint beta **sem** ID, `/api/2.0/mcp/genie`, era o do Genie One e foi desativado em 30/11/2026. O Genie One agora fica em `system.ai.genie_one_mcp` (Unity Gateway).

## 1. Pré-requisitos

- Workspace admin: **Settings → Previews → Managed MCP Servers = On**. Sem isso, as chamadas devolvem `NOT_FOUND: Databricks managed MCP servers are not enabled`.
- O usuário ou service principal precisa de **CAN RUN** no Genie Agent, `EXECUTE` na função e **CAN QUERY** no endpoint do modelo.
- Um LLM para orquestrar. Em Brazil South sem Cross-Geo, use **provisioned throughput** ou um **external model** na região (ver doc 06).

## 2. Executando o notebook

1. Abra `src/notebooks/demo_mcp_agent.py`. Ele é sincronizado pelo bundle em `/Workspace/Users/<você>/.bundle/acme-bank-genie-model-serving/dev/files/src/notebooks/`.
2. Conecte em **serverless** e preencha os widgets:
   - `catalog` e `schema`: no target `dev`, o schema é `dev_<usuario>_acme_crm`.
   - `llm_endpoint`: o LLM orquestrador.
3. Execute todas as células.

O notebook implementa um cliente MCP mínimo, de cerca de 20 linhas, com JSON-RPC sobre HTTPS. O protocolo fica explícito:

```python
POST https://<workspace>/api/2.0/mcp/functions/<catalog>/<schema>/prever_sucesso_campanha_json
Authorization: Bearer <token OAuth do usuário>
{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
 "params": {"name": "<catalog>__<schema>__prever_sucesso_campanha_json",
            "arguments": {"p_produto": "Investimento CDB", "p_canal": "WhatsApp", "p_segmento": "Prime", "p_uf": "SP"}}}
```

## 3. Execução real

**Pergunta:** *Quantos clientes Prime temos em SP e qual a previsão de sucesso de uma campanha de Investimento CDB via WhatsApp para esse público?*

O LLM chamou as duas tools. Enquanto o Genie processava, ele chamou o modelo e depois buscou o resultado do Genie com `poll_response`:

```text
→ MCP tool: query_space_<id>({"query": "Quantos clientes Prime temos em SP?"})
← {"status": "ASKING_AI", "conversationId": "...", "messageId": "...",
   "textAttachments": ["Query is still processing. Use the poll_response_<id> tool ..."]}

→ MCP tool: <catalog>__<schema>__prever_sucesso_campanha_json({"p_produto": "Investimento CDB", "p_canal": "WhatsApp", "p_segmento": "Prime", "p_uf": "SP"})
← {"columns":["output"],"rows":[["{\"tamanho_publico\":711,\"taxa_conversao_prevista\":0.1402,\"conversoes_esperadas\":99.7,
                                   \"taxa_conversao_historica\":0.1013,\"previsao\":\"Sucesso provável: acima do histórico\"}"]]}

→ MCP tool: poll_response_<id>({"conversation_id": "...", "message_id": "..."})
← {"queryAttachments":[{"query":"SELECT COUNT(*) AS qtd_clientes_prime_sp FROM ...clientes WHERE segmento = 'Prime' AND uf = 'SP'", ...}]}
```

> **Clientes Prime em SP:** 711.
> **Investimento CDB via WhatsApp:** taxa prevista **14,02%**, ~**100** conversões, histórico de 10,13%. **Sucesso provável**: 38% acima do histórico.

**Pergunta:** *Compare a previsão de Cartão Platinum por Push App vs. por Email para clientes com renda acima de 15 mil.*

O agente chamou a função duas vezes (`p_renda_min: 15000`):

| Canal | Público | Taxa prevista | Conversões esperadas | Histórico | Veredito |
|---|---|---|---|---|---|
| Push App | 2.974 | 11,34% | ~337 | 7,21% | Sucesso provável |
| Email | 2.974 | 7,12% | ~212 | 4,48% | Sucesso provável |

Recomendação gerada: **priorizar Push App**, com cerca de 59% mais conversões previstas.

## 4. Como isso se compara ao fluxo atual

| | Fluxo atual (front + API + endpoint) | Genie via MCP |
|---|---|---|
| Chamada ao modelo | Front chama o endpoint com SP + Key Vault | Função UC chamada pelo agente, com o token do usuário |
| Espera | Polling de ~3 min no front | `poll_response` do Genie; o modelo responde em segundos |
| Governança | Credencial do SP no front | Grants do Unity Catalog por usuário |
| MCP customizado | Necessário para o Supervisor | **Não**: só servidores gerenciados |

## 5. Observações

- **Genie MCP é assíncrono:** `query_space` pode voltar com `status: ASKING_AI`. O cliente ou o LLM deve chamar `poll_response` com `conversation_id` e `message_id` até concluir. Use timeouts HTTP generosos (o notebook usa 300 s).
- **Sem histórico de conversa:** o Genie Agent MCP não mantém o contexto entre chamadas. Para follow-ups com contexto, use a Conversation API (doc 04), o Genie One MCP (`conversation_id`, doc 08) ou o Supervisor (doc 05b).
- **Formato da resposta:** o resultado do `poll_response` vem em `content.queryAttachments[]`, com `query` e `statement_response`. As linhas vêm como `{"values": [{"string_value": ...}]}`. Veja `resumir_genie_agent` em `apps/acme_crm_assistente/acme_agente.py`.
- **Funções escalares** (`prever_sucesso_campanha_json`) dão respostas mais simples de interpretar pelo LLM do que *table-valued functions*.
- **Governança:** estes endpoints MCP de workspace **não passam pelo Unity Gateway** (sem tracing, grants ou policies de MCP). Os controles são as permissões dos recursos subjacentes.
