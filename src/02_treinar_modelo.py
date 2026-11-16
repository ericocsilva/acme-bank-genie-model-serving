"""Treina o modelo de propensão (sucesso de campanha) e registra no Unity Catalog.

O modelo recebe o perfil do cliente + produto + canal da campanha e devolve a
probabilidade de conversão. Fica registrado como
<catalog>.<schema>.modelo_sucesso_campanha com o alias "champion".
"""
import sys

import mlflow
import numpy as np
import pandas as pd
from mlflow.models import infer_signature
from pyspark.sql import SparkSession
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder

catalog, schema = sys.argv[1], sys.argv[2]
spark = SparkSession.builder.getOrCreate()
MODEL_NAME = f"{catalog}.{schema}.modelo_sucesso_campanha"

NUMERICAS = ["idade", "renda_mensal", "score_credito", "tempo_relacionamento_meses", "qtd_produtos",
             "engajamento_digital", "possui_cartao", "possui_investimento", "possui_seguro"]
CATEGORICAS = ["segmento", "canal_preferido", "produto", "canal"]
FEATURES = NUMERICAS + CATEGORICAS

df = spark.sql(f"""
    SELECT c.idade, c.renda_mensal, c.score_credito, c.tempo_relacionamento_meses, c.qtd_produtos,
           c.engajamento_digital, c.possui_cartao, c.possui_investimento, c.possui_seguro,
           c.segmento, c.canal_preferido, h.produto, h.canal, h.converteu
    FROM `{catalog}`.`{schema}`.historico_contatos h
    JOIN `{catalog}`.`{schema}`.clientes c USING (id_cliente)
""").toPandas()
X, y = df[FEATURES], df["converteu"]
X_tr, X_te, y_tr, y_te = train_test_split(X, y, test_size=0.2, random_state=7, stratify=y)


class ModeloSucessoCampanha(mlflow.pyfunc.PythonModel):
    """Devolve apenas a probabilidade de conversão (coluna única DOUBLE)."""

    def __init__(self, pipeline):
        self.pipeline = pipeline

    def predict(self, context, model_input: pd.DataFrame, params=None):
        proba = self.pipeline.predict_proba(model_input[FEATURES])[:, 1]
        return pd.Series(np.round(proba, 6), name="probabilidade_conversao")


pipeline = Pipeline([
    ("prep", ColumnTransformer([
        ("cat", OneHotEncoder(handle_unknown="ignore"), CATEGORICAS),
    ], remainder="passthrough")),
    ("clf", HistGradientBoostingClassifier(max_iter=250, learning_rate=0.06, max_leaf_nodes=31, random_state=7)),
])

mlflow.set_registry_uri("databricks-uc")
user = spark.sql("SELECT current_user()").first()[0]
mlflow.set_experiment(f"/Users/{user}/acme-bank-sucesso-campanha")

with mlflow.start_run(run_name="hgb_sucesso_campanha") as run:
    pipeline.fit(X_tr, y_tr)
    auc = roc_auc_score(y_te, pipeline.predict_proba(X_te)[:, 1])
    mlflow.log_metric("auc_teste", auc)
    mlflow.log_params({"modelo": "HistGradientBoostingClassifier", "linhas_treino": len(X_tr)})
    wrapper = ModeloSucessoCampanha(pipeline)
    exemplo = X_te.head(5)
    assinatura = infer_signature(exemplo, wrapper.predict(None, exemplo))
    info = mlflow.pyfunc.log_model(
        name="model",
        python_model=wrapper,
        signature=assinatura,
        input_example=exemplo,
        pip_requirements=["scikit-learn==1.5.2", "pandas", "numpy", "mlflow"],
        registered_model_name=MODEL_NAME,
    )
    print(f"AUC teste: {auc:.3f}")

client = mlflow.MlflowClient()
versao = info.registered_model_version
client.set_registered_model_alias(MODEL_NAME, "champion", versao)
client.update_registered_model(
    MODEL_NAME,
    description="ACME Bank - propensão de conversão de um cliente em uma campanha (produto + canal).",
)
print(f"Registrado {MODEL_NAME} v{versao} (alias champion)")
