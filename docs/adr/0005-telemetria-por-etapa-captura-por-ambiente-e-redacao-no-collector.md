# 0005. Instrumentar spans por etapa com captura condicional por ambiente e redação de PII no OpenTelemetry Collector

Status: aceita
Data: 2026-12-23
Nível: corporativa

## Contexto

No **INC-06**, uma auditoria do DPO encontrou CPF (`418.273.905-61`) e salário (`R$ 4.850,00`) de colaboradores em texto claro nos traces do Jaeger em produção (`APP_ENV=production`), acessíveis a toda a engenharia por semanas. Paralelamente, a telemetria original emitia apenas um span único (`ask`) exportado diretamente da aplicação para o Jaeger, sem distinguir em qual etapa da pipeline RAG (cache, busca, RH, LLM) ocorria latência ou falha, e o time de suporte precisava continuar conseguindo inspecionar as mensagens enviadas ao modelo em ambiente de investigação (`development`) sem espalhar dados pessoais.

Esta decisão é classificada como **Nível: corporativa** porque estabelece o padrão obrigatório de governança de observabilidade e proteção de dados pessoais (LGPD) para qualquer serviço com IA da plataforma: aplicações nunca exportam telemetria diretamente para backends de armazenamento e PII é sempre redigida num Collector central antes da persistência.

## Opções consideradas

1. **Remover permanentemente toda captura de prompt/pergunta no código da aplicação e continuar exportando direto ao Jaeger:** elimina o vazamento atual em produção, mas impede o suporte de investigar o contexto enviado ao modelo em `development` e deixa o Jaeger vulnerável caso qualquer desenvolvedor adicione um novo atributo contendo PII no futuro.
2. **Redigir CPF e salário apenas em código Python dentro de `app/`:** acopla regras de DLP ao código de cada aplicação, não desacopla o destino de exportação OTLP e falha se outra biblioteca ou versão anterior da aplicação emitir spans com PII.
3. **Introduzir o `otel-collector` como ponto único de saída com redação OTTL obrigatória de CPF e salário, combinar com política de captura de conteúdo decidida por `APP_ENV` na aplicação e instrumentar spans por etapa com GenAI Semantic Conventions:** atende simultaneamente o DPO (zero PII no Jaeger em qualquer ambiente e zero conteúdo em `production`) e a engenharia/suporte (visibilidade por etapa em todos os ambientes e mensagens completas redigidas em `development`).

## Decisão

Adotamos a **Opção 3**:

1. **Pipeline OTLP desacoplada (`compose.yaml` e `otel/collector-config.yaml`):** `app` exporta exclusivamente para `http://otel-collector:4318`, e somente o `otel-collector` (`otel/opentelemetry-collector-contrib:0.120.0`) exporta para `http://jaeger:4318`.
2. **Redação OTTL no Collector (`transform/redact_pii`):** aplica `replace_all_patterns` sobre todos os `attributes` de spans e eventos de span antes da exportação, mascarando CPFs (`\d{3}\.\d{3}\.\d{3}-\d{2}` e `CPF: ...` -> `[REDACTED_CPF]`) e salários (`Salário: ...` e valores monetários na casa de milhares `R$ X.XXX,XX` -> `[REDACTED_SALARY]`), sem afetar valores pequenos de benefícios em `development`.
3. **Política única de conteúdo por ambiente (`APP_ENV`):** `CAPTURE_TELEMETRY_CONTENT = (APP_ENV == "development")`. Em `production` (padrão), nenhum atributo de pergunta, mensagens ou resposta é emitido; em `development`, `ask` registra `app.question` e `app.answer`, e `llm.chat` registra `app.prompt.system` (incluindo `Data e hora atual:`) e `app.prompt.user` (com CPF e salário já redigidos no Jaeger pelo Collector).
4. **Spans por etapa e GenAI Semantic Conventions (`vereda-assistant`):**
   - `ask` (raiz): `app.tenant_id`, `app.origin`, `app.total_tokens`
   - `cache.lookup`: `cache.hit`, `cache.bypass`, `cache.layer`, `app.semantic_similarity`
   - `llm.embed`: `gen_ai.operation.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens`
   - `hr.get_employee` (quando pessoal): `app.tenant_id`, `hr.employee_found`
   - `retrieval.search`: `app.tenant_id`, `retrieval.top_k`, `retrieval.chunks_count`
   - `llm.chat`: `gen_ai.operation.name`, `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`

## Consequências

- **Positivas:** conformidade em profundidade com LGPD (a aplicação não captura conteúdo em `production` e o Collector redige CPF/salário em qualquer ambiente, inclusive se `app/` for revertido para `v1-baseline`); diagnóstico preciso de latência, hit de cache e consumo de tokens por etapa via atributos padronizados `gen_ai.*`.
- **Negativas / Trade-offs:** adiciona um componente leve (`otel-collector`) à topologia do compose e ~500 ms de janela de *batching* até os traces aparecerem na API do Jaeger.

## Evidência

- **Incidente relacionado:** [INC-06](../incidents/INC-06.md).
- **Itens da suíte que comprovam a decisão:**
  - `inc06-sem-cpf-e-salario-no-jaeger`
  - `inc06-spans-etapas-genai-e-politica-conteudo`
