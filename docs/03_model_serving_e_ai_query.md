# 03 - Model Serving e a ponte SQL (`ai_query`)

## 1. Endpoint de Model Serving

`src/03_publicar_endpoint.py` publica a versão `champion` do modelo no endpoint **`acme-campaign-success`**:

| Configuração | Valor | Motivo |
|---|---|---|
| Tipo | Custom model, CPU | Disponível de forma nativa em Brazil South |
| Tamanho | Small (até 4 requisições concorrentes) | Suficiente para a demo |
| Scale-to-zero | Ligado | Custo zero quando ocioso. A primeira chamada depois de um período parado leva alguns minutos (*cold start*). Em produção, desligue para ter latência estável |

Teste direto pela CLI:

```bash
databricks serving-endpoints query acme-campaign-success --profile acme --json '{
  "dataframe_records": [{
    "idade": 38, "renda_mensal": 14500.0, "score_credito": 780, "tempo_relacionamento_meses": 96,
    "qtd_produtos": 4, "engajamento_digital": 82.0, "possui_cartao": 1, "possui_investimento": 0,
    "possui_seguro": 0, "segmento": "Prime", "canal_preferido": "WhatsApp",
    "produto": "Investimento CDB", "canal": "WhatsApp"
  }]}'
# → {"predictions": [0.3...]}
```

## 2. Por que uma função SQL?

O Genie Agent gera e executa **SQL**. Para que ele chame o modelo, basta que o modelo esteja disponível **como SQL**. A função `ai_query` faz exatamente isso: chama um endpoint de Model Serving a partir de uma consulta, em lote e com paralelismo gerenciado.

Embrulhando o `ai_query` em uma **função do Unity Catalog**:

- O Genie Agent usa a função como *trusted asset* (doc 04).
- O MCP gerenciado de funções do UC expõe a função como tool (doc 05).
- O Supervisor Agent usa a função como tool `uc_function` (doc 05b).
- O Databricks App chama a função por SQL com o token do usuário (doc 07).
- A governança é a do UC (`EXECUTE`) mais a permissão `CAN QUERY` no endpoint, ambas avaliadas para **quem pergunta**.
- Como a função lê `clientes`, o **row filter por carteira** também vale para o público pontuado: cada usuário só prevê sobre os clientes que pode ver (doc 07).

Esse desenho dispensa o fluxo "CTA no front → gerar SQL → chamar endpoint com SP + Key Vault → polling".

## 3. As funções

Criadas por `src/04_criar_funcoes.py`:

### `prever_sucesso_campanha(...)` → 1 linha

| Parâmetro | Tipo | Obrigatório |
|---|---|---|
| `p_produto` | STRING | sim |
| `p_canal` | STRING | sim |
| `p_segmento`, `p_uf` | STRING | não (NULL = todos) |
| `p_idade_min`, `p_idade_max` | INT | não |
| `p_renda_min`, `p_renda_max`, `p_engajamento_min` | DOUBLE | não |

Retorno: `produto, canal, tamanho_publico, taxa_conversao_prevista, conversoes_esperadas, taxa_conversao_historica, previsao`.

Lógica:

```sql
WITH publico  AS (SELECT * FROM clientes WHERE <filtros recebidos>),
     pontuado AS (SELECT *, ai_query('acme-campaign-success',
                                     named_struct('idade', idade, ..., 'produto', p_produto, 'canal', p_canal),
                                     returnType => 'DOUBLE') AS probabilidade_conversao
                  FROM publico)
SELECT COUNT(*), AVG(probabilidade_conversao), SUM(probabilidade_conversao), <taxa histórica>, <veredito>
```

O veredito compara a taxa prevista com a taxa histórica de campanhas com o **mesmo produto e canal**:

- **Sucesso provável:** taxa prevista ≥ 110% da histórica.
- **Em linha com o histórico:** entre 90% e 110%.
- **Baixa chance:** abaixo de 90%.

### `pontuar_publico_campanha(..., p_top_n)` → N linhas

Recebe os mesmos filtros e devolve os `p_top_n` clientes com maior probabilidade. É a lista de disparo da campanha. Os nomes passam pela máscara de `clientes.nome`.

### `prever_sucesso_campanha_json(...)` → JSON

Versão **escalar** da previsão, para as tools `uc_function` do Supervisor e para o UC Functions MCP, que funcionam melhor com funções escalares.

### Funções de identidade (task `aplicar_seguranca`)

| Função | Retorno | Uso |
|---|---|---|
| `quem_sou_eu()` | JSON `{usuario, ufs_carteira, clientes_visiveis}` | *Whoami* governado: prova qual identidade chegou ao Unity Catalog (MCP, Supervisor, App) |
| `minha_carteira()` | Tabela com as mesmas colunas | SQL function dos dois Genie Agents |

## 4. Teste no SQL Editor

```sql
SELECT * FROM <catalog>.<schema>.prever_sucesso_campanha(
  p_produto => 'Investimento CDB', p_canal => 'WhatsApp', p_segmento => 'Prime', p_uf => 'SP');

SELECT * FROM <catalog>.<schema>.pontuar_publico_campanha(
  p_produto => 'Seguro de Vida', p_canal => 'Gerente', p_idade_min => 45, p_top_n => 10);

SELECT <catalog>.<schema>.quem_sou_eu();
```

> **Dica:** `ai_query` não funciona em SQL Warehouse *classic*. Use um warehouse **serverless**, que também é o recomendado para o Genie, ou um cluster com DBR 15.4+.
