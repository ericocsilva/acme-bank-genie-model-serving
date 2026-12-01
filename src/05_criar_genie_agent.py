"""Cria (ou atualiza) os dois Genie Agents especializados da demo.

  - "ACME CRM - Campanhas": campanhas históricas + previsão de sucesso com o
    modelo publicado no Model Serving. As funções com ai_query entram como
    "SQL functions" (trusted assets): o próprio Genie monta o público a partir
    da pergunta e chama o modelo, sem front customizado e sem polling.
  - "ACME CRM - Carteira e Relacionamento": perfil da carteira, penetração de
    produtos, engajamento digital e oportunidades de cross-sell. Não chama o modelo.

Dois agentes especializados permitem mostrar o padrão "orquestrador -> Genie
Agents": o Genie One (via MCP), o Supervisor Agent ou um agente próprio escolhem
o especialista certo para cada parte da pergunta (doc 08).
Os dois registram minha_carteira() para provar a identidade propagada (doc 07).

Idempotente: procura um Genie Agent com o mesmo título e atualiza; senão cria.
Parâmetros: catalog schema warehouse_id titulo_campanhas titulo_carteira [principal_restrito]
"""
import json
import sys

from databricks.sdk import WorkspaceClient

catalog, schema, warehouse_id, title, title_carteira = sys.argv[1:6]
principal_restrito = (sys.argv[6] if len(sys.argv) > 6 else "").strip()
fq = f"{catalog}.{schema}"
w = WorkspaceClient()
me = w.current_user.me().user_name
parent_path = f"/Workspace/Users/{me}/ACME Bank"
w.workspace.mkdirs(parent_path)

PRODUTOS = "Cartão Platinum, Crédito Pessoal, Seguro de Vida, Investimento CDB, Consórcio Auto"
CANAIS = "Email, SMS, Push App, WhatsApp, Gerente"
IDENTIDADE = f"""
Identidade e carteira:
- Os dados respeitam a carteira de quem pergunta (row filter por UF no Unity Catalog). Quando o usuário perguntar quem ele é, qual a carteira dele ou o que ele pode ver, use {fq}.minha_carteira().
- Se o resultado vier vazio ou menor que o esperado, explique que a consulta mostra apenas os clientes da carteira do usuário.
"""


def i(n: int) -> str:
    return f"{n:032x}"


def tabela_clientes() -> dict:
    return {"identifier": f"{fq}.clientes", "column_configs": sorted([
        {"column_name": "canal_preferido", "enable_format_assistance": True, "enable_entity_matching": True},
        {"column_name": "segmento", "enable_format_assistance": True, "enable_entity_matching": True},
        {"column_name": "uf", "enable_format_assistance": True, "enable_entity_matching": True},
    ], key=lambda c: c["column_name"])}


JOIN_CONTATOS_CLIENTES = {
    "id": i(0x501),
    "left": {"identifier": f"{fq}.historico_contatos", "alias": "historico_contatos"},
    "right": {"identifier": f"{fq}.clientes", "alias": "clientes"},
    "sql": ["`historico_contatos`.`id_cliente` = `clientes`.`id_cliente`", "--rt=FROM_RELATIONSHIP_TYPE_MANY_TO_ONE--"],
}

# ------------------------------------------------------------------ Campanhas
instrucoes_campanhas = f"""Você é o especialista em CAMPANHAS de CRM do ACME Bank: monta públicos e prevê o resultado de campanhas.

Dados:
- {fq}.clientes: um registro por cliente (perfil, renda_mensal em BRL, score_credito, engajamento_digital 0-100, canal_preferido, produtos que já possui).
- {fq}.campanhas: campanhas históricas com taxa_conversao (0 a 1).
- {fq}.historico_contatos: cada contato de campanha; converteu = 1 quando o cliente contratou.
- Produtos válidos: {PRODUTOS}. Canais válidos: {CANAIS}.

Previsão com o modelo (Model Serving):
- Quando o usuário pedir para PREVER, SIMULAR ou AVALIAR o sucesso de uma campanha ou público, use SEMPRE a função {fq}.prever_sucesso_campanha. Não estime a taxa com médias históricas.
- Quando pedir a LISTA de clientes, os MELHORES ALVOS ou o RANKING do público, use {fq}.pontuar_publico_campanha.
- Traduza o público descrito em linguagem natural para os parâmetros das funções (p_segmento, p_uf, p_idade_min, p_idade_max, p_renda_min, p_renda_max, p_engajamento_min). Use argumentos nomeados (p_produto => '...').
- Se o usuário não informar produto ou canal, pergunte antes de chamar a função.
- Ao responder, apresente o tamanho do público, a taxa prevista em %, as conversões esperadas, a taxa histórica e o veredito ("previsao").
- "Jovens" = 18 a 30 anos. "Alta renda" = renda_mensal >= 15000. "Clientes digitais" = engajamento_digital >= 70.
{IDENTIDADE}"""

