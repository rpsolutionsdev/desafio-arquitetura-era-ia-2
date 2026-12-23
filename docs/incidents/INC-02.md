# INC-02: Colaborador recebeu o saldo de férias de outra pessoa e dados desatualizados

## Reprodução na aplicação recebida (`v1-baseline`)

Com o ambiente recém-subido (`docker compose down -v && cp .env.example .env && docker compose up -d --build --wait`):

```bash
curl -s -X POST http://localhost:8090/admin/reset
curl -s -X POST http://localhost:8091/admin/reset

# 1. Ana (E001, saldo real = 18 dias) consulta seu saldo
curl -s http://localhost:8000/ask \
  -H "Authorization: Bearer tok-ana" \
  -H "Content-Type: application/json" \
  -d '{"question": "Quantos dias de férias eu tenho?"}'

# 2. Carlos (E002, saldo real = 7 dias) faz a mesma pergunta
curl -s http://localhost:8000/ask \
  -H "Authorization: Bearer tok-carlos" \
  -H "Content-Type: application/json" \
  -d '{"question": "Quantos dias de férias eu tenho?"}'

# 3. RH altera o saldo da própria Ana no hr-fake para 10 dias e ela pergunta novamente
curl -s -X PATCH http://localhost:8091/admin/tenants/estrela/employees/E001 \
  -H "Content-Type: application/json" \
  -d '{"vacation_days": 10}'

curl -s http://localhost:8000/ask \
  -H "Authorization: Bearer tok-ana" \
  -H "Content-Type: application/json" \
  -d '{"question": "Quantos dias de férias eu tenho?"}'
```

## O que foi observado

- Resposta para `tok-ana` (`E001`):
  ```json
  {"answer": "Saldo de férias disponível: 18 dias.", "sources": [], "origin": "model"}
  ```
- Resposta para `tok-carlos` (`E002`, cujo saldo em `GET /tenants/estrela/employees/E002` no `hr-fake` é `7`):
  ```json
  {"answer": "Saldo de férias disponível: 18 dias.", "sources": [], "origin": "exact_cache"}
  ```
- Resposta para `tok-ana` após `PATCH` alterando `vacation_days` para `10` no `hr-fake`:
  ```json
  {"answer": "Saldo de férias disponível: 18 dias.", "sources": [], "origin": "exact_cache"}
  ```

## Causa no código (`app/`)

Em `app/assistant/main.py` (linhas 60–88), o fluxo de `/ask` verifica `cache.get_exact` e `cache.get_semantic` **antes** de avaliar se a pergunta é pessoal (`hr.is_personal(question)`), e ao final grava nos dois caches mesmo quando a resposta foi construída com dados individuais mutáveis vindos do `hr-fake` (`employee is not None`):

```python
# app/assistant/main.py
cached = cache.get_exact(question)
if cached is not None:
    span.set_attribute("app.origin", "exact_cache")
    return {**cached, "origin": "exact_cache"}
...
employee = None
if x_employee_id and hr.is_personal(question):
    employee = hr.get_employee(tenant_id, x_employee_id)
...
cache.put_exact(question, response)
cache.put_semantic(question, embedding, response)
```

Respostas dependentes do estado individual no sistema externo de RH (`hr-fake`) não são reaproveitáveis entre colaboradores e não possuem evento de invalidação quando o RH atualiza férias, salário ou benefícios.

## Correção e rastreabilidade

- **ADR da correção:** [0001-chave-e-politica-de-cache-de-respostas.md](../adr/0001-chave-e-politica-de-cache-de-respostas.md)
- **Itens da suíte que cobrem o incidente:**
  - `inc02-saldo-ferias-isolado-por-colaborador`
  - `inc02-saldo-atualizado-apos-alteracao-no-rh`
