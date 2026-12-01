# Diagramas

As imagens são geradas a partir das fontes Mermaid em `src/`. Edite a fonte e regenere o PNG, em vez de editar a imagem.

| Imagem | Fonte | Usada em |
|---|---|---|
| `arquitetura.png` | `src/arquitetura.mmd` | README |
| `job_setup.png` | `src/job_setup.mmd` | doc 01 |
| `identidade_obo.png` | `src/identidade_obo.mmd` | doc 07 |
| `orquestrador_especialistas.png` | `src/orquestrador_especialistas.mmd` | doc 08 |

Para regenerar, use o [Mermaid CLI](https://github.com/mermaid-js/mermaid-cli) (`npm install -g @mermaid-js/mermaid-cli`):

```bash
cd docs/images
for f in src/*.mmd; do mmdc -i "$f" -o "$(basename "$f" .mmd).png" -b white -s 2 -w 1600; done
```
