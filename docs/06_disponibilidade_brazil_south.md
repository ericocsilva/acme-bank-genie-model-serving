# 06 - Disponibilidade em Azure Brazil South

Esta página resume quais recursos da demo rodam **100% dentro da região Azure Brazil South** e quais dependem de **Cross-Geo processing**, a opção que permite ao workspace usar modelos de fundação servidos fora da Geo do Brasil. A página também indica as melhores opções que hoje não estão disponíveis de forma nativa na região.

> Consulta feita em novembro/2026 na documentação oficial. Os recursos em Preview/Beta mudam rápido, então revalide nos links antes de decisões de arquitetura.

## Matriz

| Recurso usado na demo | Brazil South | Observação | Fonte |
|---|---|---|---|
| Unity Catalog, Delta, jobs serverless | ✅ Nativo | | [Feature region support](https://learn.microsoft.com/en-us/azure/databricks/resources/feature-region-support) |
| SQL Warehouse serverless | ✅ Nativo | Necessário para o Genie Agent | idem (Serverless availability) |
| **Model Serving de custom model (CPU)** | ✅ Nativo | Endpoint `acme-campaign-success` | idem (Model serving features) |
| **`ai_query` chamando custom model endpoint** | ✅ Nativo | A restrição de Geo só vale para `ai_query` com modelos de fundação | [ai_query](https://learn.microsoft.com/en-us/azure/databricks/sql/language-manual/functions/ai_query) |
| **Genie Agent (chat mode) + SQL functions** | ✅ Nativo | Caminho principal da demo (doc 04) | [Designated services](https://learn.microsoft.com/en-us/azure/databricks/resources/designated-services) |
| **Managed MCP: Genie Agent e funções UC** | ✅ Public Preview | Exige o preview *Managed MCP Servers* no workspace | [Databricks-provided MCPs](https://learn.microsoft.com/en-us/azure/databricks/agents/mcp-tools/built-in-mcp-services) |
| Foundation Model APIs pay-per-token (LLM orquestrador do notebook MCP) | ⚠️ Só com Cross-Geo | Alternativas nativas: provisioned throughput ou external model (ex.: Azure OpenAI em `brazilsouth`) via Unity Gateway | Feature region support (⥂) |
| Foundation Model APIs provisioned throughput | ✅ Nativo | Custo fixo por hora | idem |
| **Supervisor Agent (Agent Bricks)** | ⚠️ Só com Cross-Geo | A documentação também o marca como *legacy*: "not recommended for new systems" | Feature region support (Agent features); [Supervisor Agent](https://learn.microsoft.com/en-us/azure/databricks/generative-ai/agent-bricks/multi-agent-supervisor) |
| Genie Agent em **Agent mode** (UI e API) | ⚠️ Só com Cross-Geo | Usa modelos de fundação servidos fora da Geo | Designated services |
| **Genie One** (chat e MCP `system.ai.genie_one_mcp`) | ⚠️ Só com Cross-Geo | "Chat in Genie One" usa Anthropic on Databricks; na Geo Brasil aparece como *Available\** (Cross-Geo). O MCP em si é GA | [Designated services](https://learn.microsoft.com/en-us/azure/databricks/resources/designated-services); [Genie One MCP](https://learn.microsoft.com/en-us/azure/databricks/agents/mcp-tools/genie-mcp) |
| **Databricks Apps** + user authorization | ✅ Nativo (user authorization em Public Preview) | Caminho D (doc 07) | Feature region support (Serverless) |
| **Unity Gateway** (MCPs `system.ai`) | ✅ Nativo | Governa o Genie One MCP; as MCPs seguem a disponibilidade de Custom Model Serving | Feature region support (Model Serving) |
| Conectores MCP dentro do Genie Agent (Beta) | ⚠️ Só com Cross-Geo | Só rodam em Agent mode. Os conectores são fixos (Slack, Gmail, M365, GitHub...); não aceitam MCP customizado nem função UC | [External tools](https://learn.microsoft.com/en-us/azure/databricks/genie-agents/external-tools) |

## O que isso significa para cada caminho da demo

| Caminho | Funciona em Brazil South sem Cross-Geo? |
|---|---|
| **A. Genie Agent + função SQL com `ai_query`** (doc 04) | ✅ Sim. Tudo é nativo. |
| **B. Agente próprio consumindo Genie MCP + MCP de funções UC** (doc 05) | ✅ Sim, desde que o LLM orquestrador seja um endpoint de provisioned throughput ou um external model na região. Com pay-per-token, precisa de Cross-Geo. |
| **C. Supervisor Agent** (doc 05b) | ⚠️ Só com Cross-Geo habilitado. |
| **D. Databricks App com a identidade do usuário** (doc 07) | ✅ Sim no modo *"Orquestrador MCP sem Genie One"*, com LLM provisioned throughput ou external model na região. Os modos Genie One e Supervisor exigem Cross-Geo. |

## A melhor opção que não está disponível de forma nativa

A experiência mais simples para o time de CRM seria um **agente low-code**. Ele orquestraria o Genie em **Agent mode**, com raciocínio multi-etapas, e chamaria o modelo de campanha como uma tool. Isso pode ser feito de duas formas:

1. **Supervisor Agent** com uma tool `genie_space` e uma tool `uc_function` (ou `serving_endpoint`). Está implementado no job (task `criar_supervisor`) e descrito no doc 05b. Em Brazil South exige Cross-Geo, e a Databricks recomenda usar Genie Agents em novos projetos.
2. **Genie Agent em Agent mode** acessado pela API REST do Agent mode. Também exige Cross-Geo e está em Beta.
3. **Genie One** (UI ou MCP `system.ai.genie_one_mcp`) como porta de entrada única, escolhendo entre os Genie Agents especialistas (doc 08). Exige Cross-Geo.

O que roda **sem** Cross-Geo e entrega quase a mesma experiência é o **caminho D no modo "sem Genie One"**: um Databricks App com a identidade do usuário. O LLM orquestrador fica em provisioned throughput ou em um external model na região e chama os Genie Agents especialistas (chat mode, nativo) e o modelo (docs 07 e 08).

### Como habilitar o Cross-Geo processing

- Segundo a documentação, o Cross-Geo vem **ligado por padrão** em workspaces fora dos EUA e da UE que **não** usam o *compliance security profile*.
- Para verificar, vá em **Account console → Workspaces → (workspace) → Security and compliance** e confira a opção *"Enforce data processing within workspace Geography for Designated Services"*. Se ela estiver **ativa**, o Cross-Geo está **desligado**.
- A decisão de ligar o Cross-Geo é de compliance: os prompts e os dados enviados ao LLM podem ser processados fora do Brasil. Ver [Databricks Geos](https://learn.microsoft.com/en-us/azure/databricks/resources/databricks-geos).

## Sobre o workspace da demo

O workspace usado para gravar esta demo fica em **Azure Central US**. Mesmo assim, a demo usa **apenas recursos disponíveis em Brazil South**. Os itens marcados ⚠️ estão isolados em etapas opcionais:

- O Supervisor é controlado pela variável `create_supervisor`.
- O endpoint do LLM do notebook MCP é configurável no widget `llm_endpoint`. No app, use a variável `llm_endpoint`.
- O Genie One é uma tool opcional do orquestrador (`usar_genie_one=False` ou o modo "sem Genie One" no app).

Para rodar em um workspace Brazil South sem Cross-Geo, use o target `brazil` do bundle (`create_supervisor: "false"`). Ver doc 01.
