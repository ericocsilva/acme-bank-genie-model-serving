"""(Opcional) Cria o Supervisor Agent (Agent Bricks) que orquestra dois Genie Agents
especializados e as funções do Unity Catalog:
  - genie_campanhas (genie_space): campanhas + previsão com o modelo no Model Serving.
  - genie_carteira  (genie_space): carteira, penetração de produtos e cross-sell.
  - prever_sucesso_campanha (uc_function): prever_sucesso_campanha_json -> ai_query -> Model Serving.
  - quem_sou_eu (uc_function): identidade propagada (on-behalf-of-user) até o Unity Catalog.
    As tools uc_function só são criadas se o preview "Managed MCP Servers" estiver habilitado;
    sem elas, o Supervisor pede a previsão ao genie_campanhas, que tem a função como SQL function.

Identidade: o Supervisor chama cada sub-agente e cada função com a identidade de quem
pergunta. O usuário final precisa de acesso a cada sub-agente (CAN RUN nos Genie Agents,
EXECUTE nas funções) e os row filters do Unity Catalog valem por usuário (doc 07).

ATENÇÃO (Azure Brazil South): o Supervisor Agent usa modelos de fundação
servidos fora da Geo do Brasil, então só funciona com "Cross-Geo processing"
habilitado no workspace. Veja docs/06_disponibilidade_brazil_south.md.

Idempotente: reutiliza o Supervisor e as tools se já existirem.
"""
import sys

from databricks.sdk import WorkspaceClient

catalog, schema, genie_title, genie_title_carteira, name = sys.argv[1:6]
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
space_id_carteira = find_genie_space(genie_title_carteira)

DESCRICAO = "ACME Bank - orquestra os Genie Agents de Campanhas e de Carteira e o modelo de sucesso de campanha (Model Serving)."
INSTRUCOES = """Você coordena o time de campanhas de CRM do ACME Bank. Responda em português.
Você tem dois especialistas (Genie Agents). Divida a pergunta e mande cada parte ao especialista certo:
1. genie_carteira: perfil da carteira, contagens de clientes, penetração de produtos (cartão, investimento,
   seguro), engajamento digital e oportunidades de cross-sell.
2. genie_campanhas: campanhas passadas, taxas históricas e PREVISÃO de sucesso de campanhas.
3. Previsão ou simulação de sucesso de campanha: identifique produto, canal e filtros do público
   (segmento, uf, faixa de idade, faixa de renda, engajamento digital mínimo).
   - Se a tool prever_sucesso_campanha estiver disponível, chame-a com esses parâmetros.
   - Caso contrário, peça ao genie_campanhas: "preveja o sucesso de uma campanha de <produto> via <canal> para <público>".
   Se faltarem produto ou canal, pergunte ao usuário.
4. "Quem sou eu", "qual a minha carteira" ou resultados menores que o esperado: use quem_sou_eu (se disponível)
   ou pergunte ao genie_carteira "quem sou eu e qual a minha carteira?". Os dados respeitam a carteira de quem
   pergunta; explique isso quando o público vier reduzido.
5. Nunca escreva nem execute código e nunca invente endpoints, URLs ou tokens. Use somente as tools listadas.
6. Em previsões, sempre apresente: tamanho do público, taxa prevista (%), conversões esperadas, taxa histórica e veredito.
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
    "genie_campanhas": {
        "tool_type": "genie_space",
        "description": "Especialista em CAMPANHAS do ACME Bank: campanhas passadas, taxas históricas por produto e "
                       "canal, e PREVISÃO do sucesso de campanhas com o modelo publicado no Model Serving "
                       "(função prever_sucesso_campanha). Também lista os melhores alvos de um público.",
        "genie_space": {"id": space_id},
    },
    "genie_carteira": {
        "tool_type": "genie_space",
        "description": "Especialista em CARTEIRA E RELACIONAMENTO do ACME Bank: perfil dos clientes, contagens, "
                       "penetração de cartão/investimento/seguro, engajamento digital e oportunidades de cross-sell. "
                       "Não faz previsões de campanha.",
        "genie_space": {"id": space_id_carteira},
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
    TOOLS["quem_sou_eu"] = {
        "tool_type": "uc_function",
        "description": "Retorna JSON com o usuário que está perguntando (identidade propagada até o Unity Catalog), "
                       "as UFs da carteira dele e quantos clientes ele pode ver. Sem parâmetros.",
        "uc_function": {"name": f"{fq}.quem_sou_eu"},
    }
else:
    print("AVISO: tool uc_function não criada; habilite 'Managed MCP Servers' (Admin > Previews) e rode de novo. "
          "As previsões seguem funcionando via genie_campanhas.")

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

# Tag no endpoint: o Databricks App acha o Supervisor só com o escopo model-serving.
# A API /api/2.1/supervisor-agents exige o escopo supervisor-agents, que Apps não aceita.
try:
    w.api_client.do("PATCH", f"/api/2.0/serving-endpoints/{final['endpoint_name']}/tags",
                    body={"add_tags": [{"key": "acme_supervisor", "value": name}]})
    print(f"Tag acme_supervisor={name} aplicada ao endpoint")
except Exception as e:  # noqa: BLE001 - o endpoint pode ainda estar sendo criado
    print(f"AVISO: tag não aplicada ({str(e)[:160]}); rode a task de novo quando o endpoint estiver READY.")
