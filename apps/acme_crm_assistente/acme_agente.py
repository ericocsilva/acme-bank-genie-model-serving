"""Orquestrador do ACME Bank: Genie One (MCP) -> Genie Agents especializados (MCP) -> Model Serving.

Tudo aqui recebe um `WorkspaceClient` JÁ autenticado como o usuário final.
No Databricks App ele é montado com o token de `x-forwarded-access-token`
(user authorization / on-behalf-of-user); no notebook, com o token de quem
executa. Nenhuma chamada usa credencial de service principal, então:

  usuário -> App -> LLM (Model Serving)            : identidade do usuário
                 -> Genie One MCP (Unity Gateway)  : identidade do usuário
                 -> Genie Agent MCP (especialistas): identidade do usuário -> SQL com row filter
                 -> UC Functions MCP               : identidade do usuário -> ai_query -> Model Serving

Usa um cliente JSON-RPC mínimo (requests) no lugar do SDK `mcp`, porque as
respostas do Genie são assíncronas e o cliente precisa de timeouts longos.
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from typing import Callable

import requests
from databricks.sdk import WorkspaceClient

PRODUTOS = "Cartão Platinum, Crédito Pessoal, Seguro de Vida, Investimento CDB, Consórcio Auto"
CANAIS = "Email, SMS, Push App, WhatsApp, Gerente"


# --------------------------------------------------------------------------- MCP
class ServidorMCP:
    """Cliente MCP mínimo (streamable HTTP): initialize, tools/list e tools/call."""

    def __init__(self, w: WorkspaceClient, url: str, timeout: int = 300):
        self.w, self.url, self.timeout, self._id, self._sessao = w, url, timeout, 0, None

    def _post(self, payload: dict) -> requests.Response:
        headers = {**self.w.config.authenticate(), "Content-Type": "application/json",
                   "Accept": "application/json, text/event-stream"}
        if self._sessao:
            headers["Mcp-Session-Id"] = self._sessao
        r = requests.post(self.url, headers=headers, json=payload, timeout=self.timeout)
        if r.status_code >= 400:
            raise RuntimeError(f"MCP HTTP {r.status_code} em {self.url.split('?')[0]}: {r.text[:300]}")
        return r

    def _rpc(self, method: str, params: dict | None = None) -> dict:
        if self._sessao is None and method != "initialize":
            self._inicializar()
        self._id += 1
        r = self._post({"jsonrpc": "2.0", "id": self._id, "method": method, "params": params or {}})
        if r.headers.get("content-type", "").startswith("application/json"):
            body = r.json()
        else:  # text/event-stream: a última linha "data:" traz a resposta
            body = json.loads([l for l in r.text.splitlines() if l.startswith("data:")][-1][5:])
        # Os servidores MCP gerenciados respondem HTTP 200 mesmo em erro: o erro vem no corpo.
        if "error" in body:
            raise RuntimeError(f"MCP {method}: {body['error']}")
        return body["result"]

    def _inicializar(self):
        self._sessao = ""
        self._id += 1
        r = self._post({"jsonrpc": "2.0", "id": self._id, "method": "initialize", "params": {
            "protocolVersion": "2025-06-18", "capabilities": {},
            "clientInfo": {"name": "acme-crm-assistente", "version": "1.0"}}})
        self._sessao = r.headers.get("mcp-session-id", "")
        try:
            self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})
        except RuntimeError:
            pass  # alguns servidores não exigem a notificação

    def list_tools(self) -> list[dict]:
        return self._rpc("tools/list")["tools"]

    def call_tool(self, name: str, arguments: dict) -> dict:
        res = self._rpc("tools/call", {"name": name, "arguments": arguments})
        if res.get("isError"):
            raise RuntimeError(f"tool {name}: {texto(res)[:400]}")
        return res


def texto(res: dict) -> str:
    return "\n".join(c.get("text", "") for c in res.get("content", []) if c.get("type") == "text")


# --------------------------------------------------------------------------- recursos
def host(w: WorkspaceClient) -> str:
    return w.config.host.rstrip("/")


def achar_genie(w: WorkspaceClient, titulo: str) -> str:
    token = None
    while True:
        q = {"page_size": 100, **({"page_token": token} if token else {})}
        resp = w.api_client.do("GET", "/api/2.0/genie/spaces", query=q)
        for s in resp.get("spaces", []):
            if s.get("title") == titulo:
                return s["space_id"]
        token = resp.get("next_page_token")
        if not token:
            raise RuntimeError(f"Genie Agent '{titulo}' não encontrado ou sem permissão CAN RUN para este usuário.")


def url_genie_one(w: WorkspaceClient) -> str:
    return f"{host(w)}/ai-gateway/mcp-services/system.ai.genie_one_mcp?o={w.get_workspace_id()}"


# --------------------------------------------------------------------------- Genie
def perguntar_genie_one(w: WorkspaceClient, pergunta: str, conversation_id: str | None = None,
                        timeout_s: int = 300) -> dict:
    """Genie One MCP: pergunta ampla; o Genie One escolhe o Genie Agent certo e responde."""
    mcp = ServidorMCP(w, url_genie_one(w))
    args = {"question": pergunta, **({"conversation_id": conversation_id} if conversation_id else {})}
    estado = mcp.call_tool("genie_ask", args).get("structuredContent") or {}
    inicio = time.time()
    while estado.get("status") == "in_progress" and time.time() - inicio < timeout_s:
        time.sleep(2)
        res = mcp.call_tool("genie_poll_response", {"conversation_id": estado["conversation_id"],
                                                    "response_id": estado["response_id"]})
        estado = {**estado, **(res.get("structuredContent") or {}), "_texto": texto(res)}
    return estado


def perguntar_genie_agent(w: WorkspaceClient, space_id: str, pergunta: str, timeout_s: int = 300) -> dict:
    """Genie Agent MCP (um especialista): query_space + poll_response até concluir."""
    mcp = ServidorMCP(w, f"{host(w)}/api/2.0/mcp/genie/{space_id}")
    nomes = {t["name"] for t in mcp.list_tools()}
    query = next(n for n in nomes if n.startswith("query_space"))
    poll = next(n for n in nomes if n.startswith("poll_response"))
    resp = json.loads(texto(mcp.call_tool(query, {"query": pergunta})) or "{}")
    inicio = time.time()
    while resp.get("status") not in ("COMPLETED", "FAILED", "CANCELLED", "QUERY_RESULT_EXPIRED") \
            and time.time() - inicio < timeout_s:
        time.sleep(2)
        resp = json.loads(texto(mcp.call_tool(poll, {"conversation_id": resp["conversationId"],
                                                     "message_id": resp["messageId"]})) or "{}")
    return resp


def resumir_genie_agent(resp: dict) -> str:
    """Reduz a resposta do Genie Agent ao que o LLM precisa: texto, SQL e linhas."""
    partes = [f"status: {resp.get('status')}"]
    conteudo = resp.get("content") if isinstance(resp.get("content"), dict) else resp
    partes += [t if isinstance(t, str) else json.dumps(t, ensure_ascii=False) for t in conteudo.get("textAttachments", []) if t]
    for q in conteudo.get("queryAttachments", []):
        if q.get("description"):
            partes.append(q["description"])
        if q.get("query"):
            partes.append(f"SQL: {q['query']}")
        stmt = q.get("statement_response") or {}
        cols = [c.get("name") for c in (stmt.get("manifest", {}).get("schema", {}).get("columns") or [])]
        linhas = (stmt.get("result") or {}).get("data_array") or []
        if cols:
            partes.append("colunas: " + ", ".join(cols))
            for l in linhas[:30]:
                # data_array vem como {"values": [{"string_value": ...}]} ou como lista simples
                valores = [next(iter(v.values()), None) if isinstance(v, dict) else v
                           for v in (l.get("values", []) if isinstance(l, dict) else l)]
                partes.append(" | ".join(map(str, valores)))
    return "\n".join(partes)[:6000]


# --------------------------------------------------------------------------- funções UC via SQL
DESC_PREVER = ("Prevê o sucesso de uma campanha chamando o modelo de propensão no Model Serving (ai_query). "
               "Obrigatórios: p_produto e p_canal. Filtros opcionais do público: passe só os pedidos pelo usuário. Retorna JSON.")
DESC_QUEM_SOU_EU = ("Retorna JSON com o usuário que está perguntando (current_user no Unity Catalog), "
                    "as UFs da carteira dele e quantos clientes ele pode ver. Sem parâmetros.")
_TIPOS = {"p_idade_min": "INT", "p_idade_max": "INT", "p_renda_min": "DOUBLE", "p_renda_max": "DOUBLE", "p_engajamento_min": "DOUBLE"}
PARAMS_PREVER = {
    "type": "object",
    "properties": {
        "p_produto": {"type": "string", "description": f"Produto: {PRODUTOS}."},
        "p_canal": {"type": "string", "description": f"Canal: {CANAIS}."},
        "p_segmento": {"type": "string", "description": "Varejo, Exclusive, Prime ou Private."},
        "p_uf": {"type": "string", "description": "UF, ex.: SP."},
        "p_idade_min": {"type": "integer"}, "p_idade_max": {"type": "integer"},
        "p_renda_min": {"type": "number", "description": "Renda mensal mínima em BRL."},
        "p_renda_max": {"type": "number"},
        "p_engajamento_min": {"type": "number", "description": "Engajamento digital mínimo (0 a 100)."},
    },
    "required": ["p_produto", "p_canal"],
}


def chamar_funcao_sql(w: WorkspaceClient, warehouse_id: str, funcao: str, args: dict) -> str:
    """Chama uma função escalar do UC pela Statement Execution API, com parâmetros nomeados (sem SQL injection)."""
    args = {k: v for k, v in args.items() if k in PARAMS_PREVER["properties"] and v not in (None, "", "null")}
    chamada = ", ".join(f"{k} => :{k}" for k in args)
    params = [{"name": k, "value": str(v), "type": _TIPOS.get(k, "STRING")} for k, v in args.items()]
    r = w.api_client.do("POST", "/api/2.0/sql/statements", body={
        "statement": f"SELECT {funcao}({chamada}) AS resultado", "warehouse_id": warehouse_id,
        "parameters": params, "wait_timeout": "50s", "on_wait_timeout": "CONTINUE"})
    while r["status"]["state"] in ("PENDING", "RUNNING"):
        time.sleep(2)
        r = w.api_client.do("GET", f"/api/2.0/sql/statements/{r['statement_id']}")
    if r["status"]["state"] != "SUCCEEDED":
        raise RuntimeError(f"SQL {r['status']['state']}: {r['status'].get('error', {}).get('message', '')[:400]}")
    return r["result"]["data_array"][0][0]


# --------------------------------------------------------------------------- orquestrador
@dataclass
class Passo:
    tool: str
    argumentos: dict
    resultado: str = ""
    segundos: float = 0.0
    erro: bool = False


@dataclass
class Orquestrador:
    """LLM (Model Serving) + tools MCP, todos com o token do usuário final."""

    w: WorkspaceClient
    catalog: str
    schema: str
    genie_campanhas: str
    genie_carteira: str
    llm_endpoint: str
    usar_genie_one: bool = True
    ao_passo: Callable[[Passo], None] | None = None
    warehouse_id: str | None = None  # definido = funções via SQL (App); vazio = via UC Functions MCP
    passos: list[Passo] = field(default_factory=list)

    def __post_init__(self):
        self.space_campanhas = achar_genie(self.w, self.genie_campanhas)
        self.space_carteira = achar_genie(self.w, self.genie_carteira)
        self.tools, self.executores = [], {}
        pergunta = {"type": "object", "properties": {"pergunta": {"type": "string", "description": "Pergunta em linguagem natural, em português."}}, "required": ["pergunta"]}
        self._registrar("consultar_genie_carteira", "Especialista em CARTEIRA E RELACIONAMENTO (Genie Agent): perfil e contagem de clientes, penetração de cartão/investimento/seguro, engajamento digital e oportunidades de cross-sell.", pergunta,
                        lambda a: resumir_genie_agent(perguntar_genie_agent(self.w, self.space_carteira, a["pergunta"])))
        self._registrar("consultar_genie_campanhas", "Especialista em CAMPANHAS (Genie Agent): campanhas passadas, taxas históricas, e previsão de sucesso/lista de melhores alvos com o modelo do Model Serving.", pergunta,
                        lambda a: resumir_genie_agent(perguntar_genie_agent(self.w, self.space_campanhas, a["pergunta"])))
        if self.usar_genie_one:
            self._registrar("consultar_genie_one", "Genie One: perguntas amplas ou exploratórias que não se encaixam em um único especialista, ou para descobrir onde estão os dados. O Genie One escolhe sozinho o Genie Agent mais adequado.", pergunta,
                            lambda a: self._genie_one(a["pergunta"]))
        if self.warehouse_id:
            # Databricks Apps: o escopo unity-catalog (exigido pelo UC Functions MCP) não é aceito
            # em user_api_scopes. As mesmas funções são chamadas por SQL (escopo sql), ainda como o usuário.
            for nome, desc, params in (("prever_sucesso_campanha", DESC_PREVER, PARAMS_PREVER),
                                       ("quem_sou_eu", DESC_QUEM_SOU_EU, {"type": "object", "properties": {}})):
                fn = "prever_sucesso_campanha_json" if nome.startswith("prever") else nome
                self._registrar(nome, desc, params,
                                lambda a, fn=fn: chamar_funcao_sql(self.w, self.warehouse_id, f"{self.catalog}.{self.schema}.{fn}", a))
            return
        base = f"{host(self.w)}/api/2.0/mcp/functions/{self.catalog}/{self.schema}"
        for nome in ("prever_sucesso_campanha_json", "quem_sou_eu"):
            mcp = ServidorMCP(self.w, f"{base}/{nome}")
            t = mcp.list_tools()[0]
            amigavel = "prever_sucesso_campanha" if nome.startswith("prever") else "quem_sou_eu"
            self._registrar(amigavel, (t.get("description") or "")[:1000], t.get("inputSchema") or {"type": "object", "properties": {}},
                            lambda a, m=mcp, n=t["name"]: texto(m.call_tool(n, {k: v for k, v in a.items() if v not in (None, "", "null")})))

    def _registrar(self, nome, descricao, parametros, executor):
        self.tools.append({"type": "function", "function": {"name": nome, "description": descricao, "parameters": parametros}})
        self.executores[nome] = executor

    def _genie_one(self, pergunta: str) -> str:
        e = perguntar_genie_one(self.w, pergunta)
        return json.dumps({k: e.get(k) for k in ("status", "final_answer", "deep_link", "query_items") if e.get(k)} or e, ensure_ascii=False)[:6000]

    @property
    def sistema(self) -> str:
        return f"""Você é o assistente de CRM do ACME Bank. Responda em português, de forma objetiva.
