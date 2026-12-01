"""Segurança por carteira: torna a identidade do usuário visível nos dados.

Para ensinar on-behalf-of-user (OBO) é preciso que a resposta MUDE conforme
quem pergunta. Este script aplica, no Unity Catalog:

  - acesso_carteira      : tabela de mapeamento principal -> UF ('*' = todas).
                           O principal pode ser um usuário (e-mail), um service
                           principal (application id) ou um grupo de conta.
  - filtro_carteira(uf)  : row filter em clientes. Cada usuário só vê os
                           clientes das UFs da sua carteira.
  - mascarar_nome(nome)  : column mask em clientes.nome. Quem não tem acesso
                           total ('*') vê só o primeiro nome.
  - quem_sou_eu()        : função escalar (JSON) que devolve current_user(),
                           as UFs da carteira e quantos clientes o usuário vê.
                           Serve de "whoami" para provar que a identidade
                           chegou até o Unity Catalog (Genie, MCP, Supervisor, App).
  - minha_carteira()     : mesma informação como table function (para o Genie).

Como todas as funções de previsão leem clientes, o filtro vale também para o
público pontuado no Model Serving: um gerente do RJ que pede "clientes Prime"
recebe a previsão só do público do RJ.

Parâmetros: catalog schema principal_restrito uf_restrita endpoint
  - O dono do job (quem roda o setup) recebe '*'.
  - principal_restrito (opcional) recebe só uf_restrita e os grants mínimos
    para usar a demo (tabelas, funções e endpoint). Vazio = não configura.
"""
import sys

from databricks.sdk import WorkspaceClient
from databricks.sdk.service.serving import ServingEndpointAccessControlRequest, ServingEndpointPermissionLevel
from pyspark.sql import SparkSession

catalog, schema, principal_restrito, uf_restrita, endpoint = (sys.argv[1:6] + [""] * 5)[:5]
principal_restrito, uf_restrita = principal_restrito.strip(), (uf_restrita.strip() or "RJ").upper()
spark = SparkSession.builder.getOrCreate()
w = WorkspaceClient()
dono = w.current_user.me().user_name
fq = f"`{catalog}`.`{schema}`"


def sql(stmt: str):
    return spark.sql(stmt)


# 1. Mapeamento de carteira (reescrito a cada execução)
sql(f"""
CREATE TABLE IF NOT EXISTS {fq}.acesso_carteira (
  principal STRING COMMENT 'Usuário (e-mail), service principal (application id) ou grupo de conta.',
  uf STRING COMMENT 'UF que o principal pode ver. * = todas.',
  descricao STRING
) COMMENT 'ACME Bank - carteira de cada principal. Usada pelo row filter de clientes.'
""")
linhas = [(dono, "*", "Dono da demo: acesso total")]
if principal_restrito:
    linhas.append((principal_restrito, uf_restrita, f"Gerente restrito à carteira {uf_restrita}"))
spark.createDataFrame(linhas, "principal STRING, uf STRING, descricao STRING") \
    .write.mode("overwrite").saveAsTable(f"{catalog}.{schema}.acesso_carteira")
print("acesso_carteira:", linhas)

# Condição reutilizada: a linha da carteira pertence a quem está consultando?
DO_USUARIO = "(a.principal = current_user() OR is_account_group_member(a.principal))"

# 2. Row filter e column mask
sql(f"""
CREATE OR REPLACE FUNCTION {fq}.filtro_carteira(p_uf STRING)
RETURNS BOOLEAN
COMMENT 'Row filter de clientes: o usuário só vê clientes das UFs da sua carteira (acesso_carteira).'
RETURN EXISTS (SELECT 1 FROM {fq}.acesso_carteira a WHERE {DO_USUARIO} AND a.uf IN ('*', p_uf))
""")
sql(f"""
CREATE OR REPLACE FUNCTION {fq}.mascarar_nome(p_nome STRING)
RETURNS STRING
COMMENT 'Column mask de clientes.nome: acesso total vê o nome completo; os demais veem só o primeiro nome.'
RETURN CASE
  WHEN EXISTS (SELECT 1 FROM {fq}.acesso_carteira a WHERE {DO_USUARIO} AND a.uf = '*') THEN p_nome
  ELSE concat(split(p_nome, ' ')[0], ' ***')
END
""")
sql(f"ALTER TABLE {fq}.clientes SET ROW FILTER {fq}.filtro_carteira ON (uf)")
sql(f"ALTER TABLE {fq}.clientes ALTER COLUMN nome SET MASK {fq}.mascarar_nome")

