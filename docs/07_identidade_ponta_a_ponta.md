# 07 - Identidade ponta a ponta (on-behalf-of-user)

**Problema:** o front atual chama o Genie Agent e o endpoint do modelo com um **service principal** (SP + Key Vault). Todo mundo vê os mesmos dados. A auditoria registra o SP, e não o analista. Row filters e máscaras do Unity Catalog não diferenciam usuários.

**Objetivo:** a identidade do analista deve atravessar **todas** as camadas, do front até a linha da tabela e a chamada ao modelo:

```text
Analista ──► Databricks App ──► LLM orquestrador (Model Serving)
 (SSO)        user authorization      │
              x-forwarded-access-token├──► Genie One MCP ─────────┐
                                      ├──► Genie Agent MCP ───────┼──► SQL com row filter + máscara (current_user())
                                      ├──► UC Functions MCP ──────┘        └──► ai_query ──► Model Serving (CAN QUERY do usuário)
                                      └──► Supervisor Agent ──► Genie Agents / funções (como o usuário)
```

Em nenhuma etapa entra um service principal. O que o usuário pode ver é decidido no Unity Catalog, e cada consulta fica registrada no nome dele.

## 1. Conceitos

| Termo | O que é |
|---|---|
| **User authorization** (antes "OBO") | O Databricks App recebe o token do usuário logado no header `x-forwarded-access-token` |
| **Escopos** (`user_api_scopes`) | Limitam o que o app pode fazer com o token do usuário. O token é reduzido aos escopos declarados, mesmo que o usuário tenha mais permissões |
| **App authorization** | O app usa o service principal dele. Serve para recursos compartilhados. Esta demo **não** usa esse modo para dados |
| **Row filter / column mask** | Funções do Unity Catalog avaliadas a cada consulta com o `current_user()` de quem pergunta |
| **Genie Agent** | Executa o SQL no warehouse com a credencial de compute do autor, mas **avalia o acesso aos dados como o usuário final** |

## 2. O que a demo cria (task `aplicar_seguranca`)

`src/04b_seguranca_carteira.py` deixa a identidade **visível nos dados**:

| Objeto | Função |
|---|---|
| `acesso_carteira` | Mapeamento `principal → UF` (`*` = todas). O principal pode ser um usuário, um service principal ou um **grupo** |
| `filtro_carteira(uf)` | Row filter em `clientes`: cada usuário só vê as UFs da sua carteira |
| `mascarar_nome(nome)` | Column mask em `clientes.nome`: quem não tem acesso total vê só o primeiro nome |
| `quem_sou_eu()` | Função escalar que devolve o JSON `{usuario, ufs_carteira, clientes_visiveis}`. É o *whoami* governado: roda `current_user()` **dentro** do Unity Catalog |
| `minha_carteira()` | A mesma informação como *table function*, registrada nos dois Genie Agents |

O dono da demo recebe `*`. Para demonstrar dois usuários diferentes, informe um principal restrito:

```bash
databricks bundle deploy --profile acme \
  --var="principal_restrito=gerente.rj@acmebank.com.br" --var="uf_restrita=RJ"
databricks bundle run acme_setup --only "aplicar_seguranca+" --profile acme
```

Com esse principal, o script também concede os grants mínimos: `USE CATALOG`, `USE SCHEMA`, `SELECT` nas três tabelas, `EXECUTE` nas funções, `CAN QUERY` no endpoint e `CAN RUN` nos dois Genie Agents.

> Em produção, mapeie **grupos** (`gerentes-rj`, `gerentes-sp`) em `acesso_carteira`. O filtro usa `is_account_group_member()`, então novos gerentes herdam a carteira sem alterar a tabela.

Como as funções de previsão leem `clientes`, o filtro vale também para o **público enviado ao modelo**. Por exemplo, um gerente do RJ que pede "clientes Prime" recebe a previsão só do público Prime do RJ.

## 3. O Databricks App (caminho D)

`apps/acme_crm_assistente/` é publicado pelo bundle (`resources/app.yml`):

```yaml
resources:
  apps:
    acme_assistente:
      name: ${var.app_name}
      source_code_path: ../apps/acme_crm_assistente
      user_api_scopes:
        - model-serving   # LLM orquestrador e endpoint do Supervisor
        - genie           # Genie Agents (API e MCP /api/2.0/mcp/genie/...)
        - ai-gateway      # Genie One MCP (system.ai.genie_one_mcp, Unity Gateway)
        - sql             # funções UC pela Statement Execution API
```

### Dois limites de escopo encontrados no teste

| Recurso | Escopo exigido | Aceito em Apps? | Solução na demo |
|---|---|---|---|
| UC Functions MCP (`/api/2.0/mcp/functions/...`) | `unity-catalog` | ❌ (`not a valid scope`) | O app chama as **mesmas funções** por SQL: `SELECT quem_sou_eu()` na Statement Execution API, com parâmetros nomeados (escopo `sql`). O usuário precisa de **CAN USE** no warehouse |
| API do Supervisor (`/api/2.1/supervisor-agents`) | `supervisor-agents` | ❌ | O job aplica a tag `acme_supervisor=<nome>` no endpoint do Supervisor, e o app acha o endpoint pela tag (escopo `model-serving`) |

Fora do Apps (notebook, CLI, token federation), o UC Functions MCP funciona normalmente. O notebook do doc 08 o usa.

Note que o app **não declara recursos** (`resources:`) para o service principal dele. Sem o token do usuário, ele não acessa nada.

O ponto central do código (`app.py`):

