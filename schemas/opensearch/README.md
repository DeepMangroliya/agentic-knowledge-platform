# OpenSearch definitions

| File | Apply with |
|---|---|
| `chunks-v1.template.json` | `PUT _index_template/chunks-v1` |
| `hybrid-rrf.search-pipeline.json` | `PUT _search/pipeline/hybrid-rrf` |
| `analyzers/legal_synonyms.txt` | Uploaded as an OpenSearch Service package and associated with the domain |

The index template targets OpenSearch 2.19+ (needed for the `score-ranker-processor` RRF pipeline and on-disk vector mode). Each index sets its primary shard count when it is created, using the sizing from `tools/capacity_model`.
