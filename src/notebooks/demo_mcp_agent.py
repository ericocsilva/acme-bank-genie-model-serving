# Databricks notebook source
# MAGIC %md
# MAGIC # ACME Bank - Agente via MCP: Genie Agent + Model Serving
# MAGIC
# MAGIC Este notebook mostra o padrão **"Genie Agent via MCP"** sem MCP customizado:
# MAGIC
# MAGIC | MCP gerenciado (Databricks) | URL | O que expõe |
# MAGIC |---|---|---|
# MAGIC | Genie Agent | `/api/2.0/mcp/genie/{space_id}` | perguntas em linguagem natural sobre o CRM |
# MAGIC | Funções do Unity Catalog | `/api/2.0/mcp/functions/{catalog}/{schema}/{funcao}` | `prever_sucesso_campanha_json` → `ai_query` → Model Serving |
# MAGIC
# MAGIC Um LLM descobre as tools pelos dois servidores MCP (`tools/list`) e decide quando chamar cada uma.
# MAGIC É o mesmo padrão que o **Supervisor Agent** implementa de forma low-code (doc 05b), e o mesmo que
# MAGIC um front próprio pode usar no lugar de chamar a API REST do Genie com polling.
# MAGIC
# MAGIC Próximos passos: com **vários** Genie Agents especialistas e o Genie One, veja
# MAGIC `demo_genie_one_orquestrador` (doc 08). Com a identidade do usuário a partir de um front, veja o app
# MAGIC `apps/acme_crm_assistente` (doc 07). Todas as chamadas daqui usam o **seu** token: os row filters
# MAGIC de `clientes` valem para você.
# MAGIC
# MAGIC **Pré-requisito:** preview **Managed MCP Servers** habilitado no workspace (Admin → Previews).

# COMMAND ----------

# MAGIC %pip install -q "databricks-sdk>=0.60" "openai>=1.60" requests
# MAGIC %restart_python

# COMMAND ----------

dbutils.widgets.text("catalog", "", "Catálogo")
dbutils.widgets.text("schema", "acme_crm", "Schema")
dbutils.widgets.text("genie_title", "ACME CRM - Campanhas", "Título do Genie Agent")
# Em Azure Brazil South sem Cross-Geo, use um endpoint de provisioned throughput
# ou um external model (ex.: Azure OpenAI em brazilsouth) servido via Unity Gateway.
dbutils.widgets.text("llm_endpoint", "databricks-claude-sonnet-4-5", "Endpoint do LLM orquestrador")

CATALOG = dbutils.widgets.get("catalog")
SCHEMA = dbutils.widgets.get("schema")
GENIE_TITLE = dbutils.widgets.get("genie_title")
LLM_ENDPOINT = dbutils.widgets.get("llm_endpoint")
assert CATALOG and SCHEMA, "Preencha os widgets catalog e schema"

# COMMAND ----------

import json

import requests
from databricks.sdk import WorkspaceClient

w = WorkspaceClient()
host = w.config.host.rstrip("/")

space_id = next(
    s["space_id"]
    for s in w.api_client.do("GET", "/api/2.0/genie/spaces", query={"page_size": 100}).get("spaces", [])
    if s.get("title") == GENIE_TITLE
)

SERVIDORES_MCP = [
    f"{host}/api/2.0/mcp/genie/{space_id}",
    f"{host}/api/2.0/mcp/functions/{CATALOG}/{SCHEMA}/prever_sucesso_campanha_json",
]
print("\n".join(SERVIDORES_MCP))

# COMMAND ----------

# MAGIC %md ## 1. Cliente MCP mínimo (JSON-RPC sobre HTTPS)
# MAGIC
# MAGIC Os servidores MCP gerenciados usam o transporte *streamable HTTP*: cada chamada é um `POST` JSON-RPC
# MAGIC (`tools/list`, `tools/call`) autenticado com o token do usuário (OAuth/PAT) — os mesmos grants do Unity Catalog.
# MAGIC Qualquer cliente MCP funciona (ex.: `databricks-mcp`, LangGraph, OpenAI Agents SDK, Claude, Cursor);
# MAGIC aqui usamos `requests` para deixar o protocolo explícito.

