"""Publica (ou atualiza) o endpoint de Model Serving com a versão "champion".

Custom model em CPU, tamanho Small, com scale-to-zero (disponível em Azure
Brazil South). Idempotente: cria na primeira execução e atualiza nas próximas.
"""
import sys
import time

from databricks.sdk import WorkspaceClient
from databricks.sdk.service.serving import (
    EndpointCoreConfigInput,
    EndpointStateReady,
    ServedEntityInput,
)

catalog, schema, endpoint = sys.argv[1], sys.argv[2], sys.argv[3]
model_name = f"{catalog}.{schema}.modelo_sucesso_campanha"
w = WorkspaceClient()

versao = w.model_versions.get_by_alias(model_name, "champion").version
entidade = ServedEntityInput(
    name="sucesso-campanha",
    entity_name=model_name,
    entity_version=str(versao),
    workload_size="Small",
    scale_to_zero_enabled=True,
)

existentes = {e.name for e in w.serving_endpoints.list()}
if endpoint in existentes:
    print(f"Atualizando endpoint {endpoint} -> {model_name} v{versao}")
    w.serving_endpoints.update_config(name=endpoint, served_entities=[entidade])
else:
    print(f"Criando endpoint {endpoint} -> {model_name} v{versao}")
    w.serving_endpoints.create(
        name=endpoint,
        config=EndpointCoreConfigInput(name=endpoint, served_entities=[entidade]),
    )

# Aguarda até 40 min: a primeira publicação constrói o container do modelo.
inicio = time.time()
while True:
    ep = w.serving_endpoints.get(endpoint)
    pronto = ep.state.ready == EndpointStateReady.READY
    atualizando = ep.state.config_update and ep.state.config_update.value.startswith("IN_PROGRESS")
    print(f"[{int(time.time() - inicio)}s] ready={ep.state.ready} config_update={ep.state.config_update}")
    if pronto and not atualizando:
        break
    if ep.state.config_update and ep.state.config_update.value == "UPDATE_FAILED":
        raise RuntimeError(f"Falha ao publicar o endpoint {endpoint}; veja os build logs na UI de Serving.")
    if time.time() - inicio > 2400:
        raise TimeoutError(f"Endpoint {endpoint} não ficou pronto em 40 minutos.")
    time.sleep(30)

# Teste rápido de inferência
resp = w.serving_endpoints.query(
    name=endpoint,
    dataframe_records=[{
        "idade": 38, "renda_mensal": 14500.0, "score_credito": 780, "tempo_relacionamento_meses": 96,
        "qtd_produtos": 4, "engajamento_digital": 82.0, "possui_cartao": 1, "possui_investimento": 0,
        "possui_seguro": 0, "segmento": "Prime", "canal_preferido": "WhatsApp",
        "produto": "Investimento CDB", "canal": "WhatsApp",
    }],
)
print("Predição de teste:", resp.predictions)
