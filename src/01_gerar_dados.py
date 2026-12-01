"""Gera dados fictícios de CRM do ACME Bank.

Tabelas criadas em <catalog>.<schema>:
  - clientes             : base de clientes (perfil, renda, engajamento, produtos)
  - campanhas            : campanhas históricas com resultado agregado
  - historico_contatos   : cada contato de campanha e se o cliente converteu

A propensão "verdadeira" de conversão é uma função conhecida do perfil do
cliente, do produto e do canal, para que o modelo tenha sinal a aprender.
Todos os dados são sintéticos.
"""
import sys
from datetime import date, timedelta

import numpy as np
import pandas as pd
from pyspark.sql import SparkSession

catalog, schema, num_clientes = sys.argv[1], sys.argv[2], int(sys.argv[3])
spark = SparkSession.builder.getOrCreate()
spark.sql(f"CREATE SCHEMA IF NOT EXISTS `{catalog}`.`{schema}`")
rng = np.random.default_rng(42)

PRIMEIROS = ["Ana", "Bruno", "Carla", "Diego", "Eduarda", "Felipe", "Gabriela", "Henrique", "Isabela",
             "João", "Karina", "Lucas", "Mariana", "Nicolas", "Olívia", "Pedro", "Rafaela", "Samuel",
             "Tatiane", "Vinícius", "Yasmin", "Thiago", "Larissa", "Gustavo", "Beatriz", "Rodrigo"]
SOBRENOMES = ["Silva", "Souza", "Oliveira", "Santos", "Pereira", "Lima", "Costa", "Ferreira", "Almeida",
              "Ribeiro", "Carvalho", "Gomes", "Martins", "Araújo", "Barbosa", "Rocha", "Dias", "Moreira"]
UFS = ["SP", "RJ", "MG", "RS", "PR", "SC", "BA", "PE", "CE", "DF", "GO", "PA", "AM", "ES"]
UF_PESOS = np.array([30, 12, 11, 7, 7, 5, 6, 4, 4, 3, 3, 3, 2, 3], dtype=float)
SEGMENTOS = ["Varejo", "Exclusive", "Prime", "Private"]
SEG_PESOS = [0.62, 0.23, 0.12, 0.03]
SEG_RENDA = {"Varejo": 3500, "Exclusive": 9000, "Prime": 22000, "Private": 75000}
CANAIS = ["Email", "SMS", "Push App", "WhatsApp", "Gerente"]
PRODUTOS = ["Cartão Platinum", "Crédito Pessoal", "Seguro de Vida", "Investimento CDB", "Consórcio Auto"]

# ---------------------------------------------------------------- clientes
n = num_clientes
segmento = rng.choice(SEGMENTOS, size=n, p=SEG_PESOS)
idade = np.clip(rng.normal(42, 13, n), 18, 85).astype(int)
renda = np.round(np.array([SEG_RENDA[s] for s in segmento]) * rng.lognormal(0, 0.35, n), 2)
score = np.clip(rng.normal(650, 110, n) + (renda > 15000) * 60, 300, 1000).astype(int)
tempo = np.clip(rng.gamma(2.2, 40, n), 1, 480).astype(int)
engaj = np.clip(rng.normal(75 - (idade - 18) * 0.8, 15, n), 0, 100).round(1)
qtd_prod = np.clip(rng.poisson(1.5 + (segmento != "Varejo") * 1.5, n) + 1, 1, 10)
possui_cartao = (rng.random(n) < 0.35 + (renda > 8000) * 0.25).astype(int)
possui_invest = (rng.random(n) < 0.15 + (renda > 10000) * 0.45).astype(int)
possui_seguro = (rng.random(n) < 0.12 + (idade > 40) * 0.15).astype(int)
canal_pref = np.where(engaj > 70, rng.choice(["Push App", "WhatsApp"], n),
                      np.where(segmento == "Varejo", rng.choice(["Email", "SMS"], n), "Gerente"))

clientes = pd.DataFrame({
    "id_cliente": np.arange(1, n + 1, dtype=np.int64),
    "nome": [f"{rng.choice(PRIMEIROS)} {rng.choice(SOBRENOMES)} {rng.choice(SOBRENOMES)}" for _ in range(n)],
    "idade": idade.astype(np.int64),
    "uf": rng.choice(UFS, size=n, p=UF_PESOS / UF_PESOS.sum()),
    "segmento": segmento,
    "renda_mensal": renda,
    "score_credito": score.astype(np.int64),
    "tempo_relacionamento_meses": tempo.astype(np.int64),
    "qtd_produtos": qtd_prod.astype(np.int64),
    "engajamento_digital": engaj,
    "canal_preferido": canal_pref,
    "possui_cartao": possui_cartao.astype(np.int64),
    "possui_investimento": possui_invest.astype(np.int64),
    "possui_seguro": possui_seguro.astype(np.int64),
})


