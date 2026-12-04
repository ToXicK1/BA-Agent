# 0005 Retrieval without a vector extension
Status: accepted

Chunks are ranked with BM25, plus cosine similarity when an embedding model is configured. Ranking runs in process over one project's chunks. This works identically on SQLite and PostgreSQL. Revisit (pgvector) if a project exceeds about 50,000 chunks.
