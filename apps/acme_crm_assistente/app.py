"""ACME Bank - Assistente de CRM (Databricks App com user authorization / OBO).

O ponto central da demo de identidade: o app NÃO usa o service principal dele
para acessar dados. Em cada requisição ele lê o token do usuário que o
Databricks Apps injeta em `x-forwarded-access-token` (já reduzido aos escopos
declarados em `user_api_scopes`) e monta um WorkspaceClient com esse token.

Modos (todos com a identidade do usuário):
  - genie_one   : Genie One via MCP (Unity Gateway). Ele escolhe o Genie Agent.
  - orquestrador: LLM + Genie One + Genie Agents especialistas + funções UC, tudo via MCP.
  - supervisor  : Supervisor Agent (Agent Bricks), que chama os Genie Agents.
"""
from __future__ import annotations

import os
import threading
import time
import uuid
from dataclasses import asdict

from databricks.sdk import WorkspaceClient
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse

import acme_agente as ag

CATALOG = os.environ["ACME_CATALOG"]
SCHEMA = os.environ["ACME_SCHEMA"]
GENIE_CAMPANHAS = os.environ.get("ACME_GENIE_CAMPANHAS", "ACME CRM - Campanhas")
GENIE_CARTEIRA = os.environ.get("ACME_GENIE_CARTEIRA", "ACME CRM - Carteira e Relacionamento")
LLM_ENDPOINT = os.environ.get("ACME_LLM_ENDPOINT", "databricks-claude-sonnet-4-5")
SUPERVISOR = os.environ.get("ACME_SUPERVISOR_NAME", "")
WAREHOUSE_ID = os.environ["ACME_WAREHOUSE_ID"]  # o usuário precisa de CAN USE neste warehouse
HOST = os.environ.get("DATABRICKS_HOST", "")
HOST = HOST if HOST.startswith("http") else f"https://{HOST}"

app = FastAPI(title="ACME Bank - Assistente de CRM")
tarefas: dict[str, dict] = {}


def cliente_do_usuario(request: Request) -> tuple[WorkspaceClient, str]:
    """WorkspaceClient com o token do usuário final (on-behalf-of-user)."""
    token = request.headers.get("x-forwarded-access-token")
    if token:
        # auth_type="pat" faz o SDK usar exatamente este token, e não as
        # credenciais do service principal do app que estão no ambiente.
        return WorkspaceClient(host=HOST, token=token, auth_type="pat"), "user authorization (x-forwarded-access-token)"
    if os.environ.get("DATABRICKS_APP_NAME"):
        # Dentro do Apps, sem token = user authorization desligada. Não caímos
        # silenciosamente no service principal: isso esconderia a falha de OBO.
        raise HTTPException(403, "Token do usuário ausente. Habilite user authorization e os escopos do app (doc 07).")
    return WorkspaceClient(), "execução local (perfil da CLI)"


@app.get("/")
def index():
    return FileResponse(os.path.join(os.path.dirname(__file__), "static", "index.html"))


@app.get("/api/identidade")
def identidade(request: Request):
    """Mostra a identidade em duas camadas: o que o app recebe e o que o Unity Catalog enxerga."""
    w, origem = cliente_do_usuario(request)
    resultado = {
        "origem_token": origem,
        "header_x_forwarded_email": request.headers.get("x-forwarded-email"),
        "databricks_current_user": w.current_user.me().user_name,
    }
    try:
        # Via SQL (escopo sql): o UC Functions MCP exige o escopo unity-catalog, que Apps não aceita.
        resultado["unity_catalog_quem_sou_eu"] = ag.chamar_funcao_sql(w, WAREHOUSE_ID, f"{CATALOG}.{SCHEMA}.quem_sou_eu", {})
    except Exception as e:  # noqa: BLE001
        resultado["unity_catalog_quem_sou_eu"] = f"ERRO: {e}"
    return resultado


@app.post("/api/perguntar")
async def perguntar(request: Request):
    corpo = await request.json()
    pergunta, modo = (corpo.get("pergunta") or "").strip(), corpo.get("modo", "orquestrador")
    if not pergunta:
        raise HTTPException(400, "pergunta vazia")
    # O token é lido AGORA, dentro da requisição do usuário, e só então passado à thread.
    w, origem = cliente_do_usuario(request)
    tid = uuid.uuid4().hex
    tarefas[tid] = {"status": "executando", "modo": modo, "origem_token": origem, "passos": [],
                    "resposta": None, "erro": None, "inicio": time.time()}
    threading.Thread(target=executar, args=(tid, w, pergunta, modo, corpo.get("conversation_id")), daemon=True).start()
    return {"id": tid}


@app.get("/api/tarefas/{tid}")
def tarefa(tid: str):
    if tid not in tarefas:
        raise HTTPException(404, "tarefa não encontrada")
    t = tarefas[tid]
    return {**t, "segundos": round(time.time() - t["inicio"], 1)}


def executar(tid: str, w: WorkspaceClient, pergunta: str, modo: str, conversation_id: str | None):
    t = tarefas[tid]
    try:
        t["usuario"] = w.current_user.me().user_name
        if modo == "genie_one":
            inicio = time.time()
            e = ag.perguntar_genie_one(w, pergunta, conversation_id)
            t["passos"].append(asdict(ag.Passo("genie_ask + genie_poll_response (Genie One MCP)", {"question": pergunta},
                                               "\n".join([f"status: {e.get('status')}", f"deep_link: {e.get('deep_link')}"] + [f"SQL: {q.get('sql')}" for q in e.get("query_items") or []])[:3000],
                                               round(time.time() - inicio, 1))))
            t["resposta"], t["conversation_id"] = e.get("final_answer") or e.get("_texto") or str(e)[:3000], e.get("conversation_id")
        elif modo == "supervisor":
            if not SUPERVISOR:
                raise RuntimeError("Supervisor não configurado (variável supervisor_name / create_supervisor).")
            endpoint = ag.achar_supervisor(w, SUPERVISOR)
            resposta, passos = ag.perguntar_supervisor(w, endpoint, pergunta)
            t["passos"] += [asdict(p) for p in passos]
            t["resposta"] = resposta
        else:
            orq = ag.Orquestrador(w, CATALOG, SCHEMA, GENIE_CAMPANHAS, GENIE_CARTEIRA, LLM_ENDPOINT,
                                  usar_genie_one=modo != "orquestrador_sem_genie_one",
                                  ao_passo=lambda p: t["passos"].append(asdict(p)),
                                  warehouse_id=WAREHOUSE_ID)
            t["resposta"] = orq.conversar(pergunta)
        t["status"] = "concluido"
    except Exception as e:  # noqa: BLE001
        t["status"], t["erro"] = "erro", str(e)[:2000]


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=int(os.environ.get("DATABRICKS_APP_PORT", "8000")))
