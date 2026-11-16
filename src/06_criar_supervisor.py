"""(Opcional) Cria o Supervisor Agent (Agent Bricks) que orquestra:
  - o Genie Agent "ACME CRM - Campanhas" (tool genie_space), e
  - a função prever_sucesso_campanha_json (tool uc_function), que chama o Model Serving.
    Essa tool só é criada se o preview "Managed MCP Servers" estiver habilitado; sem ela,
    o Supervisor pede a previsão ao próprio Genie Agent, que tem a função como SQL function.

ATENÇÃO (Azure Brazil South): o Supervisor Agent usa modelos de fundação
servidos fora da Geo do Brasil, então só funciona com "Cross-Geo processing"
habilitado no workspace. Veja docs/06_disponibilidade_brazil_south.md.

Idempotente: reutiliza o Supervisor e as tools se já existirem.
"""
import sys

from databricks.sdk import WorkspaceClient

catalog, schema, genie_title, name = sys.argv[1:5]
fq = f"{catalog}.{schema}"
w = WorkspaceClient()
API = "/api/2.1/supervisor-agents"


def find_genie_space(title: str) -> str:
    token = None
    while True:
        resp = w.api_client.do("GET", "/api/2.0/genie/spaces", query={"page_size": 100, **({"page_token": token} if token else {})})
        for s in resp.get("spaces", []):
            if s.get("title") == title:
                return s["space_id"]
        token = resp.get("next_page_token")
        if not token:
            raise RuntimeError(f"Genie Agent '{title}' não encontrado; rode a task criar_genie_agent antes.")


space_id = find_genie_space(genie_title)

DESCRICAO = "ACME Bank - orquestra o Genie Agent de CRM e o modelo de sucesso de campanha (Model Serving)."
INSTRUCOES = """Você coordena o time de campanhas de CRM do ACME Bank. Responda em português.
1. Perguntas sobre clientes, perfis, contagens e campanhas passadas: use a tool genie_crm.
2. Previsão ou simulação de sucesso de campanha: identifique produto, canal e filtros do público
   (segmento, uf, faixa de idade, faixa de renda, engajamento digital mínimo).
   - Se a tool prever_sucesso_campanha estiver disponível, chame-a com esses parâmetros.
   - Caso contrário, peça ao genie_crm: "preveja o sucesso de uma campanha de <produto> via <canal> para <público>".
     O Genie Agent usa a função prever_sucesso_campanha, que chama o modelo no Model Serving.
   Se faltarem produto ou canal, pergunte ao usuário.
3. Nunca escreva nem execute código e nunca invente endpoints, URLs ou tokens. Use somente as tools listadas.
4. Sempre apresente: tamanho do público, taxa prevista (%), conversões esperadas, taxa histórica e veredito.
Produtos: Cartão Platinum, Crédito Pessoal, Seguro de Vida, Investimento CDB, Consórcio Auto.
Canais: Email, SMS, Push App, WhatsApp, Gerente."""

existentes = w.api_client.do("GET", API) or []
if isinstance(existentes, dict):
    existentes = existentes.get("supervisor_agents", [])
agente = next((a for a in existentes if a.get("display_name") == name), None)
if agente is None:
    agente = w.api_client.do("POST", API, body={"display_name": name, "description": DESCRICAO, "instructions": INSTRUCOES})
    print(f"Supervisor criado: {agente['name']}")
else:
    agente = w.api_client.do(
        "PATCH", f"/api/2.1/{agente['name']}",
        query={"update_mask": "description,instructions"},
        body={"description": DESCRICAO, "instructions": INSTRUCOES},
    )
    print(f"Supervisor atualizado: {agente['name']}")

parent = agente["name"]  # supervisor-agents/<id>
tools = w.api_client.do("GET", f"/api/2.1/{parent}/tools") or []
if isinstance(tools, dict):
    tools = tools.get("tools", [])
ja_existem = {t["name"].rsplit("/", 1)[-1] for t in tools}

TOOLS = {
    "genie_crm": {
        "tool_type": "genie_space",
        "description": "Genie Agent de CRM do ACME Bank: responde perguntas em linguagem natural sobre clientes, "
                       "perfis, campanhas passadas e taxas históricas, e PREVÊ o sucesso de campanhas usando o "
                       "modelo publicado no Model Serving (função prever_sucesso_campanha).",
        "genie_space": {"id": space_id},
    },
}


def managed_mcp_habilitado() -> bool:
    """A tool uc_function do Supervisor depende do preview 'Managed MCP Servers'."""
    try:
        resp = w.api_client.do("POST", f"/api/2.0/mcp/functions/{catalog}/{schema}/prever_sucesso_campanha_json",
                               body={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    except Exception as e:  # noqa: BLE001
        print(f"Managed MCP indisponível ({str(e)[:160]})")
        return False
    # O servidor MCP responde HTTP 200 mesmo em erro; o erro vem no corpo JSON-RPC.
    if not isinstance(resp, dict) or "error" in resp or not resp.get("result", {}).get("tools"):
        print(f"Managed MCP indisponível ({str(resp)[:200]})")
        return False
    return True


if managed_mcp_habilitado():
    TOOLS["prever_sucesso_campanha"] = {
        "tool_type": "uc_function",
        "description": "Prevê o sucesso de uma campanha chamando o modelo de propensão no Model Serving. "
                       "Parâmetros: p_produto, p_canal e filtros opcionais do público (p_segmento, p_uf, "
                       "p_idade_min, p_idade_max, p_renda_min, p_renda_max, p_engajamento_min). "
                       "Passe apenas os filtros pedidos pelo usuário; omita os demais. Retorna JSON.",
        "uc_function": {"name": f"{fq}.prever_sucesso_campanha_json"},
    }
else:
    print("AVISO: tool uc_function não criada; habilite 'Managed MCP Servers' (Admin > Previews) e rode de novo. "
          "As previsões seguem funcionando via genie_crm.")

for tool_id in ja_existem - set(TOOLS):
    w.api_client.do("DELETE", f"/api/2.1/{parent}/tools/{tool_id}")
    print(f"Tool {tool_id} removida")

for tool_id, spec in TOOLS.items():
    if tool_id in ja_existem:
        print(f"Tool {tool_id} já existe")
        continue
    w.api_client.do("POST", f"/api/2.1/{parent}/tools", query={"tool_id": tool_id}, body=spec)
    print(f"Tool {tool_id} criada")

final = w.api_client.do("GET", f"/api/2.1/{parent}")
print("Endpoint do Supervisor:", final.get("endpoint_name"))
