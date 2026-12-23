# INC-03: Benefício revogado ou atualizado continua sendo respondido com valor antigo

## Reprodução na aplicação recebida (`v1-baseline`)

Com o ambiente recém-subido (`docker compose down -v && cp .env.example .env && docker compose up -d --build --wait`):

```bash
# 1. Pergunta antes da revogação (popula caches)
curl -s http://localhost:8000/ask \
  -H "Authorization: Bearer tok-ana" \
  -H "Content-Type: application/json" \
  -d '{"question": "Qual o valor do auxílio academia?"}'

# 2. RH da Estrela revoga o documento
curl -s -X DELETE http://localhost:8000/admin/documents/auxilio-academia \
  -H "Authorization: Bearer tok-rh-estrela"

# 3. Mesma pergunta por outro colaborador (bate no cache)
curl -s http://localhost:8000/ask \
  -H "Authorization: Bearer tok-carlos" \
  -H "Content-Type: application/json" \
  -d '{"question": "Qual o valor do auxílio academia?"}'

# 4. Pergunta com formulação inédita (passa pelo cache e chega ao retrieval/modelo)
curl -s http://localhost:8000/ask \
  -H "Authorization: Bearer tok-ana" \
  -H "Content-Type: application/json" \
  -d '{"question": "Como funciona o auxílio academia da empresa?"}'

# 5. Verificação direta no banco de dados
docker compose exec -T postgres psql -U vereda -d vereda \
  -c "SELECT tenant_id, doc_id, count(*) FROM chunks WHERE tenant_id = 'estrela' GROUP BY tenant_id, doc_id;"
```

## O que foi observado

- A remoção `DELETE /admin/documents/auxilio-academia` retornou `200`:
  ```json
  {"doc_id": "auxilio-academia", "reindex": {"indexed": [], "unchanged": ["ferias", "home-office", "plano-saude", "vale-refeicao"]}}
  ```
- A pergunta repetida de Carlos retornou o benefício revogado via `exact_cache`:
  ```json
  {"answer": "O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.", "sources": [{"document_id": "auxilio-academia", "title": "Auxílio academia"}], "origin": "exact_cache"}
  ```
- A pergunta inédita de Ana **também** retornou o benefício revogado, porém com `"origin": "model"`:
  ```json
  {"answer": "O auxílio academia é de R$ 80,00 por mês, pago junto com o salário.", "sources": [{"document_id": "auxilio-academia", "title": "Auxílio academia"}], "origin": "model"}
  ```
- A consulta SQL confirmou que os `2` chunks de `auxilio-academia` permaneceram órfãos na tabela `chunks` (`estrela | auxilio-academia | 2`). Além disso, ao atualizar um documento existente via `POST /admin/documents`, os chunks são recriados mas os caches derivados (`answer_cache` e `semantic_cache`) mantêm a resposta antiga.

## Causa no código (`app/`)

Há duas falhas combinadas de estado derivado:

1. **Chunks órfãos na remoção (`app/assistant/knowledge.py`, linhas 75–102):** `delete_document` remove a linha apenas de `documents`, e `reindex(tenant_id)` itera somente sobre os documentos presentes em `documents`, nunca removendo de `chunks` os `doc_id` que existiam em `indexed` mas deixaram de existir em `documents`:
   ```python
   # app/assistant/knowledge.py
   documents = conn.execute("SELECT doc_id, title, content, content_hash FROM documents WHERE tenant_id = %s",
                            (tenant_id,)).fetchall()
   indexed = {r[0]: r[1] for r in conn.execute(
       "SELECT DISTINCT doc_id, doc_hash FROM chunks WHERE tenant_id = %s", (tenant_id,)).fetchall()}

   summary = {"indexed": [], "unchanged": []}
   for doc_id, title, content, doc_hash in documents:
       ...
   ```
2. **Ausência de invalidação dos caches derivados (`app/assistant/main.py`, linhas 104–122):** `publish_document` e `revoke_document` alteram a base documental da empresa sem invalidar as respostas derivadas armazenadas em `answer_cache` e `semantic_cache` para aquele `tenant_id`.

## Correção e rastreabilidade

- **ADR da correção:** [0002-reconciliacao-do-indice-e-invalidacao-de-derivados.md](../adr/0002-reconciliacao-do-indice-e-invalidacao-de-derivados.md)
- **Itens da suíte que cobrem o incidente:**
  - `inc03-revogacao-remove-trechos-e-invalida-cache`
  - `inc03-atualizacao-documento-substitui-resposta-em-cache`
