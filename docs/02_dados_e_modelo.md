# 02 - Dados fictícios e modelo de sucesso de campanha

## 1. Modelo de dados

Todos os dados são **sintéticos**, gerados por `src/01_gerar_dados.py` com semente fixa, para que os resultados sejam reproduzíveis.

```text
clientes (20.000)                  campanhas (48)                 historico_contatos (~92 mil)
──────────────────                 ───────────────                ────────────────────────────
id_cliente  PK  ◄──────────┐       id_campanha PK ◄──────┐        id_contato   PK
nome                       │       nome_campanha         │        id_campanha  FK
idade, uf, segmento        │       produto, canal        └─────── id_cliente   FK ─┘
renda_mensal, score_credito│       data_inicio/fim                data_contato
tempo_relacionamento_meses │       qtd_contatados                 produto, canal
qtd_produtos               │       qtd_convertidos                converteu (0/1)
engajamento_digital        │       taxa_conversao
canal_preferido            │
possui_cartao/investimento/seguro
```

- **Produtos:** Cartão Platinum, Crédito Pessoal, Seguro de Vida, Investimento CDB, Consórcio Auto
- **Canais:** Email, SMS, Push App, WhatsApp, Gerente
- **Segmentos:** Varejo, Exclusive, Prime, Private

Além das três tabelas, a task `aplicar_seguranca` cria `acesso_carteira` (principal → UF). Essa tabela alimenta o **row filter** e a **máscara de nome** de `clientes`. Assim, cada usuário vê só os clientes da sua carteira (doc 07). Quem tem acesso total (`*`) vê os 20.000 clientes e os nomes completos.

A conversão histórica segue uma regra de propensão conhecida, mas escondida do modelo. Por exemplo, Investimento CDB converte mais em alta renda, Seguro de Vida converte mais acima dos 40 anos, e canais digitais funcionam melhor para clientes engajados. Assim, o modelo tem sinal real a aprender.

Explore os dados:

```sql
SELECT produto, canal, SUM(qtd_convertidos) / SUM(qtd_contatados) AS taxa
FROM <catalog>.<schema>.campanhas
GROUP BY ALL ORDER BY taxa DESC;
```

## 2. Modelo

`src/02_treinar_modelo.py`:

1. Junta `historico_contatos` com `clientes`. Cada linha é um par (cliente, campanha) com o rótulo `converteu`.
2. Treina um `HistGradientBoostingClassifier` (scikit-learn) com one-hot nas variáveis categóricas.
3. Registra o modelo no MLflow como um **pyfunc** que devolve **apenas a probabilidade de conversão**. Uma única coluna `DOUBLE` simplifica o `ai_query`.
4. Registra no Unity Catalog como `<catalog>.<schema>.modelo_sucesso_campanha` e aponta o alias `champion` para a nova versão.

**Entrada do modelo (13 colunas):**

| Perfil do cliente | Campanha |
|---|---|
| `idade`, `renda_mensal`, `score_credito`, `tempo_relacionamento_meses`, `qtd_produtos`, `engajamento_digital`, `possui_cartao`, `possui_investimento`, `possui_seguro`, `segmento`, `canal_preferido` | `produto`, `canal` |

**Saída:** probabilidade de conversão (0 a 1).

As métricas (AUC de teste ~0,73) ficam no experimento MLflow `/Users/<você>/acme-bank-sucesso-campanha`.

> No ACME Bank real, este passo é substituído pelo modelo que o time de dados já tem. O único requisito é o modelo estar registrado no Unity Catalog com uma assinatura (*signature*). Daí em diante, os passos 03 a 08 são iguais.
