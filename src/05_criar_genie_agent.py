"""Cria (ou atualiza) o Genie Agent "ACME CRM - Campanhas".

O Genie Agent recebe as tabelas de CRM e as duas funções SQL que chamam o
Model Serving (via ai_query) como "SQL functions" (trusted assets). Assim, o
próprio Genie monta o público a partir da pergunta e chama o modelo, sem front
customizado, sem MCP customizado e sem polling.

Idempotente: procura um Genie Agent com o mesmo título e atualiza; senão cria.
"""
import json
import sys

from databricks.sdk import WorkspaceClient

catalog, schema, warehouse_id, title = sys.argv[1:5]
fq = f"{catalog}.{schema}"
w = WorkspaceClient()
me = w.current_user.me().user_name
parent_path = f"/Workspace/Users/{me}/ACME Bank"
w.workspace.mkdirs(parent_path)

PRODUTOS = "Cartão Platinum, Crédito Pessoal, Seguro de Vida, Investimento CDB, Consórcio Auto"
CANAIS = "Email, SMS, Push App, WhatsApp, Gerente"

instrucoes = f"""Você é o assistente de CRM do ACME Bank e ajuda o time de campanhas a montar públicos e prever o resultado de campanhas.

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
"""

def i(n: int) -> str:
    return f"{n:032x}"

serialized = {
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
            {"identifier": f"{fq}.clientes", "column_configs": sorted([
                {"column_name": "canal_preferido", "enable_format_assistance": True, "enable_entity_matching": True},
                {"column_name": "segmento", "enable_format_assistance": True, "enable_entity_matching": True},
                {"column_name": "uf", "enable_format_assistance": True, "enable_entity_matching": True},
            ], key=lambda c: c["column_name"])},
            {"identifier": f"{fq}.historico_contatos"},
        ], key=lambda t: t["identifier"]),
    },
    "instructions": {
        "text_instructions": [{"id": i(0x201), "content": [instrucoes]}],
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
        ], key=lambda x: x["id"]),
        "sql_functions": sorted([
            {"id": i(0x401), "identifier": f"{fq}.prever_sucesso_campanha"},
            {"id": i(0x402), "identifier": f"{fq}.pontuar_publico_campanha"},
        ], key=lambda x: (x["id"], x["identifier"])),
        "join_specs": [
            {"id": i(0x501),
             "left": {"identifier": f"{fq}.historico_contatos", "alias": "historico_contatos"},
             "right": {"identifier": f"{fq}.clientes", "alias": "clientes"},
             "sql": ["`historico_contatos`.`id_cliente` = `clientes`.`id_cliente`", "--rt=FROM_RELATIONSHIP_TYPE_MANY_TO_ONE--"]},
            {"id": i(0x502),
             "left": {"identifier": f"{fq}.historico_contatos", "alias": "historico_contatos"},
             "right": {"identifier": f"{fq}.campanhas", "alias": "campanhas"},
             "sql": ["`historico_contatos`.`id_campanha` = `campanhas`.`id_campanha`", "--rt=FROM_RELATIONSHIP_TYPE_MANY_TO_ONE--"]},
        ],
    },
}

body = {
    "title": title,
    "description": "ACME Bank - monta públicos de campanha e prevê o sucesso chamando o modelo publicado no Model Serving.",
    "warehouse_id": warehouse_id,
    "serialized_space": json.dumps(serialized, ensure_ascii=False),
}

space_id = None
token = None
while True:
    resp = w.api_client.do("GET", "/api/2.0/genie/spaces", query={"page_size": 100, **({"page_token": token} if token else {})})
    for s in resp.get("spaces", []):
        if s.get("title") == title:
            space_id = s["space_id"]
    token = resp.get("next_page_token")
    if space_id or not token:
        break

if space_id:
    w.api_client.do("PATCH", f"/api/2.0/genie/spaces/{space_id}", body=body)
    print(f"Genie Agent atualizado: {space_id}")
else:
    space_id = w.api_client.do("POST", "/api/2.0/genie/spaces", body={**body, "parent_path": parent_path})["space_id"]
    print(f"Genie Agent criado: {space_id}")

print(f"URL: {w.config.host}/genie/rooms/{space_id}")
print(f"MCP: {w.config.host}/api/2.0/mcp/genie/{space_id}")