def propensao(df: pd.DataFrame, produto: str, canal: str) -> np.ndarray:
    """Probabilidade 'verdadeira' (desconhecida pelo modelo) de conversão."""
    z = np.full(len(df), -3.2)
    if produto == "Cartão Platinum":
        z += 0.9 * (df.renda_mensal > 8000) + 0.004 * (df.score_credito - 650) - 1.2 * df.possui_cartao
    elif produto == "Crédito Pessoal":
        z += 0.8 * (df.renda_mensal < 6000) + 0.5 * (df.idade < 35) - 0.003 * (df.score_credito - 650)
    elif produto == "Seguro de Vida":
        z += 0.04 * (df.idade - 40) + 0.6 * (df.segmento != "Varejo") - 1.0 * df.possui_seguro
    elif produto == "Investimento CDB":
        z += 1.1 * (df.renda_mensal > 12000) + 0.008 * df.tempo_relacionamento_meses / 12 - 0.6 * df.possui_investimento
    elif produto == "Consórcio Auto":
        z += 0.6 * df.idade.between(25, 45) + 0.4 * (df.renda_mensal.between(4000, 15000))
    digital = canal in ("Email", "SMS", "Push App", "WhatsApp")
    z += (0.025 * (df.engajamento_digital - 50)) if digital else 0.9
    z += {"Email": -0.3, "SMS": -0.2, "Push App": 0.2, "WhatsApp": 0.35, "Gerente": 0.0}[canal]
    z += 0.5 * (df.canal_preferido == canal) + 0.08 * (df.qtd_produtos - 2)
    return 1 / (1 + np.exp(-z))


# ---------------------------------------------------------------- campanhas + contatos
campanhas, contatos = [], []
inicio_base = date(2025, 1, 6)
id_contato = 1
for i in range(1, 49):
    produto = PRODUTOS[(i - 1) % len(PRODUTOS)]
    canal = CANAIS[rng.integers(0, len(CANAIS))]
    if canal == "Gerente":
        base = clientes[clientes.segmento != "Varejo"]
    else:
        base = clientes
    tamanho = int(min(len(base), rng.integers(800, 3500)))
    publico = base.sample(n=tamanho, random_state=int(rng.integers(0, 1_000_000)))
    p = propensao(publico, produto, canal)
    conv = rng.random(tamanho) < p
    dt_ini = inicio_base + timedelta(days=int(i * 13))
    campanhas.append({
        "id_campanha": i,
        "nome_campanha": f"{produto} via {canal} - onda {i:02d}",
        "produto": produto,
        "canal": canal,
        "data_inicio": dt_ini,
        "data_fim": dt_ini + timedelta(days=21),
        "qtd_contatados": tamanho,
        "qtd_convertidos": int(conv.sum()),
        "taxa_conversao": round(float(conv.mean()), 4),
    })
    contatos.append(pd.DataFrame({
        "id_contato": np.arange(id_contato, id_contato + tamanho, dtype=np.int64),
        "id_campanha": np.int64(i),
        "id_cliente": publico.id_cliente.values,
        "data_contato": [dt_ini + timedelta(days=int(d)) for d in rng.integers(0, 21, tamanho)],
        "produto": produto,
        "canal": canal,
        "converteu": conv.astype(np.int64),
    }))
    id_contato += tamanho

campanhas = pd.DataFrame(campanhas)
contatos = pd.concat(contatos, ignore_index=True)

COMENTARIOS = {
    "clientes": "ACME Bank - base fictícia de clientes PF com perfil, renda, engajamento digital e produtos.",
    "campanhas": "ACME Bank - campanhas de CRM históricas (produto, canal, período) e resultado agregado.",
    "historico_contatos": "ACME Bank - cada contato feito em uma campanha e se o cliente converteu (1) ou não (0).",
}
if spark.catalog.tableExists(f"{catalog}.{schema}.clientes"):
    # O row filter e a máscara (task aplicar_seguranca) são reaplicados depois.
    # Removê-los antes garante que o overwrite enxergue e reescreva a tabela inteira.
    spark.sql(f"ALTER TABLE `{catalog}`.`{schema}`.clientes DROP ROW FILTER")
    spark.sql(f"ALTER TABLE `{catalog}`.`{schema}`.clientes ALTER COLUMN nome DROP MASK")

for nome, df in [("clientes", clientes), ("campanhas", campanhas), ("historico_contatos", contatos)]:
    tabela = f"`{catalog}`.`{schema}`.`{nome}`"
    spark.createDataFrame(df).write.mode("overwrite").option("overwriteSchema", "true").saveAsTable(tabela)
    spark.sql(f"COMMENT ON TABLE {tabela} IS '{COMENTARIOS[nome]}'")
    print(f"{tabela}: {len(df):,} linhas")

COLUNAS = {
    "clientes": {
        "id_cliente": "Identificador único do cliente.",
        "segmento": "Segmento de relacionamento: Varejo, Exclusive, Prime ou Private.",
        "renda_mensal": "Renda mensal declarada em reais (BRL).",
        "score_credito": "Score de crédito interno (300 a 1000).",
        "tempo_relacionamento_meses": "Meses desde a abertura da conta.",
        "engajamento_digital": "Índice de uso de app/internet banking nos últimos 90 dias (0 a 100).",
        "canal_preferido": "Canal de contato preferido: Email, SMS, Push App, WhatsApp ou Gerente.",
        "possui_cartao": "1 se já possui cartão de crédito.",
        "possui_investimento": "1 se já possui algum investimento.",
        "possui_seguro": "1 se já possui seguro de vida.",
        "uf": "Unidade federativa (estado) de residência.",
    },
    "historico_contatos": {"converteu": "1 se o cliente contratou o produto ofertado na campanha."},
    "campanhas": {"taxa_conversao": "qtd_convertidos / qtd_contatados (0 a 1)."},
}
for tabela, cols in COLUNAS.items():
    for col, desc in cols.items():
        spark.sql(f"ALTER TABLE `{catalog}`.`{schema}`.`{tabela}` ALTER COLUMN {col} COMMENT '{desc}'")

print("Taxa média de conversão histórica:", round(contatos.converteu.mean(), 4))
