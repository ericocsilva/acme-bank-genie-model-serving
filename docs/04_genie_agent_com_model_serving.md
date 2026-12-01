# 04 - Caminho A: Genie Agent chamando o Model Serving

**Ideia central:** o Genie Agent não precisa "saber" chamar um endpoint. Ele só precisa de uma **função SQL confiável** (*SQL function / trusted asset*) que faça isso. Quando a pergunta pede uma previsão, o Genie traduz o público descrito em linguagem natural para os parâmetros da função e a executa. A função chama o modelo via `ai_query`.

```text
"Preveja o sucesso de CDB via WhatsApp para clientes Prime de SP"
        │
        ▼
Genie Agent ──► SELECT * FROM prever_sucesso_campanha(p_produto => 'Investimento CDB',
                                                      p_canal   => 'WhatsApp',
                                                      p_segmento=> 'Prime', p_uf => 'SP')
                         │
                         └─► ai_query('acme-campaign-success', ...)  ──► Model Serving
```

## 1. Como o Genie Agent foi configurado

`src/05_criar_genie_agent.py` cria dois Genie Agents especialistas pela API do Genie. Este doc usa o **"ACME CRM - Campanhas"**, que chama o modelo. O **"ACME CRM - Carteira e Relacionamento"** (perfil, penetração de produtos e cross-sell, sem previsão) é usado nos docs 07 e 08.

O agente de Campanhas tem:

| Item | Conteúdo |
|---|---|
| Tabelas | `clientes`, `campanhas`, `historico_contatos` (com *joins* declarados) |
| **SQL functions** | `prever_sucesso_campanha`, `pontuar_publico_campanha`, `minha_carteira` (identidade, doc 07) |
| Instruções | Quando usar cada função, como mapear "jovens", "alta renda" e "clientes digitais" para filtros, e o que mostrar na resposta |
| Exemplos de SQL | Uma chamada de cada função e uma consulta histórica |
| Perguntas sugeridas | 4 perguntas de demo |

O trecho que liga o Genie ao modelo, dentro de `serialized_space.instructions`:

```json
"sql_functions": [
  {"id": "...401", "identifier": "<catalog>.<schema>.prever_sucesso_campanha"},
  {"id": "...402", "identifier": "<catalog>.<schema>.pontuar_publico_campanha"}
]
```

Para fazer o mesmo pela UI: **Genie Agent → Configure → Instructions → SQL Queries & Functions → Add → SQL function**.

## 2. Roteiro da demo (UI)

Abra a URL impressa pela task `criar_genie_agent` (`.../genie/rooms/<id>`) e faça as perguntas abaixo, em ordem.

| # | Pergunta | O que mostrar |
|---|---|---|
| 1 | *Quais produtos e canais tiveram a maior taxa de conversão nas campanhas passadas?* | Genie "normal": SQL nas tabelas históricas |
| 2 | *Qual a previsão de sucesso de uma campanha de Investimento CDB via WhatsApp para clientes Prime de SP?* | O Genie chama `prever_sucesso_campanha`. Abra **Show code** e mostre a chamada da função. O modelo pontua cada cliente do público |
| 3 | *E se for pelo Email?* | Follow-up na mesma conversa: só troca o canal e compara com a resposta anterior |
| 4 | *Monte um público de clientes digitais com renda acima de 15 mil e preveja o sucesso de Cartão Platinum por Push App* | Tradução de termos de negócio ("digitais", "renda acima de 15 mil") para parâmetros |
| 5 | *Liste os 20 melhores clientes acima de 45 anos para uma campanha de Seguro de Vida pelo Gerente* | `pontuar_publico_campanha`: a lista de disparo, já ordenada pelo modelo |
| 6 | *Quem sou eu e qual a minha carteira?* | `minha_carteira()`: o Genie avalia os dados **como o usuário logado**. Repita com um usuário restrito (doc 07) e compare o tamanho do público e os nomes mascarados |

### Resultado de referência

Saída real do workspace da demo (dados fictícios, semente fixa):

**Pergunta 2:** *Qual a previsão de sucesso de uma campanha de Investimento CDB via WhatsApp para clientes Prime de SP?*

SQL gerado pelo Genie:

```sql
SELECT * FROM `<catalog>`.`<schema>`.`prever_sucesso_campanha`(
  p_produto => 'Investimento CDB', p_canal => 'WhatsApp', p_segmento => 'Prime', p_uf => 'SP',
  p_idade_min => NULL, p_idade_max => NULL, p_renda_min => NULL, p_renda_max => NULL, p_engajamento_min => NULL)
```

| produto | canal | tamanho_publico | taxa_conversao_prevista | conversoes_esperadas | taxa_conversao_historica | previsao |
|---|---|---|---|---|---|---|
| Investimento CDB | WhatsApp | 711 | 0.1402 | 99.7 | 0.1013 | Sucesso provável: acima do histórico |

**Pergunta 5:** *Liste os 10 melhores clientes acima de 45 anos para uma campanha de Seguro de Vida pelo Gerente.* O Genie traduziu "acima de 45" para `p_idade_min => 46`:

| id_cliente | nome | segmento | uf | idade | renda_mensal | probabilidade_conversao |
|---|---|---|---|---|---|---|
| 750 | Eduarda Moreira Silva | Exclusive | ES | 50 | 10947.60 | 0.3684 |
| 10447 | Gustavo Moreira Santos | Exclusive | SC | 58 | 7901.85 | 0.3465 |
| 14567 | Carla Gomes Carvalho | Exclusive | RS | 51 | 9628.49 | 0.3424 |
| ... | | | | | | |

Os nomes aparecem completos porque o usuário da gravação tem acesso total (`*`). Um usuário com carteira restrita vê só o primeiro nome (`Eduarda ***`) e só clientes das UFs dele.

A pergunta 2 levou ~30 s de ponta a ponta, com o endpoint já aquecido: o Genie gera o SQL e o warehouse pontua 711 clientes via `ai_query`.

## 3. Usando o mesmo Genie Agent por API (front próprio)

O front próprio pode continuar chamando o Genie Agent pela **Conversation API** (chat mode, nativo em Brazil South). A diferença é que a previsão já volta **na mesma resposta**, sem o passo extra de chamar o endpoint e fazer polling:

```bash
databricks genie start-conversation <space_id> \
  "Preveja o sucesso de Investimento CDB via WhatsApp para clientes Prime de SP" --profile acme
```

O SQL gerado e a tabela de resultado (`taxa_conversao_prevista`, `previsao`, ...) vêm nos *attachments* da mensagem.

## 4. Boas práticas

- **Descrições ricas na função** (`COMMENT`) e nos parâmetros: é com elas que o Genie decide quando e como chamar.
- **Parâmetros com `DEFAULT NULL`** para filtros opcionais: o Genie passa só o que o usuário pediu.
- **Permissões:** quem pergunta precisa de `EXECUTE` nas funções, `CAN QUERY` no endpoint e uma linha em `acesso_carteira` (doc 01, seção 6).
- **Um especialista por domínio:** em vez de um Genie Agent gigante, crie agentes pequenos e bem curados e coloque um orquestrador na frente (doc 08).
- **Custo:** cada pergunta de previsão chama o endpoint uma vez por cliente do público (em lote). Públicos grandes custam mais e demoram mais. Para públicos muito grandes, considere amostragem dentro da função, por exemplo `TABLESAMPLE`, ou pontuações pré-calculadas em batch.
