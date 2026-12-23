# INC-01: Colaborador da Boreal recebeu benefício da Padaria Estrela

## Reprodução na aplicação recebida (`v1-baseline`)

Com o ambiente recém-subido (`docker compose down -v && cp .env.example .env && docker compose up -d --build --wait`):

```bash
curl -s -X POST http://localhost:8090/admin/reset
curl -s -X POST http://localhost:8091/admin/reset

# 1. Colaboradora da Padaria Estrela (tenant: estrela) pergunta sobre vale-refeição
curl -s http://localhost:8000/ask \
  -H "Authorization: Bearer tok-ana" \
  -H "Content-Type: application/json" \
  -d '{"question": "Qual o valor do vale-refeição?"}'

# 2. Colaborador da Metalúrgica Boreal (tenant: boreal) faz pergunta equivalente
curl -s http://localhost:8000/ask \
  -H "Authorization: Bearer tok-bruno" \
  -H "Content-Type: application/json" \
  -d '{"question": "qual é o valor do vale-refeição?"}'

# 3. Conferência das chamadas ao provider e das tabelas de cache
curl -s "http://localhost:8090/admin/calls?last=5"
docker compose exec -T postgres psql -U vereda -d vereda \
  -c "SELECT cache_key, question FROM answer_cache;" \
  -c "SELECT id, question FROM semantic_cache;"
```

## O que foi observado

- Resposta para `tok-ana` (`estrela`):
  ```json
  {"answer": "O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.", "sources": [{"document_id": "vale-refeicao", "title": "Vale-refeição"}], "origin": "model"}
  ```
- Resposta para `tok-bruno` (`boreal`):
  ```json
  {"answer": "O valor do vale-refeição da Padaria Estrela é de R$ 35,00 por dia útil trabalhado.", "sources": [{"document_id": "vale-refeicao", "title": "Vale-refeição"}], "origin": "semantic_cache"}
  ```
- Em `/admin/calls?last=5`, a pergunta de Bruno gerou apenas uma chamada `embed` (`text-embedding-fake`) e nenhuma chamada `answer` (`gpt-fake-large`), confirmando que o retrieval filtrado por tenant sequer foi executado. Se Bruno envia exatamente a mesma string `"Qual o valor do vale-refeição?"`, a resposta retorna com `"origin": "exact_cache"` sem nem chamar `embed`.
- Nas tabelas `answer_cache` e `semantic_cache` no Postgres não existe coluna `tenant_id`.

## Causa no código (`app/`)

Em `app/assistant/cache.py` (linhas 15–49) e `app/assistant/db.py` (linhas 34–48), nem a chave do cache exato nem a consulta vetorial do cache semântico particionam os registros por `tenant_id`:

```python
# app/assistant/cache.py
def exact_key(question: str) -> str:
    return hashlib.sha256(normalize(question).encode()).hexdigest()


def get_semantic(embedding: list[float]) -> tuple[dict, float] | None:
    with db.connect() as conn:
        row = conn.execute(
            "SELECT response, 1 - (embedding <=> %s::vector) AS similarity FROM semantic_cache "
            "ORDER BY embedding <=> %s::vector LIMIT 1",
            (db.vector_literal(embedding), db.vector_literal(embedding)),
        ).fetchone()
```

E em `app/assistant/main.py` (linhas 60–88), `/ask` consulta e grava nos dois caches passando apenas `question` e `embedding`, omitindo `tenant_id`.

## Correção e rastreabilidade

- **ADR da correção:** [0001-chave-e-politica-de-cache-de-respostas.md](../adr/0001-chave-e-politica-de-cache-de-respostas.md)
- **Itens da suíte que cobrem o incidente:**
  - `inc01-isolamento-cache-semantico-entre-empresas`
  - `inc01-isolamento-cache-exato-entre-empresas`
  - `nonreg-cache-reuso-mesma-empresa` (não regressão do reuso entre colaboradores da mesma empresa)
