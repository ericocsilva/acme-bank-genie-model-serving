"""Cria as funções SQL do Unity Catalog que chamam o modelo via ai_query.

Essas funções são a "ponte" entre os agentes e o Model Serving:
  - prever_sucesso_campanha : recebe a definição do público (filtros) + produto
    + canal, pontua cada cliente no endpoint e devolve a previsão agregada.
  - pontuar_publico_campanha: mesmos filtros, devolve os N clientes com maior
    probabilidade de conversão (lista de disparo).
  - prever_sucesso_campanha_json: versão escalar (JSON) da previsão, usada como
    tool pelo Supervisor Agent e pelo MCP de funções.

As mesmas funções são reaproveitadas pelo Genie Agent de Campanhas (SQL
functions), pelo Supervisor Agent (uc_function), pelo MCP gerenciado de funções
do Unity Catalog e pelo Databricks App (SQL com o token do usuário).
Todas rodam com a identidade de quem pergunta: o row filter de clientes
(task aplicar_seguranca) limita o público pontuado à carteira do usuário.
"""
import sys

from pyspark.sql import SparkSession

catalog, schema, endpoint = sys.argv[1], sys.argv[2], sys.argv[3]
spark = SparkSession.builder.getOrCreate()
fq = f"`{catalog}`.`{schema}`"

PARAMS = """
    p_produto STRING COMMENT 'Produto ofertado: Cartão Platinum, Crédito Pessoal, Seguro de Vida, Investimento CDB ou Consórcio Auto.',
    p_canal STRING COMMENT 'Canal da campanha: Email, SMS, Push App, WhatsApp ou Gerente.',
    p_segmento STRING DEFAULT NULL COMMENT 'Filtro opcional de segmento: Varejo, Exclusive, Prime ou Private. NULL = todos.',
    p_uf STRING DEFAULT NULL COMMENT 'Filtro opcional de UF (ex.: SP). NULL = todas.',
    p_idade_min INT DEFAULT NULL COMMENT 'Idade mínima do público. NULL = sem limite.',
    p_idade_max INT DEFAULT NULL COMMENT 'Idade máxima do público. NULL = sem limite.',
    p_renda_min DOUBLE DEFAULT NULL COMMENT 'Renda mensal mínima em BRL. NULL = sem limite.',
    p_renda_max DOUBLE DEFAULT NULL COMMENT 'Renda mensal máxima em BRL. NULL = sem limite.',
    p_engajamento_min DOUBLE DEFAULT NULL COMMENT 'Engajamento digital mínimo (0 a 100). NULL = sem limite.'
"""

PUBLICO_PONTUADO = f"""
    publico AS (
      SELECT c.*
      FROM {fq}.clientes c
      WHERE (p_segmento IS NULL OR c.segmento = p_segmento)
        AND (p_uf IS NULL OR c.uf = p_uf)
        AND (p_idade_min IS NULL OR c.idade >= p_idade_min)
        AND (p_idade_max IS NULL OR c.idade <= p_idade_max)
        AND (p_renda_min IS NULL OR c.renda_mensal >= p_renda_min)
        AND (p_renda_max IS NULL OR c.renda_mensal <= p_renda_max)
        AND (p_engajamento_min IS NULL OR c.engajamento_digital >= p_engajamento_min)
    ),
    pontuado AS (
      SELECT p.*,
             ai_query(
               '{endpoint}',
               named_struct(
                 'idade', p.idade, 'renda_mensal', p.renda_mensal, 'score_credito', p.score_credito,
                 'tempo_relacionamento_meses', p.tempo_relacionamento_meses, 'qtd_produtos', p.qtd_produtos,
                 'engajamento_digital', p.engajamento_digital, 'possui_cartao', p.possui_cartao,
                 'possui_investimento', p.possui_investimento, 'possui_seguro', p.possui_seguro,
                 'segmento', p.segmento, 'canal_preferido', p.canal_preferido,
                 'produto', p_produto, 'canal', p_canal
               ),
               returnType => 'DOUBLE'
             ) AS probabilidade_conversao
      FROM publico p
    )
"""