```python
def cliente_do_usuario(request: Request) -> WorkspaceClient:
    token = request.headers.get("x-forwarded-access-token")
    if token:
        # auth_type="pat" faz o SDK usar exatamente este token,
        # e não as credenciais do service principal do app.
        return WorkspaceClient(host=HOST, token=token, auth_type="pat")
    if os.environ.get("DATABRICKS_APP_NAME"):
        # Dentro do Apps, sem token = user authorization desligada.
        # Falhar é melhor do que cair em silêncio no service principal.
        raise HTTPException(403, "Token do usuário ausente...")
    return WorkspaceClient()  # execução local: perfil da CLI
```

Três regras que o código segue:

1. **Leia o token dentro da requisição**, nunca na inicialização do app: o token só existe enquanto há um usuário fazendo a chamada.
2. **Um `WorkspaceClient` por usuário/requisição.** Nunca guarde o cliente em uma variável global.
3. **Não caia no service principal sem avisar.** Se o token faltar, o app deve falhar. Caso contrário, ele devolve respostas que parecem normais, mas com a identidade errada.

### Deploy e teste

```bash
databricks bundle deploy --profile acme
databricks bundle run acme_assistente --profile acme      # publica o código e inicia o app
databricks apps get acme-crm-assistente --profile acme    # URL e effective_user_api_scopes
```

1. Abra a URL do app e aceite a tela de consentimento dos escopos. Ela aparece uma vez por usuário e por conjunto de escopos.
2. O painel **Identidade ponta a ponta** mostra a identidade em três camadas:

   | Camada | Fonte | Dono da demo | Gerente RJ |
   |---|---|---|---|
   | O que o app recebe | header `x-forwarded-email` | `voce@...` | `gerente.rj@...` |
   | O que a plataforma vê | `current_user.me()` com o token | `voce@...` | `gerente.rj@...` |
   | O que o Unity Catalog vê | `quem_sou_eu()` via SQL, com o token do usuário | `{"ufs_carteira":"*","clientes_visiveis":20000}` | `{"ufs_carteira":"RJ","clientes_visiveis":2414}` |

No mesmo exemplo, "clientes Prime" são 2.377 para o dono da demo e 260 para o gerente do RJ.

3. Faça a mesma pergunta com os dois usuários, por exemplo *"Quantos clientes Prime tenho e qual a previsão de Investimento CDB via WhatsApp para eles?"*. O tamanho do público, as conversões esperadas e os nomes (mascarados) mudam. O SQL e o código são os mesmos.
4. Comprove na auditoria: **Query History** do warehouse e a aba **Monitoring** do Genie Agent mostram cada consulta no nome do usuário, e não do app. A tabela `system.access.audit` registra o mesmo.

> **Pré-requisitos:** o workspace admin precisa habilitar **user authorization** para Apps (Public Preview). Depois de habilitar pela primeira vez, reinicie os apps existentes. Se o admin restringiu os escopos permitidos (`allowedAppsUserApiScopes`), inclua os quatro acima.

### Execução real (App, modo Orquestrador)

**Pergunta:** *Quem sou eu e qual a minha carteira? E qual a previsão de Investimento CDB via WhatsApp para clientes Prime?*

```text
origem do token: user authorization (x-forwarded-access-token)
→ quem_sou_eu {}                                         [0,5 s]
← {"usuario":"<você>","ufs_carteira":"*","clientes_visiveis":20000}
→ prever_sucesso_campanha {"p_produto":"Investimento CDB","p_canal":"WhatsApp","p_segmento":"Prime"}   [19,7 s]
← {"tamanho_publico":2377,"taxa_conversao_prevista":0.1435,"conversoes_esperadas":341.0,"taxa_conversao_historica":0.1013,...}
```

Os outros modos foram testados no app com o mesmo token: Genie One (escolheu o Genie Agent de Carteira, ~39 s), orquestrador sem Genie One (`consultar_genie_carteira`, ~30 s) e Supervisor (`quem_sou_eu` + `genie_carteira`, ~37 s).

## 4. Identidade nos outros caminhos

| Caminho | Como a identidade chega ao Unity Catalog |
|---|---|
| **A. UI do Genie Agent** | O usuário logado. O Genie avalia acesso aos dados como o usuário final |
| **B. Notebook MCP** | O token de quem executa o notebook (`w.config.authenticate()`) |
| **C. Supervisor Agent** | O Supervisor chama cada sub-agente e função **como o usuário que invocou o endpoint**. O usuário precisa de acesso a cada sub-agente (CAN RUN, EXECUTE), senão a tool falha para ele |
| **D. Databricks App** | `x-forwarded-access-token`, reduzido aos `user_api_scopes` |
| **Front próprio fora da Databricks** | Troque o token do seu IdP (Entra ID) por um token Databricks do mesmo usuário com **OAuth token federation** (`/oidc/v1/token`, `grant_type=token-exchange`). Daí em diante, o fluxo é igual ao do app |

Para o fluxo atual do banco (front próprio + SP), o passo equivalente é substituir o token do SP pelo token do usuário obtido por **token federation**. Os servidores MCP e o Genie aceitam qualquer token Databricks no header `Authorization: Bearer`.

## 5. Erros comuns

| Sintoma | Causa |
|---|---|
| Painel mostra o e-mail certo, mas `quem_sou_eu` falha com `PERMISSION_DENIED` | Falta `EXECUTE` na função ou `USE SCHEMA` para o usuário |
| Público da previsão = 0 para um usuário | A carteira dele não tem a UF pedida (comportamento esperado do row filter) |
| `Token do usuário ausente` | User authorization não habilitada no workspace, ou o app não foi reiniciado depois |
| Chamada ao Genie One retorna 403 | Falta `EXECUTE` em `system.ai.genie_one_mcp` (doc 08) ou o escopo `ai-gateway` |
| Os escopos mudaram, mas o app continua com os antigos | Aguarde ~5 min e limpe os cookies do domínio do app; o navegador reaproveita o token anterior |
