# 0001. Particionar caches por empresa e vedar cache de respostas pessoais

Status: aceita
Data: 2026-12-23
Nível: solução

## Contexto

Dois incidentes de produção expuseram falhas estruturais na arquitetura de cache introduzida em julho de 2026:

- **INC-01:** um colaborador da Metalúrgica Boreal (`tok-bruno`) perguntou `"qual é o valor do vale-refeição?"` minutos após uma colaboradora da Padaria Estrela (`tok-ana`) perguntar `"Qual o valor do vale-refeição?"`, e recebeu a política e o valor (`R$ 35,00`) da Estrela com `"origin": "semantic_cache"`. Nem `exact_key(question)` em `answer_cache` nem a busca vetorial em `semantic_cache` incluíam `tenant_id`.
- **INC-02:** um colaborador (`tok-carlos`, saldo real de `7 dias` no `hr-fake`) perguntou `"Quantos dias de férias eu tenho?"` e recebeu `"18 dias"` (saldo de `tok-ana`) via `"origin": "exact_cache"`. Além disso, quando o RH atualiza `vacation_days`, `salary` ou `benefits` no `hr-fake` (sistema externo fonte de verdade, sem webhook de invalidação para o assistente), respostas cacheadas permanecem obsoletas até mesmo para o próprio colaborador.

Ao mesmo tempo, desligar os caches não é aceitável porque elevaria o custo e a latência de perguntas repetidas sobre políticas corporativas entre colaboradores da mesma empresa.

## Opções consideradas

1. **Incluir `tenant_id` e `employee_id` na chave dos dois caches com TTL curto para perguntas pessoais:** evita vazamento entre colegas, mas continua entregando dados desatualizados durante a janela do TTL logo após uma alteração no `hr-fake`, violando o requisito de consistência imediata com a fonte de verdade.
2. **Desativar o `semantic_cache` ou ambos os caches:** elimina INC-01 e INC-02, mas destrói o reaproveitamento legítimo de perguntas de política dentro da mesma empresa e viola as restrições de arquitetura e custo.
3. **Particionar `answer_cache` e `semantic_cache` por `tenant_id` e aplicar política de bypass total (leitura e escrita) para perguntas pessoais (`hr.is_personal`):** respostas sobre políticas da empresa são cacheadas e compartilhadas apenas entre colaboradores do mesmo `tenant_id`, enquanto perguntas dependentes do estado individual no `hr-fake` nunca leem nem gravam nos caches.

## Decisão

Adotamos a **Opção 3**:

1. As tabelas `answer_cache` e `semantic_cache` passam a exigir `tenant_id TEXT NOT NULL` (com índice por `tenant_id`).
2. `cache.exact_key(tenant_id, question)` calcula `SHA-256(f"{tenant_id}:{normalize(question)}")`, e `cache.get_semantic(tenant_id, embedding)` filtra `WHERE tenant_id = %s` antes da ordenação por distância de cosseno (`<=>`).
3. Em `POST /ask`, quando `hr.is_personal(question)` é verdadeiro, a etapa `cache.lookup` registra `cache.bypass = true` (`cache.layer = "bypass_personal"`), ignora a leitura de ambos os caches, consulta o `hr-fake` em tempo real e não persiste a resposta nos caches.

## Consequências

- **Positivas:** elimina completamente o vazamento cross-tenant (INC-01) e cross-colaborador (INC-02); reflete imediatamente qualquer `PATCH` feito no `hr-fake`; preserva 100% do ganho de custo e latência para perguntas de política entre colaboradores da mesma empresa.
- **Negativas / Trade-offs:** perguntas pessoais idênticas feitas repetidamente pelo mesmo colaborador sempre acionam o `hr-fake` e o modelo (custo aceito em troca de consistência estrita com a fonte de verdade); a classificação depende do detector `hr.is_personal`.

## Evidência

- **Incidentes relacionados:** [INC-01](../incidents/INC-01.md) e [INC-02](../incidents/INC-02.md).
- **Itens da suíte que comprovam a decisão:**
  - `inc01-isolamento-cache-semantico-entre-empresas`
  - `inc01-isolamento-cache-exato-entre-empresas`
  - `inc02-saldo-ferias-isolado-por-colaborador`
  - `inc02-saldo-atualizado-apos-alteracao-no-rh`
  - `nonreg-cache-reuso-mesma-empresa` (comprova via `/admin/calls` que a segunda pergunta sobre política na mesma empresa retorna com `origin` de cache sem nova chamada `answer` ao provider).