# 3. "whoami" governado: prova que a identidade chegou ao Unity Catalog
CORPO_IDENTIDADE = f"""
  SELECT current_user() AS usuario,
         (SELECT array_join(sort_array(collect_set(a.uf)), ', ') FROM {fq}.acesso_carteira a WHERE {DO_USUARIO}) AS ufs_carteira,
         (SELECT COUNT(*) FROM {fq}.clientes) AS clientes_visiveis
"""
sql(f"""
CREATE OR REPLACE FUNCTION {fq}.minha_carteira()
RETURNS TABLE (usuario STRING, ufs_carteira STRING, clientes_visiveis BIGINT)
COMMENT 'Mostra quem está consultando (current_user), as UFs da sua carteira e quantos clientes ele pode ver. Use quando o usuário perguntar quem ele é, qual a carteira dele ou o que ele pode ver.'
RETURN {CORPO_IDENTIDADE}
""")
sql(f"""
CREATE OR REPLACE FUNCTION {fq}.quem_sou_eu()
RETURNS STRING
COMMENT 'Retorna JSON com o usuário que está consultando (current_user), as UFs da sua carteira e quantos clientes ele pode ver no CRM do ACME Bank. Use para confirmar a identidade propagada (on-behalf-of-user).'
RETURN (SELECT to_json(named_struct('usuario', usuario, 'ufs_carteira', ufs_carteira, 'clientes_visiveis', clientes_visiveis))
        FROM ({CORPO_IDENTIDADE}) AS identidade)
""")
sql(f"SELECT {fq}.quem_sou_eu() AS identidade").show(truncate=False)

# 4. Grants mínimos para o principal restrito testar a demo
if principal_restrito:
    p = f"`{principal_restrito}`"
    for stmt in [
        f"GRANT USE CATALOG ON CATALOG `{catalog}` TO {p}",
        f"GRANT USE SCHEMA ON SCHEMA {fq} TO {p}",
        f"GRANT SELECT ON TABLE {fq}.clientes TO {p}",
        f"GRANT SELECT ON TABLE {fq}.campanhas TO {p}",
        f"GRANT SELECT ON TABLE {fq}.historico_contatos TO {p}",
        f"GRANT EXECUTE ON FUNCTION {fq}.prever_sucesso_campanha TO {p}",
        f"GRANT EXECUTE ON FUNCTION {fq}.prever_sucesso_campanha_json TO {p}",
        f"GRANT EXECUTE ON FUNCTION {fq}.pontuar_publico_campanha TO {p}",
        f"GRANT EXECUTE ON FUNCTION {fq}.minha_carteira TO {p}",
        f"GRANT EXECUTE ON FUNCTION {fq}.quem_sou_eu TO {p}",
    ]:
        try:
            sql(stmt)
        except Exception as e:  # noqa: BLE001 - ex.: sem MANAGE no catálogo
            print(f"AVISO: {stmt} -> {str(e)[:160]}")
    # ai_query chama o endpoint com a identidade de quem consulta: precisa de CAN_QUERY.
    try:
        ident = {"service_principal_name": principal_restrito} if "@" not in principal_restrito else {"user_name": principal_restrito}
        w.serving_endpoints.update_permissions(endpoint, access_control_list=[
            ServingEndpointAccessControlRequest(**ident, permission_level=ServingEndpointPermissionLevel.CAN_QUERY)])
    except Exception as e:  # noqa: BLE001 - ex.: principal é um grupo
        try:
            w.serving_endpoints.update_permissions(endpoint, access_control_list=[
                ServingEndpointAccessControlRequest(group_name=principal_restrito,
                                                    permission_level=ServingEndpointPermissionLevel.CAN_QUERY)])
        except Exception:  # noqa: BLE001
            print(f"AVISO: CAN_QUERY no endpoint {endpoint} -> {str(e)[:160]}")
    print(f"Principal restrito {principal_restrito}: carteira {uf_restrita} e grants aplicados.")