# COMMAND ----------


class ServidorMCP:
    def __init__(self, url: str, timeout: int = 300):
        self.url, self.timeout, self._id = url, timeout, 0

    def _rpc(self, method: str, params: dict | None = None) -> dict:
        self._id += 1
        headers = {**w.config.authenticate(), "Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream"}
        r = requests.post(self.url, headers=headers, timeout=self.timeout,
                          json={"jsonrpc": "2.0", "id": self._id, "method": method, "params": params or {}})
        r.raise_for_status()
        body = r.json() if r.headers.get("content-type", "").startswith("application/json") else \
            json.loads([l for l in r.text.splitlines() if l.startswith("data:")][-1][5:])
        if "error" in body:
            raise RuntimeError(f"{method}: {body['error']}")
        return body["result"]

    def list_tools(self) -> list[dict]:
        return self._rpc("tools/list")["tools"]

    def call_tool(self, name: str, arguments: dict) -> str:
        res = self._rpc("tools/call", {"name": name, "arguments": arguments})
        return "\n".join(c.get("text", "") for c in res.get("content", []))


# COMMAND ----------

# MAGIC %md ## 2. Descoberta das tools (MCP `tools/list`)

# COMMAND ----------

tools_openai, roteamento = [], {}
for url in SERVIDORES_MCP:
    servidor = ServidorMCP(url)
    for t in servidor.list_tools():
        roteamento[t["name"]] = servidor
        tools_openai.append({
            "type": "function",
            "function": {"name": t["name"], "description": (t.get("description") or "")[:1024],
                         "parameters": t.get("inputSchema") or {"type": "object", "properties": {}}},
        })
        print(f"- {t['name']}  ({url.split('/api/2.0/mcp/')[1]})")

# COMMAND ----------

# MAGIC %md ## 3. Loop do agente: o LLM escolhe as tools; o MCP executa

# COMMAND ----------

llm = w.serving_endpoints.get_open_ai_client()

SISTEMA = """Você é o assistente de campanhas de CRM do ACME Bank. Responda em português.
- Use a tool query_space_* (Genie) para perguntas sobre clientes, perfis e campanhas passadas.
  Se ela devolver uma conversa ainda em andamento, use poll_response_* com os IDs recebidos até concluir.
- Para prever o sucesso de uma campanha, use a tool *prever_sucesso_campanha_json (ela chama o modelo no Model Serving).
  Passe apenas os filtros que o usuário pediu; omita os demais.
- Produtos: Cartão Platinum, Crédito Pessoal, Seguro de Vida, Investimento CDB, Consórcio Auto.
- Canais: Email, SMS, Push App, WhatsApp, Gerente.
- No final, resuma: tamanho do público, taxa prevista (%), conversões esperadas, taxa histórica e veredito."""


def conversar(pergunta: str, max_passos: int = 8) -> str:
    mensagens = [{"role": "system", "content": SISTEMA}, {"role": "user", "content": pergunta}]
    for _ in range(max_passos):
        resp = llm.chat.completions.create(model=LLM_ENDPOINT, messages=mensagens, tools=tools_openai)
        msg = resp.choices[0].message
        if not msg.tool_calls:
            return msg.content
        mensagens.append(msg.model_dump(exclude_none=True))
        for call in msg.tool_calls:
            args = json.loads(call.function.arguments or "{}")
            print(f"→ MCP tool: {call.function.name}({json.dumps(args, ensure_ascii=False)})")
            texto = roteamento[call.function.name].call_tool(call.function.name, args)
            print(f"← {texto[:400]}{'...' if len(texto) > 400 else ''}\n")
            mensagens.append({"role": "tool", "tool_call_id": call.id, "content": texto})
    return "Limite de passos atingido."

# COMMAND ----------

print(conversar(
    "Quantos clientes Prime temos em SP e qual a previsão de sucesso de uma campanha de "
    "Investimento CDB via WhatsApp para esse público?"
))

# COMMAND ----------

print(conversar(
    "Compare a previsão de Cartão Platinum por Push App vs. por Email para clientes com renda acima de 15 mil."
))