spark.sql(f"""
CREATE OR REPLACE FUNCTION {fq}.prever_sucesso_campanha({PARAMS})
RETURNS TABLE (
  produto STRING, canal STRING, tamanho_publico BIGINT,
  taxa_conversao_prevista DOUBLE, conversoes_esperadas DOUBLE,
  taxa_conversao_historica DOUBLE, previsao STRING
)
COMMENT 'Prevê o sucesso de uma campanha de CRM do ACME Bank. Recebe produto, canal e os filtros que definem o público, chama o modelo de propensão publicado no Model Serving (endpoint {endpoint}) para cada cliente via ai_query e devolve tamanho do público, taxa de conversão prevista, conversões esperadas, taxa histórica de campanhas iguais e o veredito. Use quando o usuário pedir para prever, simular ou avaliar o sucesso de uma campanha ou de um público.'
RETURN
  WITH {PUBLICO_PONTUADO},
  historico AS (
    SELECT SUM(qtd_convertidos) / SUM(qtd_contatados) AS taxa
    FROM {fq}.campanhas
    WHERE produto = p_produto AND canal = p_canal
  ),
  agregado AS (
    SELECT COUNT(*) AS tamanho_publico,
           AVG(probabilidade_conversao) AS taxa_prevista,
           SUM(probabilidade_conversao) AS conversoes
    FROM pontuado
  )
  SELECT p_produto, p_canal, a.tamanho_publico,
         ROUND(a.taxa_prevista, 4), ROUND(a.conversoes, 1), ROUND(h.taxa, 4),
         CASE
           WHEN a.tamanho_publico = 0 THEN 'Público vazio: revise os filtros'
           WHEN h.taxa IS NULL THEN 'Sem histórico para produto + canal; taxa prevista calculada só pelo modelo'
           WHEN a.taxa_prevista >= h.taxa * 1.10 THEN 'Sucesso provável: acima do histórico'
           WHEN a.taxa_prevista >= h.taxa * 0.90 THEN 'Em linha com o histórico'
           ELSE 'Baixa chance de sucesso: abaixo do histórico'
         END
  FROM agregado a CROSS JOIN historico h
""")

spark.sql(f"""
CREATE OR REPLACE FUNCTION {fq}.pontuar_publico_campanha({PARAMS},
    p_top_n INT DEFAULT 50 COMMENT 'Quantidade de clientes a devolver, ordenados pela maior probabilidade.')
RETURNS TABLE (
  id_cliente BIGINT, nome STRING, segmento STRING, uf STRING, idade BIGINT,
  renda_mensal DOUBLE, canal_preferido STRING, probabilidade_conversao DOUBLE
)
COMMENT 'Pontua o público de uma campanha do ACME Bank no modelo de propensão (Model Serving, endpoint {endpoint}) e devolve os clientes com maior probabilidade de conversão. Use quando o usuário pedir a lista de clientes, os melhores alvos ou o ranking de um público para uma campanha.'
RETURN
  WITH {PUBLICO_PONTUADO},
  ranqueado AS (
    SELECT *, ROW_NUMBER() OVER (ORDER BY probabilidade_conversao DESC) AS posicao FROM pontuado
  )
  SELECT id_cliente, nome, segmento, uf, idade, renda_mensal, canal_preferido,
         ROUND(probabilidade_conversao, 4)
  FROM ranqueado
  WHERE posicao <= COALESCE(p_top_n, 50)
  ORDER BY posicao
""")

# Versão escalar (retorna JSON) para a tool uc_function do Supervisor Agent e o MCP
# de funções, que trabalham melhor com funções escalares do que com table-valued functions.
spark.sql(f"""
CREATE OR REPLACE FUNCTION {fq}.prever_sucesso_campanha_json({PARAMS})
RETURNS STRING
COMMENT 'Prevê o sucesso de uma campanha de CRM do ACME Bank chamando o modelo de propensão no Model Serving (endpoint {endpoint}) via ai_query. Retorna JSON com produto, canal, tamanho_publico, taxa_conversao_prevista, conversoes_esperadas, taxa_conversao_historica e previsao.'
RETURN (
  SELECT to_json(named_struct(
    'produto', produto, 'canal', canal, 'tamanho_publico', tamanho_publico,
    'taxa_conversao_prevista', taxa_conversao_prevista, 'conversoes_esperadas', conversoes_esperadas,
    'taxa_conversao_historica', taxa_conversao_historica, 'previsao', previsao))
  FROM {fq}.prever_sucesso_campanha(
    p_produto => p_produto, p_canal => p_canal, p_segmento => p_segmento, p_uf => p_uf,
    p_idade_min => p_idade_min, p_idade_max => p_idade_max, p_renda_min => p_renda_min,
    p_renda_max => p_renda_max, p_engajamento_min => p_engajamento_min)
)
""")

print("Funções criadas. Teste:")
spark.sql(f"""
  SELECT * FROM {fq}.prever_sucesso_campanha(
    p_produto => 'Investimento CDB', p_canal => 'WhatsApp', p_segmento => 'Prime', p_uf => 'SP')
""").show(truncate=False)
spark.sql(f"""
  SELECT * FROM {fq}.pontuar_publico_campanha(
    p_produto => 'Seguro de Vida', p_canal => 'Gerente', p_idade_min => 45, p_top_n => 5)
""").show(truncate=False)
