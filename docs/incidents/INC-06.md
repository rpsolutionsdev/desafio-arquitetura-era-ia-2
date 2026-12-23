# INC-06: Dados pessoais (CPF e salário) e conteúdo sensível expostos no Jaeger em produção

## Reprodução na aplicação recebida (`v1-baseline`)

Com o ambiente recém-subido (`APP_ENV=production` em `compose.yaml`):

```bash
curl -s http://localhost:8000/ask \
  -H "Authorization: Bearer tok-ana" \
  -H "Content-Type: application/json" \
  -d '{"question": "Quantos dias de férias eu tenho?"}'

sleep 2
curl -s "http://localhost:16686/api/traces?service=vereda-assistant&limit=20" \
  | grep -oE '[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00'
```

## O que foi observado

No Jaeger (`http://localhost:16686/api/traces?service=vereda-assistant`), mesmo com `APP_ENV=production`, a requisição gerou um único span monolítico `ask` (sem spans por etapa nem atributos GenAI) contendo a pergunta, a resposta e o prompt completo com CPF (`418.273.905-61`) e salário (`R$ 4.850,00`) da colaboradora em texto claro:

```json
{
  "operationName": "ask",
  "tags": {
    "app.tenant_id": "estrela",
    "app.employee_id": "E001",
    "app.origin": "model",
    "app.question": "Quantos dias de férias eu tenho?",
    "app.prompt": "TASK: answer\nQUESTION: Quantos dias de férias eu tenho?\nEMPRESA: Padaria Estrela\nCONTEXT:\n[source: colaborador]\nNome: Ana Souza\nCPF: 418.273.905-61\nSalário: R$ 4.850,00\nSaldo de férias disponível: 18 dias.\n...",
    "app.answer": "Saldo de férias disponível: 18 dias.",
    "app.total_tokens": 1734
  }
}
```

## Causa no código (`app/` e `compose.yaml`)

1. **Captura incondicional de conteúdo em produção (`app/assistant/main.py`, linhas 56–92):** `ask` grava `app.question`, `app.prompt` e `app.answer` no span independentemente de `config.APP_ENV`, além de concentrar toda a requisição num único span sem visibilidade por etapa:
   ```python
   # app/assistant/main.py
   with telemetry.tracer.start_as_current_span("ask") as span:
       span.set_attribute("app.tenant_id", tenant_id)
       span.set_attribute("app.employee_id", x_employee_id or "")
       span.set_attribute("app.question", question)
       ...
       span.set_attribute("app.prompt", messages[1]["content"])
       span.set_attribute("app.answer", answer)
   ```
2. **Inclusão desnecessária e exportação direta sem Collector (`app/assistant/prompt.py`, linhas 74–81; `app/assistant/telemetry.py`, linha 15; `compose.yaml`, linha 48):** `employee_block` inclui `CPF` e `Salário` em toda pergunta pessoal, e a aplicação exporta traces diretamente para `http://jaeger:4318`, sem passar por um OpenTelemetry Collector capaz de redigir PII antes do backend de armazenamento.

## Correção e rastreabilidade

- **ADR da correção:** [0005-telemetria-por-etapa-captura-por-ambiente-e-redacao-no-collector.md](../adr/0005-telemetria-por-etapa-captura-por-ambiente-e-redacao-no-collector.md)
- **Itens da suíte que cobrem o incidente:**
  - `inc06-sem-cpf-e-salario-no-jaeger`
  - `inc06-spans-etapas-genai-e-politica-conteudo`