espaco_campanhas = {
    "version": 2,
    "config": {
        "sample_questions": sorted([
            {"id": i(0x101), "question": ["Qual a previsão de sucesso de uma campanha de Investimento CDB via WhatsApp para clientes Prime de SP?"]},
            {"id": i(0x102), "question": ["Monte um público de clientes digitais com renda acima de 15 mil e preveja o sucesso de Cartão Platinum por Push App"]},
            {"id": i(0x103), "question": ["Liste os 20 melhores clientes acima de 45 anos para uma campanha de Seguro de Vida pelo Gerente"]},
            {"id": i(0x104), "question": ["Quais produtos e canais tiveram a maior taxa de conversão nas campanhas passadas?"]},
        ], key=lambda x: x["id"]),
    },
    "data_sources": {
        "tables": sorted([
            {"identifier": f"{fq}.campanhas"},
            tabela_clientes(),
            {"identifier": f"{fq}.historico_contatos"},
        ], key=lambda t: t["identifier"]),
    },
    "instructions": {
        "text_instructions": [{"id": i(0x201), "content": [instrucoes_campanhas]}],
        "example_question_sqls": sorted([
            {"id": i(0x301),
             "question": ["Preveja o sucesso de uma campanha de Investimento CDB via WhatsApp para clientes Prime de SP"],
             "sql": [f"SELECT * FROM {fq}.prever_sucesso_campanha(p_produto => 'Investimento CDB', p_canal => 'WhatsApp', p_segmento => 'Prime', p_uf => 'SP')"]},
            {"id": i(0x302),
             "question": ["Quais os 20 clientes com maior chance de contratar Seguro de Vida pelo Gerente, acima de 45 anos?"],
             "sql": [f"SELECT * FROM {fq}.pontuar_publico_campanha(p_produto => 'Seguro de Vida', p_canal => 'Gerente', p_idade_min => 45, p_top_n => 20)"]},
            {"id": i(0x303),
             "question": ["Taxa de conversão histórica por produto e canal"],
             "sql": [f"SELECT produto, canal, SUM(qtd_convertidos) / SUM(qtd_contatados) AS taxa_conversao, COUNT(*) AS campanhas FROM {fq}.campanhas GROUP BY produto, canal ORDER BY taxa_conversao DESC"]},
            {"id": i(0x304),
             "question": ["Quem sou eu e qual a minha carteira?"],
             "sql": [f"SELECT * FROM {fq}.minha_carteira()"]},
        ], key=lambda x: x["id"]),
        "sql_functions": sorted([
            {"id": i(0x401), "identifier": f"{fq}.prever_sucesso_campanha"},
            {"id": i(0x402), "identifier": f"{fq}.pontuar_publico_campanha"},
            {"id": i(0x403), "identifier": f"{fq}.minha_carteira"},
        ], key=lambda x: (x["id"], x["identifier"])),
        "join_specs": [
            JOIN_CONTATOS_CLIENTES,
            {"id": i(0x502),
             "left": {"identifier": f"{fq}.historico_contatos", "alias": "historico_contatos"},
             "right": {"identifier": f"{fq}.campanhas", "alias": "campanhas"},
             "sql": ["`historico_contatos`.`id_campanha` = `campanhas`.`id_campanha`", "--rt=FROM_RELATIONSHIP_TYPE_MANY_TO_ONE--"]},
        ],
    },
}

# ------------------------------------------------------- Carteira e Relacionamento
instrucoes_carteira = f"""Você é o especialista em CARTEIRA E RELACIONAMENTO do ACME Bank: perfil dos clientes, penetração de produtos, engajamento digital e oportunidades de cross-sell.

Dados:
- {fq}.clientes: um registro por cliente. renda_mensal em BRL; score_credito de 300 a 1000; engajamento_digital de 0 a 100; tempo_relacionamento_meses; qtd_produtos.
  possui_cartao, possui_investimento e possui_seguro valem 1 quando o cliente já tem o produto.
- {fq}.historico_contatos: contatos recebidos em campanhas (para medir cobertura e saturação de contato por cliente).
- Segmentos: Varejo, Exclusive, Prime, Private. Canais: {CANAIS}.

Definições:
- "Penetração" de um produto = média da coluna possui_* (mostre em %).
- "Oportunidade de cross-sell" de investimento = clientes com renda_mensal >= 10000 e possui_investimento = 0. De cartão = renda_mensal >= 8000 e possui_cartao = 0. De seguro = idade >= 40 e possui_seguro = 0.
- "Clientes digitais" = engajamento_digital >= 70. "Alta renda" = renda_mensal >= 15000. "Relacionamento longo" = tempo_relacionamento_meses >= 60.
- Você NÃO prevê sucesso de campanhas. Se o usuário pedir previsão, diga que isso é com o especialista de Campanhas.
{IDENTIDADE}"""