Você não acessa dados diretamente: delegue a especialistas e funções, que rodam com a identidade do usuário.
- consultar_genie_carteira: perfil da carteira, contagens, penetração de produtos, engajamento, cross-sell.
- consultar_genie_campanhas: campanhas passadas, taxas históricas, previsão de campanhas e melhores alvos.
- prever_sucesso_campanha: previsão direta no modelo (Model Serving). Passe só os filtros pedidos; omita os demais.
- quem_sou_eu: identidade e carteira do usuário. Use quando ele perguntar quem é ou quando um público vier menor que o esperado.
{"- consultar_genie_one: perguntas amplas que não cabem em um especialista; o Genie One escolhe o Genie Agent." if self.usar_genie_one else ""}
Divida perguntas compostas e chame os especialistas em sequência. Os dados respeitam a carteira do usuário (row filter por UF).
Nunca escreva código nem invente números. Produtos: {PRODUTOS}. Canais: {CANAIS}.
Em previsões, apresente: tamanho do público, taxa prevista (%), conversões esperadas, taxa histórica e veredito."""

    def _llm(self, mensagens: list[dict]) -> dict:
        return self.w.api_client.do("POST", f"/serving-endpoints/{self.llm_endpoint}/invocations",
                                    body={"messages": mensagens, "tools": self.tools, "max_tokens": 2000})

    def conversar(self, pergunta: str, max_passos: int = 8) -> str:
        mensagens = [{"role": "system", "content": self.sistema}, {"role": "user", "content": pergunta}]
        for _ in range(max_passos):
            msg = self._llm(mensagens)["choices"][0]["message"]
            chamadas = msg.get("tool_calls") or []
            if not chamadas:
                return msg.get("content") or ""
            mensagens.append({k: v for k, v in msg.items() if v is not None})
            for c in chamadas:
                nome, args = c["function"]["name"], json.loads(c["function"].get("arguments") or "{}")
                passo, inicio = Passo(nome, args), time.time()
                try:
                    passo.resultado = self.executores[nome](args)
                except Exception as e:  # noqa: BLE001 - o LLM recebe o erro e decide o que fazer
                    passo.resultado, passo.erro = f"ERRO: {e}", True
                passo.segundos = round(time.time() - inicio, 1)
                self.passos.append(passo)
                if self.ao_passo:
                    self.ao_passo(passo)
                mensagens.append({"role": "tool", "tool_call_id": c["id"], "content": passo.resultado})
        return "Limite de passos atingido."


# --------------------------------------------------------------------------- Supervisor
def achar_supervisor(w: WorkspaceClient, nome: str) -> str:
    # 1) Pela tag acme_supervisor (aplicada por 06_criar_supervisor.py): só exige o escopo model-serving.
    for e in w.api_client.do("GET", "/api/2.0/serving-endpoints").get("endpoints", []):
        if any(t.get("key") == "acme_supervisor" and t.get("value") == nome for t in e.get("tags") or []):
            return e["name"]
    # 2) Pela API do Supervisor (exige o escopo supervisor-agents; funciona no notebook/CLI).
    agentes = w.api_client.do("GET", "/api/2.1/supervisor-agents") or []
    if isinstance(agentes, dict):
        agentes = agentes.get("supervisor_agents", [])
    for a in agentes:
        if a.get("display_name") == nome:
            return a.get("endpoint_name") or w.api_client.do("GET", f"/api/2.1/{a['name']}")["endpoint_name"]
    raise RuntimeError(f"Supervisor '{nome}' não encontrado.")


def perguntar_supervisor(w: WorkspaceClient, endpoint: str, pergunta: str) -> tuple[str, list[Passo]]:
    """O Supervisor chama os Genie Agents e as funções com a identidade de quem invoca o endpoint."""
    # Chamada síncrona longa (o Supervisor espera os Genie Agents): timeout HTTP generoso.
    http = requests.post(f"{host(w)}/serving-endpoints/{endpoint}/invocations", timeout=600,
                         headers={**w.config.authenticate(), "Content-Type": "application/json"},
                         json={"input": [{"role": "user", "content": pergunta}]})
    if http.status_code >= 400:
        raise RuntimeError(f"Supervisor HTTP {http.status_code}: {http.text[:500]}")
    r = http.json()
    passos, resposta = [], []
    for item in r.get("output", []):
        if item.get("type") == "function_call":
            passos.append(Passo(item.get("name", "?"), json.loads(item.get("arguments") or "{}")))
        elif item.get("type") == "function_call_output" and passos:
            passos[-1].resultado = str(item.get("output", ""))[:3000]
        elif item.get("type") == "message":
            resposta += [c.get("text", "") for c in item.get("content", []) if c.get("type") == "output_text"]
    return (resposta[-1] if resposta else json.dumps(r)[:2000]), passos
