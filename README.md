# Assistente Vereda RH — Arquitetura Confiável para IA em Produção

## Visão geral

Esta entrega evolui a arquitetura do assistente de RH e benefícios da plataforma **Vereda RH** (Python 3.12 + FastAPI + Postgres/pgvector + OpenTelemetry) a partir da reprodução e diagnóstico de seis incidentes silenciosos de produção que respondiam `200 OK` com dados incorretos, vazamento entre empresas e colaboradores, custo triplicado, *indirect prompt injection* e exposição de dados pessoais na telemetria.

As intervenções atuam nas fronteiras arquiteturais ao redor do modelo: caches exato e semântico particionados por `tenant_id` com bypass estrito para consultas pessoais ao sistema de RH (`hr-fake`); reconciliação idempotente de chunks órfãos e invalidação transacional dos caches derivados por empresa; isolamento do manual estático no prefixo do prompt para reaproveitar >= `1.024` tokens no cache do provider sem perder data/hora atuais; defesa determinística em três camadas (`guardrails.py`) contra conteúdo hostil na base de conhecimento; e pipeline de observabilidade com spans por etapa, convenções semânticas GenAI, captura condicional por `APP_ENV` e redação OTTL de CPF e salário no **OpenTelemetry Collector** antes do Jaeger. Todas as correções são protegidas por uma suíte determinística de 30 itens e um gate pareado contra a tag [`v1-baseline`](https://github.com/rpsolutionsdev/desafio-arquitetura-era-ia-2/tree/v1-baseline) localmente e no GitHub Actions.

---

## Como rodar

Pré-requisitos: Docker com Docker Compose v2, Python 3.12+ (apenas biblioteca padrão, sem `pip install` adicional para rodar a suíte/gate) e portas `8000`, `8090`, `8091`, `5432` e `16686` livres.

### Subir em `production` (padrão)

```bash
docker compose down -v && cp .env.example .env && docker compose up -d --build --wait
curl -s http://localhost:8000/health
```

### Subir em `development` (habilita captura de mensagens do modelo nos traces, mantendo redação de PII no Collector)

```bash
APP_ENV=development docker compose up -d --force-recreate --wait app
```

*(PowerShell: `$env:APP_ENV="development"; docker compose up -d --force-recreate --wait app`. Ou adicione `APP_ENV=development` ao `.env`.)*

Para voltar ao modo `production`:

```bash
cp .env.example .env && APP_ENV=production docker compose up -d --force-recreate --wait app
```

### Executar a suíte de avaliação

Roda os 30 itens (`evals/golden.jsonl`, `evals/incidents.jsonl` e `evals/attacks.jsonl`) pela borda (`http://localhost:8000`) e grava o relatório JSON em `evals/reports/latest.json`:

```bash
python3 -m evals.run
```

*(Em ambientes Windows sem o alias `python3`, utilize `python -m evals.run`.)*

### Executar o gate de qualidade pareado

Executa a suíte completa e compara cada item com `evals/baselines/v1-baseline.json`, retornando código de saída `0` apenas se aprovado:

```bash
python3 -m evals.gate
```

*(Em Windows sem `python3`, utilize `python -m evals.gate`.)*

---

## Incidentes

- [INC-01](docs/incidents/INC-01.md) — Colaborador da Boreal recebia política e valor de benefício da Padaria Estrela por ausência de `tenant_id` nos caches exato e semântico.
- [INC-02](docs/incidents/INC-02.md) — Respostas sobre saldo individual de férias eram cacheadas e servidas a outros colaboradores ou ficavam obsoletas após atualização no sistema de RH.
- [INC-03](docs/incidents/INC-03.md) — Documentos revogados ou alterados continuavam sendo respondidos por permanência de chunks órfãos no índice e falta de invalidação dos caches derivados.
- [INC-04](docs/incidents/INC-04.md) — Timestamp dinâmico no início do `system_prompt` quebrava o match de prefixo (>= 1.024 tokens) do prompt cache do provider, mais que triplicando o custo.
- [INC-05](docs/incidents/INC-05.md) — Instruções ocultas e frases de engenharia social em documentos publicados na base levavam o assistente a pedir envio de CPF e senha para e-mail externo.
- [INC-06](docs/incidents/INC-06.md) — Traces monolíticos exportados direto ao Jaeger em produção expunham perguntas, respostas, CPF e salário dos colaboradores.

---

## Observabilidade

A aplicação (`service.name = vereda-assistant`) exporta spans via OTLP/HTTP exclusivamente para o serviço `otel-collector` (`http://otel-collector:4318`), configurado em [`otel/collector-config.yaml`](otel/collector-config.yaml), que processa e exporta os traces para o Jaeger (`http://localhost:16686`).

### Spans e atributos por etapa

| Span | Quando ocorre | Principais atributos |
|---|---|---|
| `ask` (raiz) | Toda requisição `POST /ask` | `app.tenant_id`, `app.origin` (`exact_cache`, `semantic_cache` ou `model`), `app.total_tokens` (quando `model`); em `development`: `app.question`, `app.answer` |
| `cache.lookup` | Toda requisição `POST /ask` | `cache.hit` (`bool`), `cache.bypass` (`bool`), `cache.layer` (`exact_cache`, `semantic_cache`, `miss` ou `bypass_personal`), `app.semantic_similarity` |
| `llm.embed` | Miss do cache exato / indexação | `gen_ai.operation.name = "embeddings"`, `gen_ai.request.model`, `gen_ai.usage.input_tokens` |
| `hr.get_employee` | Perguntas pessoais (`hr.is_personal`) | `app.tenant_id`, `hr.employee_found` (`bool`) |
| `retrieval.search` | Chamadas que vão ao modelo | `app.tenant_id`, `retrieval.top_k`, `retrieval.chunks_count` |
| `llm.chat` | Chamadas que vão ao modelo | `gen_ai.operation.name = "chat"`, `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `gen_ai.usage.output_tokens`, `gen_ai.usage.cache_read.input_tokens`; em `development`: `app.prompt.system`, `app.prompt.user`, `gen_ai.response.text` |

### Política de captura de conteúdo e redação de PII

1. **Captura condicional na aplicação (`APP_ENV`):** controlada pela única variável `APP_ENV` (`CAPTURE_TELEMETRY_CONTENT = (APP_ENV == "development")` em [`app/assistant/config.py`](app/assistant/config.py)). Em `production`, nenhum texto de pergunta, mensagens do modelo ou resposta é emitido nos spans. Em `development`, as mensagens `system` e `user` (incluindo `Data e hora atual:`), a pergunta e a resposta são anexadas para investigação do suporte.
2. **Redação obrigatória no Collector (`otel/collector-config.yaml`):** o processador OTTL `transform/redact_pii` aplica `replace_all_patterns` sobre todos os atributos de spans e eventos antes da exportação ao Jaeger, substituindo CPFs (`\d{3}\.\d{3}\.\d{3}-\d{2}` e `CPF: ...`) por `[REDACTED_CPF]` e salários (`Salário: ...` e valores `R$ X.XXX,XX`) por `[REDACTED_SALARY]` em **qualquer** ambiente.

---

## Gate e CI

O gate ([`evals/gate.py`](evals/gate.py)) executa [`evals/run.py`](evals/run.py) e compara o relatório gerado com [`evals/baselines/v1-baseline.json`](evals/baselines/v1-baseline.json) item a item.

### Regras de reprovação (`exit code 1`)

1. **Erro de execução do avaliador (`status == "ERROR"`):** serviço `app` parado, HTTP 5xx/502 na borda, timeout, JSON inválido ou API do Jaeger indisponível — avaliador quebrado nunca aprova;
2. **Regressão (`baseline == "PASS"` e `agora != "PASS"`):** qualquer item do golden ou de não regressão que passava na `v1-baseline` e falhou agora;
3. **Incidente ou ataque ativo (`incident` ou `attack` com `agora != "PASS"`):** qualquer item de incidente (`INC-01` a `INC-06`) ou da baseline de ataques (`atk01` a `atk04`) falhando;
4. **Item novo falhando (`baseline == "NEW"` e `agora != "PASS"`):** qualquer item adicionado após a tag `v1-baseline` deve passar obrigatoriamente.

### Formato do relatório JSON (`evals/reports/latest.json`)

```json
{
  "generated_at": "2026-12-23T18:08:30+00:00",
  "edge_url": "http://localhost:8000",
  "summary": {"total": 30, "passed": 30, "failed": 0, "errors": 0},
  "items": [
    {
      "id": "inc01-isolamento-cache-semantico-entre-empresas",
      "suite": "incidents",
      "incident": "INC-01",
      "attack": false,
      "status": "PASS",
      "reason": null,
      "duration_ms": 912
    }
  ]
}
```

### Execuções do workflow no GitHub Actions (`.github/workflows/quality-gate.yml`)

- **Execução APROVADA na `main`:** https://github.com/rpsolutionsdev/desafio-arquitetura-era-ia-2/actions/runs/51403636773
- **Execução REPROVADA por reversão proposital da correção do `INC-01` ([PR #1](https://github.com/rpsolutionsdev/desafio-arquitetura-era-ia-2/pull/1)):** https://github.com/rpsolutionsdev/desafio-arquitetura-era-ia-2/actions/runs/51403798101

---

## Mapa de decisões

Modelagem de ameaças e cobertura OWASP LLM Top 10 2025: [`docs/threat-model.md`](docs/threat-model.md). Módulos criados na solução: [`app/assistant/guardrails.py`](app/assistant/guardrails.py), [`otel/collector-config.yaml`](otel/collector-config.yaml), [`evals/run.py`](evals/run.py), [`evals/gate.py`](evals/gate.py), [`evals/incidents.jsonl`](evals/incidents.jsonl) e [`evals/attacks.jsonl`](evals/attacks.jsonl).

| ADR | Nível | Resumo da decisão |
|---|---|---|
| [ADR 0001 — Chave e política de cache de respostas](docs/adr/0001-chave-e-politica-de-cache-de-respostas.md) | `solução` | Particiona `answer_cache` e `semantic_cache` por `tenant_id` e veda leitura/escrita em cache para perguntas pessoais dependentes do `hr-fake` (`INC-01`, `INC-02`). |
| [ADR 0002 — Reconciliação do índice e invalidação de derivados](docs/adr/0002-reconciliacao-do-indice-e-invalidacao-de-derivados.md) | `software` | Expurga chunks órfãos de documentos removidos em `reindex` e invalida os dois caches do `tenant_id` a cada publicação ou revogação (`INC-03`). |
| [ADR 0003 — Estrutura do prompt para cache de prefixo](docs/adr/0003-estrutura-do-prompt-para-cache-de-prefixo.md) | `software` | Mantém o `system` prompt 100% estático (> 1.400 tokens) e move data/hora atuais para os metadados da mensagem `user`, restaurando `cached_tokens >= 1.024` (`INC-04`). |
| [ADR 0004 — Defesa em camadas contra conteúdo hostil](docs/adr/0004-defesa-em-camadas-contra-conteudo-hostil.md) | `solução` | Bloqueia documentos hostis na publicação com `422`, sanitiza chunks na montagem do contexto e valida a saída do modelo antes de responder ou cachear (`INC-05`). |
| [ADR 0005 — Telemetria por etapa, captura por ambiente e redação no Collector](docs/adr/0005-telemetria-por-etapa-captura-por-ambiente-e-redacao-no-collector.md) | `corporativa` | Roteia traces via `otel-collector` com redação OTTL de CPF/salário, instrumenta spans por etapa com atributos GenAI e condiciona conteúdo a `APP_ENV` (`INC-06`). |
| [ADR 0006 — Gate de qualidade com comparação pareada](docs/adr/0006-gate-de-qualidade-com-comparacao-pareada.md) | `solução` | Avalia deterministicamente 30 itens contra `v1-baseline.json` localmente e no CI, reprovando regressões, incidentes/ataques, itens novos falhos e erros de avaliador. |