espaco_carteira = {
    "version": 2,
    "config": {
        "sample_questions": sorted([
            {"id": i(0x111), "question": ["Qual a penetração de investimento, cartão e seguro por segmento?"]},
            {"id": i(0x112), "question": ["Quantos clientes de alta renda ainda não têm investimento, por UF?"]},
            {"id": i(0x113), "question": ["Qual o perfil médio (idade, renda, engajamento) dos clientes Prime?"]},
            {"id": i(0x114), "question": ["Quem sou eu e qual a minha carteira?"]},
        ], key=lambda x: x["id"]),
    },
    "data_sources": {
        "tables": sorted([tabela_clientes(), {"identifier": f"{fq}.historico_contatos"}], key=lambda t: t["identifier"]),
    },
    "instructions": {
        "text_instructions": [{"id": i(0x211), "content": [instrucoes_carteira]}],
        "example_question_sqls": sorted([
            {"id": i(0x311),
             "question": ["Penetração de produtos por segmento"],
             "sql": [f"SELECT segmento, COUNT(*) AS clientes, ROUND(AVG(possui_investimento) * 100, 1) AS pct_investimento, ROUND(AVG(possui_cartao) * 100, 1) AS pct_cartao, ROUND(AVG(possui_seguro) * 100, 1) AS pct_seguro FROM {fq}.clientes GROUP BY segmento ORDER BY clientes DESC"]},
            {"id": i(0x312),
             "question": ["Oportunidade de cross-sell de investimento por UF"],
             "sql": [f"SELECT uf, COUNT(*) AS clientes_sem_investimento, ROUND(AVG(renda_mensal), 2) AS renda_media FROM {fq}.clientes WHERE renda_mensal >= 10000 AND possui_investimento = 0 GROUP BY uf ORDER BY clientes_sem_investimento DESC"]},
            {"id": i(0x313),
             "question": ["Quem sou eu e qual a minha carteira?"],
             "sql": [f"SELECT * FROM {fq}.minha_carteira()"]},
        ], key=lambda x: x["id"]),
        "sql_functions": [{"id": i(0x413), "identifier": f"{fq}.minha_carteira"}],
        "join_specs": [JOIN_CONTATOS_CLIENTES],
    },
}


# ------------------------------------------------------------------ upsert
def find_space(t: str) -> str | None:
    token = None
    while True:
        resp = w.api_client.do("GET", "/api/2.0/genie/spaces", query={"page_size": 100, **({"page_token": token} if token else {})})
        for s in resp.get("spaces", []):
            if s.get("title") == t:
                return s["space_id"]
        token = resp.get("next_page_token")
        if not token:
            return None


def upsert(t: str, descricao: str, espaco: dict) -> str:
    body = {"title": t, "description": descricao, "warehouse_id": warehouse_id,
            "serialized_space": json.dumps(espaco, ensure_ascii=False)}
    space_id = find_space(t)
    if space_id:
        w.api_client.do("PATCH", f"/api/2.0/genie/spaces/{space_id}", body=body)
        print(f"Genie Agent atualizado: {t} ({space_id})")
    else:
        space_id = w.api_client.do("POST", "/api/2.0/genie/spaces", body={**body, "parent_path": parent_path})["space_id"]
        print(f"Genie Agent criado: {t} ({space_id})")
    if principal_restrito:
        campo = "user_name" if "@" in principal_restrito else "service_principal_name"
        try:
            w.api_client.do("PATCH", f"/api/2.0/permissions/genie/{space_id}", body={
                "access_control_list": [{campo: principal_restrito, "permission_level": "CAN_RUN"}]})
            print(f"  CAN_RUN concedido a {principal_restrito}")
        except Exception as e:  # noqa: BLE001
            print(f"  AVISO: CAN_RUN para {principal_restrito} -> {str(e)[:160]}")
    print(f"  URL: {w.config.host}/genie/rooms/{space_id}")
    print(f"  MCP: {w.config.host}/api/2.0/mcp/genie/{space_id}")
    return space_id


upsert(title,
       "ACME Bank - especialista em campanhas: monta públicos e prevê o sucesso chamando o modelo publicado no Model Serving.",
       espaco_campanhas)
upsert(title_carteira,
       "ACME Bank - especialista em carteira e relacionamento: perfil de clientes, penetração de produtos, engajamento e cross-sell.",
       espaco_carteira)
