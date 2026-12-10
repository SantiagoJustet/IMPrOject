# Datos del grafo

Origen: `impoengine_grafo_v1_1.ipynb`, a partir de `edges_candidates_v22.csv` (extractor v2.2.5) y
`target_resolution_v1.csv` (resolutor v1.2) sobre la Ley 19.889 (2020).

- `nodes_metadata.parquet`: `norm_id, title, year, thematic_category (vacía), is_active (vacía), url`.
- `edges_relationships.parquet`: `source_id` (norma que actúa), `target_id` (afectada), `relationship_type`
  (DEROGA / MODIFICA / REGLAMENTA), `promulgation_date` (promulgación de la norma que actúa).
- `edges_evidence.csv`: una fila por relación de artículo, con el texto de la nota oficial que la respalda.
- `node_metrics.parquet`: grados, PageRank y conteos por tipo.

Relaciones candidatas: no validadas jurídicamente.
