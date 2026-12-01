# Databricks notebook source
# MAGIC %md
# MAGIC # ACME Bank - Genie One via MCP chamando Genie Agents especializados
# MAGIC
# MAGIC Este notebook mostra, passo a passo, o padrão **orquestrador → especialistas**:
# MAGIC
# MAGIC | Camada | Como é chamada | Papel |
# MAGIC |---|---|---|
# MAGIC | **Genie One** | MCP `system.ai.genie_one_mcp` (Unity Gateway) | Porta de entrada ampla: entende a pergunta e **escolhe sozinho** o Genie Agent mais adequado |
# MAGIC | **Genie Agent Campanhas** | MCP `/api/2.0/mcp/genie/{id}` | Especialista: campanhas e previsão com o modelo do Model Serving |
# MAGIC | **Genie Agent Carteira** | MCP `/api/2.0/mcp/genie/{id}` | Especialista: carteira, penetração de produtos, cross-sell |
# MAGIC | **Funções UC** | MCP `/api/2.0/mcp/functions/...` | `prever_sucesso_campanha_json` (Model Serving) e `quem_sou_eu` (identidade) |
# MAGIC
# MAGIC Todas as chamadas usam **o seu token**. O mesmo código roda no Databricks App
# MAGIC (`apps/acme_crm_assistente`), onde o token vem de `x-forwarded-access-token` (doc 07).
# MAGIC
# MAGIC **Pré-requisitos:** preview **Managed MCP Servers**; `EXECUTE` em `system.ai.genie_one_mcp`;
# MAGIC em Azure Brazil South, **Cross-Geo** para o Genie One (doc 06). Sem Cross-Geo, pule a seção 1 e use
# MAGIC `usar_genie_one=False` na seção 3: o orquestrador continua chamando os Genie Agents (nativos na região).

# COMMAND ----------

# MAGIC %pip install -q "databricks-sdk>=0.60" requests
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("catalog", "", "Catálogo")
dbutils.widgets.text("schema", "acme_crm", "Schema")
dbutils.widgets.text("genie_campanhas", "ACME CRM - Campanhas", "Genie Agent Campanhas")
dbutils.widgets.text("genie_carteira", "ACME CRM - Carteira e Relacionamento", "Genie Agent Carteira")
dbutils.widgets.text("llm_endpoint", "databricks-claude-sonnet-4-5", "Endpoint do LLM orquestrador")

CATALOG = dbutils.widgets.get("catalog")
SCHEMA = dbutils.widgets.get("schema")
assert CATALOG and SCHEMA, "Preencha os widgets catalog e schema"

# COMMAND ----------

import json
import os
import sys

from databricks.sdk import WorkspaceClient

# Reaproveita o módulo do app: o mesmo código roda no notebook e no Databricks App.
sys.path.append(os.path.abspath("../../apps/acme_crm_assistente"))
import acme_agente as ag  # noqa: E402

w = WorkspaceClient()
print("Executando como:", w.current_user.me().user_name)
print("Genie One MCP :", ag.url_genie_one(w))

# COMMAND ----------

# MAGIC %md ## 0. Quem sou eu para o Unity Catalog?
# MAGIC `quem_sou_eu()` roda `current_user()` **dentro** do Unity Catalog. Se a resposta for o seu usuário,
# MAGIC a identidade chegou até os dados. Com um usuário restrito (doc 07), `clientes_visiveis` cai.

# COMMAND ----------

mcp_id = ag.ServidorMCP(w, f"{ag.host(w)}/api/2.0/mcp/functions/{CATALOG}/{SCHEMA}/quem_sou_eu")
print(ag.texto(mcp_id.call_tool(mcp_id.list_tools()[0]["name"], {})))

# COMMAND ----------

# MAGIC %md ## 1. Genie One via MCP: ele escolhe o Genie Agent
# MAGIC `genie_ask` inicia a resposta e `genie_poll_response` acompanha até concluir.
# MAGIC Observe em `query_items` o SQL que o Genie One executou e em `deep_link` o link para a conversa no Genie One.

# COMMAND ----------

def mostrar_genie_one(pergunta: str, conversation_id: str | None = None) -> dict:
    e = ag.perguntar_genie_one(w, pergunta, conversation_id)
    print("status:", e.get("status"))
    print("deep_link:", e.get("deep_link"))
    for q in e.get("query_items") or []:
        print("SQL:", q.get("sql", "")[:400])
    print("\n", e.get("final_answer") or e.get("_texto", "")[:3000])
    return e


r1 = mostrar_genie_one("Qual a penetração de investimento, cartão e seguro por segmento na carteira do ACME Bank?")

# COMMAND ----------

# Follow-up na MESMA conversa: o Genie One mantém o contexto (conversation_id).
r2 = mostrar_genie_one("E qual a previsão de sucesso de uma campanha de Investimento CDB via WhatsApp para o segmento Prime?",
                       r1.get("conversation_id"))

# COMMAND ----------

# MAGIC %md ## 2. Chamando um especialista diretamente (Genie Agent MCP)
# MAGIC Quando o orquestrador **já sabe** qual domínio responde, ele chama o Genie Agent direto:
# MAGIC resposta mais previsível, com as instruções, exemplos e SQL functions daquele especialista.

# COMMAND ----------

space_carteira = ag.achar_genie(w, dbutils.widgets.get("genie_carteira"))
print(ag.resumir_genie_agent(ag.perguntar_genie_agent(w, space_carteira, "Quantos clientes de alta renda ainda não têm investimento, por UF?")))

# COMMAND ----------

# MAGIC %md ## 3. Orquestrador: LLM decide entre Genie One, especialistas e o modelo
# MAGIC O LLM recebe 5 tools. As duas de Genie Agent encapsulam `query_space` + `poll_response`, então o
# MAGIC LLM não precisa lidar com o polling.

# COMMAND ----------

orq = ag.Orquestrador(
    w, CATALOG, SCHEMA,
    dbutils.widgets.get("genie_campanhas"), dbutils.widgets.get("genie_carteira"),
    dbutils.widgets.get("llm_endpoint"),
    usar_genie_one=True,  # False = 100% Brazil South sem Cross-Geo (sem Genie One)
    ao_passo=lambda p: print(f"→ {p.tool}({json.dumps(p.argumentos, ensure_ascii=False)})  [{p.segundos}s]\n← {p.resultado[:300]}\n"),
)
print([t["function"]["name"] for t in orq.tools])

# COMMAND ----------

print(orq.conversar(
    "Quantos clientes de alta renda ainda não têm investimento e qual a previsão de uma campanha de "
    "Investimento CDB por Push App para esse público?"
))

# COMMAND ----------

orq.passos.clear()
print(orq.conversar("Quem sou eu, qual a minha carteira e quantos clientes Prime eu tenho por UF?"))
