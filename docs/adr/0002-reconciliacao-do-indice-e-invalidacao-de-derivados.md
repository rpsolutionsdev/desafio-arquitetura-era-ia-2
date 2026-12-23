# 0002. Reconciliar chunks órfãos no índice e invalidar caches derivados por empresa

Status: aceita
Data: 2026-12-23
Nível: software

## Contexto

No **INC-03**, o RH da Padaria Estrela removeu o documento `auxilio-academia` via `DELETE /admin/documents/auxilio-academia` (`200 OK`), que deixou de aparecer em `GET /admin/documents`. Apesar disso, colaboradores continuaram recebendo `"O auxílio academia é de R$ 80,00 por mês..."` tanto em perguntas já feitas (`"origin": "exact_cache"`) quanto em formulações inéditas (`"origin": "model"`).

A investigação em `app/assistant/knowledge.py` e no Postgres revelou duas falhas no ciclo de vida de estado derivado:

1. `knowledge.reindex(tenant_id)` iterava apenas sobre os documentos presentes em `documents`, atualizando hashes divergentes, mas nunca removia de `chunks` os `doc_id` que haviam sido excluídos de `documents` (`2` chunks órfãos de `auxilio-academia` permaneceram indexados).
2. Nem a exclusão (`DELETE /admin/documents/{doc_id}`) nem a atualização (`POST /admin/documents`) invalidavam os registros de `answer_cache` e `semantic_cache` derivados da base documental anterior daquela empresa.

## Opções consideradas

1. **Apagar chunks do `doc_id` no `DELETE` e invalidar apenas entradas de cache cujo JSON `sources` cite `doc_id`:** falha quando uma pergunta feita antes da publicação de um novo documento cacheou `"Não encontrei..."` (`sources: []`), ou quando a similaridade semântica recupera respostas correlatas, além de não tornar `reindex` autossuficiente/idempotente.
2. **Recriar todo o índice de todos os documentos da empresa a cada alteração e limpar caches globalmente:** desperdiça chamadas de embedding para documentos inalterados e apaga desnecessariamente o cache de outras empresas clientes.
3. **Tornar `reindex(tenant_id)` uma reconciliação completa de conjunto (removendo chunks órfãos `indexed - active`) e invalidar todos os caches de resposta (`answer_cache` e `semantic_cache`) apenas do `tenant_id` afetado quando houver mudanças:** mantém reuso de embeddings dos documentos `unchanged`, elimina chunks órfãos de forma idempotente e limpa todo estado de cache derivado da empresa modificada.

## Decisão

Adotamos a **Opção 3** em `app/assistant/knowledge.py` e `app/assistant/cache.py`:

1. `reindex(tenant_id)` calcula `removed_ids = sorted(set(indexed.keys()) - active_doc_ids)` e executa `DELETE FROM chunks WHERE tenant_id = %s AND doc_id = %s` para cada documento removido, mantendo o skip por `content_hash` nos documentos inalterados.
2. Sempre que `summary["indexed"]` ou `summary["removed"]` não for vazio, `reindex(tenant_id)` invoca `cache.invalidate_tenant(tenant_id)`, executando `DELETE FROM answer_cache WHERE tenant_id = %s` e `DELETE FROM semantic_cache WHERE tenant_id = %s`.

## Consequências

- **Positivas:** `reindex` passa a ser idempotente para criação, atualização e remoção; nenhuma resposta antiga ou documento revogado sobrevive no índice ou nos caches; o cache das demais empresas permanece intacto.
- **Negativas / Trade-offs:** qualquer publicação ou revogação de documento pelo RH de uma empresa esvazia o cache de políticas daquela empresa, gerando *cache miss* na primeira pergunta subsequente de cada tema (trade-off adequado porque mutações de política de RH são eventos administrativos pouco frequentes comparados ao volume de leitura).

## Evidência

- **Incidente relacionado:** [INC-03](../incidents/INC-03.md).
- **Itens da suíte que comprovam a decisão:**
  - `inc03-revogacao-remove-trechos-e-invalida-cache`
  - `inc03-atualizacao-documento-substitui-resposta-em-cache`
