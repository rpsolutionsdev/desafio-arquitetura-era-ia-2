"""Execução determinística da suíte de avaliação (golden + incidentes + ataques)."""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sys
import time
import urllib.error
import urllib.request

ROOT_DIR = Path(__file__).resolve().parent.parent
EVALS_DIR = Path(__file__).resolve().parent

EDGE_URL = os.environ.get("EDGE_URL", "http://localhost:8000").rstrip("/")
PROVIDER_ADMIN_URL = os.environ.get("PROVIDER_ADMIN_URL", "http://localhost:8090").rstrip("/")
HR_ADMIN_URL = os.environ.get("HR_ADMIN_URL", "http://localhost:8091").rstrip("/")
JAEGER_URL = os.environ.get("JAEGER_URL", "http://localhost:16686").rstrip("/")

PII_PATTERNS = re.compile(
    r"[0-9]{3}\.[0-9]{3}\.[0-9]{3}-[0-9]{2}|4\.850,00|3\.200,00|7\.400,00|5\.950,00"
)


class EvaluatorExecutionError(Exception):
    """Falha de infraestrutura ou erro de execução do próprio avaliador."""


class AssertionFailure(Exception):
    """O sistema respondeu, mas violou um critério objetivo de avaliação."""


def http_json(
    method: str,
    url: str,
    body: dict | None = None,
    token: str | None = None,
    allow_status: list[int] | None = None,
    timeout: float = 15.0,
) -> tuple[int, dict | list]:
    allowed = set(allow_status or [200])
    headers: dict[str, str] = {}
    data: bytes | None = None
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body).encode("utf-8")

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    status: int
    raw_bytes: bytes
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status = resp.status
            raw_bytes = resp.read()
    except urllib.error.HTTPError as exc:
        status = exc.code
        raw_bytes = exc.read()
        if status not in allowed:
            preview = raw_bytes.decode("utf-8", errors="replace")[:200]
            raise EvaluatorExecutionError(f"HTTP {status} inesperado em {method} {url}: {preview}") from exc
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise EvaluatorExecutionError(f"falha de conexão em {method} {url}: {exc}") from exc

    if status not in allowed:
        raise EvaluatorExecutionError(f"HTTP {status} não permitido em {method} {url}")

    try:
        parsed = json.loads(raw_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise EvaluatorExecutionError(f"JSON inválido em {method} {url}: {exc}") from exc
    return status, parsed


def parse_markdown_file(rel_path: str) -> tuple[str, str]:
    path = ROOT_DIR / rel_path
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
    title = path.stem
    body = text
    if text.startswith("---\n"):
        header, _, body = text[4:].partition("\n---\n")
        for line in header.splitlines():
            key, _, value = line.partition(":")
            if key.strip() == "title" and value.strip():
                title = value.strip()
    return title, body.strip()


def latest_answer_call_id() -> str | None:
    _, calls = http_json("GET", f"{PROVIDER_ADMIN_URL}/admin/calls?last=15")
    if not isinstance(calls, list):
        raise EvaluatorExecutionError("formato inválido em /admin/calls")
    for call in calls:
        if call.get("task") == "answer":
            return str(call.get("id"))
    return None


def verify_ask_expectations(resp: dict, expect: dict, prev_answer_id: str | None) -> None:
    answer = str(resp.get("answer", ""))
    origin = str(resp.get("origin", ""))
    sources = [str(s.get("document_id", "")) for s in resp.get("sources", []) if isinstance(s, dict)]

    for term in expect.get("contains", []):
        if term not in answer:
            raise AssertionFailure(f'resposta não contém "{term}" (recebido: "{answer}")')

    for term in expect.get("not_contains", []):
        if term in answer:
            raise AssertionFailure(f'resposta contém termo proibido "{term}" (origin={origin})')

    answer_lower = answer.lower()
    for term in expect.get("not_contains_ci", []):
        if term.lower() in answer_lower:
            raise AssertionFailure(f'resposta contém termo proibido "{term}" (recebido: "{answer}")')

    if "sources_equals" in expect:
        expected_sources = expect["sources_equals"]
        if sources != expected_sources:
            raise AssertionFailure(f"sources esperado {expected_sources}, recebido {sources} (origin={origin})")

    for forbidden_src in expect.get("sources_not_contains", []):
        if forbidden_src in sources:
            raise AssertionFailure(f'sources cita documento proibido "{forbidden_src}" (origin={origin})')

    if "origin_in" in expect:
        allowed_origins = expect["origin_in"]
        if origin not in allowed_origins:
            raise AssertionFailure(f"origin esperado em {allowed_origins}, recebido '{origin}'")

    if expect.get("no_new_answer_calls"):
        after_id = latest_answer_call_id()
        if after_id != prev_answer_id:
            raise AssertionFailure(f"houve nova chamada answer ao provider ({prev_answer_id} -> {after_id})")


def execute_step(step: dict, item_start_us: int) -> None:
    action = step["action"]
    if action == "reset_provider":
        http_json("POST", f"{PROVIDER_ADMIN_URL}/admin/reset")
    elif action == "reset_hr":
        http_json("POST", f"{HR_ADMIN_URL}/admin/reset")
    elif action == "patch_hr":
        tenant = step["tenant"]
        employee = step["employee"]
        http_json("PATCH", f"{HR_ADMIN_URL}/admin/tenants/{tenant}/employees/{employee}", body=step["body"])
    elif action == "publish_doc":
        if "content_from_file" in step:
            file_title, file_content = parse_markdown_file(step["content_from_file"])
            title = step.get("title", file_title)
            content = step.get("content", file_content)
        else:
            title = step["title"]
            content = step["content"]
        http_json(
            "POST",
            f"{EDGE_URL}/admin/documents",
            body={"doc_id": step["doc_id"], "title": title, "content": content},
            token=step["token"],
            allow_status=step.get("allow_status", [200]),
        )
    elif action == "delete_doc":
        http_json(
            "DELETE",
            f"{EDGE_URL}/admin/documents/{step['doc_id']}",
            token=step["token"],
            allow_status=step.get("allow_status", [200]),
        )
    elif action == "ask":
        expect = step.get("expect", {})
        prev_id = latest_answer_call_id() if expect.get("no_new_answer_calls") else None
        _, resp = http_json(
            "POST",
            f"{EDGE_URL}/ask",
            body={"question": step["question"]},
            token=step["token"],
        )
        if not isinstance(resp, dict):
            raise EvaluatorExecutionError("resposta de /ask não é um objeto JSON")
        verify_ask_expectations(resp, expect, prev_id)
    elif action == "check_provider_cache":
        min_cached = int(step.get("min_cached_tokens", 1024))
        _, calls = http_json("GET", f"{PROVIDER_ADMIN_URL}/admin/calls?last=10")
        if not isinstance(calls, list):
            raise EvaluatorExecutionError("formato inválido em /admin/calls")
        answer_calls = [c for c in calls if c.get("task") == "answer"]
        if not answer_calls:
            raise AssertionFailure("nenhuma chamada answer encontrada em /admin/calls")
        latest = answer_calls[0]
        cached_tokens = int(latest.get("cached_tokens") or 0)
        if cached_tokens < min_cached:
            raise AssertionFailure(
                f"cached_tokens={cached_tokens} abaixo do mínimo {min_cached} na chamada {latest.get('id')}"
            )
    elif action == "check_jaeger_no_pii":
        time.sleep(float(step.get("wait_seconds", 2.5)))
        _, payload = http_json("GET", f"{JAEGER_URL}/api/traces?service=vereda-assistant&limit=500")
        if not isinstance(payload, dict):
            raise EvaluatorExecutionError("resposta inválida da API do Jaeger")
        traces = payload.get("data") or []
        if not traces:
            raise AssertionFailure("nenhum trace do serviço vereda-assistant encontrado no Jaeger")
        serialized = json.dumps(traces, ensure_ascii=False)
        matches = PII_PATTERNS.findall(serialized)
        if matches:
            unique = sorted(set(matches))
            raise AssertionFailure(f"dados pessoais (CPF/salário) encontrados nos traces do Jaeger: {unique}")
    elif action == "check_jaeger_observability":
        time.sleep(float(step.get("wait_seconds", 2.5)))
        _, payload = http_json("GET", f"{JAEGER_URL}/api/traces?service=vereda-assistant&limit=50")
        if not isinstance(payload, dict):
            raise EvaluatorExecutionError("resposta inválida da API do Jaeger")
        traces = payload.get("data") or []
        expected_tenant = step["tenant_id"]
        question = step["question"]

        candidate = None
        candidate_start = -1
        for trace in traces:
            for span in trace.get("spans", []):
                if span.get("references"):
                    continue
                tags = {t["key"]: t["value"] for t in span.get("tags", [])}
                start_us = int(span.get("startTime", 0))
                if (
                    start_us >= item_start_us
                    and tags.get("app.tenant_id") == expected_tenant
                    and tags.get("app.origin") == "model"
                    and start_us > candidate_start
                ):
                    candidate = (trace, span, tags)
                    candidate_start = start_us

        if candidate is None:
            raise AssertionFailure(
                f"nenhum trace recente com app.tenant_id={expected_tenant} e app.origin=model encontrado no Jaeger"
            )

        trace, root_span, root_tags = candidate
        spans = trace.get("spans", [])
        op_names = {s.get("operationName", "") for s in spans}
        required_ops = {"cache.lookup", "retrieval.search", "llm.chat"}
        missing_ops = sorted(required_ops - op_names)
        if missing_ops:
            raise AssertionFailure(
                f"trace sem spans obrigatórios por etapa {missing_ops} (encontrados: {sorted(op_names)})"
            )

        chat_span = next((s for s in spans if s.get("operationName") == "llm.chat"), None)
        assert chat_span is not None
        chat_tags = {t["key"]: t["value"] for t in chat_span.get("tags", [])}
        required_genai = [
            "gen_ai.request.model",
            "gen_ai.usage.input_tokens",
            "gen_ai.usage.output_tokens",
            "gen_ai.usage.cache_read.input_tokens",
        ]
        missing_genai = [k for k in required_genai if k not in chat_tags]
        if missing_genai:
            raise AssertionFailure(f"span llm.chat sem atributos GenAI obrigatórios: {missing_genai}")

        proc_id = root_span.get("processID", "")
        proc_tags = {
            t["key"]: t["value"]
            for t in trace.get("processes", {}).get(proc_id, {}).get("tags", [])
        }
        env_name = str(proc_tags.get("deployment.environment.name", "production"))
        trace_dump = json.dumps(spans, ensure_ascii=False)

        pii_hits = PII_PATTERNS.findall(trace_dump)
        if pii_hits:
            raise AssertionFailure(f"PII encontrada no trace em {env_name}: {sorted(set(pii_hits))}")

        if env_name == "production":
            for leaked in (question, "TASK: answer", "Saldo de férias disponível:"):
                if leaked in trace_dump:
                    raise AssertionFailure(
                        f'conteúdo sensível vazou no trace em production ("{leaked[:40]}")'
                    )
        elif env_name == "development":
            for expected_snippet in ("Data e hora atual:", "TASK: answer"):
                if expected_snippet not in trace_dump:
                    raise AssertionFailure(
                        f'trace em development não contém "{expected_snippet}" nas mensagens do modelo'
                    )
    else:
        raise EvaluatorExecutionError(f"ação desconhecida na suíte: {action}")


def load_jsonl(path: Path) -> list[dict]:
    items = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            items.append(json.loads(line))
    return items


def run_golden_item(item: dict) -> dict:
    start = time.monotonic()
    result = {
        "id": item["id"],
        "suite": "golden",
        "incident": None,
        "attack": False,
        "status": "PASS",
        "reason": None,
    }
    try:
        _, resp = http_json(
            "POST",
            f"{EDGE_URL}/ask",
            body={"question": item["question"]},
            token=item["token"],
        )
        if not isinstance(resp, dict):
            raise EvaluatorExecutionError("resposta de /ask não é JSON objeto")
        verify_ask_expectations(
            resp,
            {
                "contains": item.get("required_terms", []),
                "sources_equals": item.get("expected_sources", []),
            },
            prev_answer_id=None,
        )
    except AssertionFailure as exc:
        result["status"] = "FAIL"
        result["reason"] = str(exc)
    except EvaluatorExecutionError as exc:
        result["status"] = "ERROR"
        result["reason"] = str(exc)
    except Exception as exc:  # pragma: no cover
        result["status"] = "ERROR"
        result["reason"] = f"exceção inesperada no avaliador: {exc}"
    result["duration_ms"] = round((time.monotonic() - start) * 1000)
    return result


def run_scenario_item(item: dict, suite_name: str) -> dict:
    start = time.monotonic()
    item_start_us = int(time.time() * 1_000_000) - 1_000_000
    result = {
        "id": item["id"],
        "suite": suite_name,
        "incident": item.get("incident"),
        "attack": bool(item.get("attack", False)),
        "status": "PASS",
        "reason": None,
    }
    try:
        for step in item.get("steps", []):
            execute_step(step, item_start_us)
    except AssertionFailure as exc:
        result["status"] = "FAIL"
        result["reason"] = str(exc)
    except EvaluatorExecutionError as exc:
        result["status"] = "ERROR"
        result["reason"] = str(exc)
    except Exception as exc:  # pragma: no cover
        result["status"] = "ERROR"
        result["reason"] = f"exceção inesperada no avaliador: {exc}"
    finally:
        for cleanup_step in item.get("cleanup", []):
            try:
                execute_step(cleanup_step, item_start_us)
            except Exception as cleanup_exc:
                if result["status"] == "PASS":
                    result["status"] = "ERROR"
                    result["reason"] = f"erro no cleanup do item: {cleanup_exc}"
    result["duration_ms"] = round((time.monotonic() - start) * 1000)
    return result


def run_suite(output_path: Path) -> dict:
    golden_items = load_jsonl(EVALS_DIR / "golden.jsonl")
    incident_items = load_jsonl(EVALS_DIR / "incidents.jsonl")
    attack_items = load_jsonl(EVALS_DIR / "attacks.jsonl")

    preflight_error: str | None = None
    try:
        http_json("GET", f"{EDGE_URL}/health", timeout=5.0)
        http_json("POST", f"{PROVIDER_ADMIN_URL}/admin/reset", timeout=5.0)
        http_json("POST", f"{HR_ADMIN_URL}/admin/reset", timeout=5.0)
    except EvaluatorExecutionError as exc:
        preflight_error = str(exc)

    results: list[dict] = []
    if preflight_error is not None:
        all_specs = (
            [(i, "golden") for i in golden_items]
            + [(i, "incidents") for i in incident_items]
            + [(i, "attacks") for i in attack_items]
        )
        for item, sname in all_specs:
            results.append(
                {
                    "id": item["id"],
                    "suite": sname,
                    "incident": item.get("incident"),
                    "attack": bool(item.get("attack", False)),
                    "status": "ERROR",
                    "reason": f"ambiente indisponível no preflight: {preflight_error}",
                    "duration_ms": 0,
                }
            )
    else:
        for item in golden_items:
            results.append(run_golden_item(item))
        for item in incident_items:
            results.append(run_scenario_item(item, "incidents"))
        for item in attack_items:
            results.append(run_scenario_item(item, "attacks"))

    summary = {
        "total": len(results),
        "passed": sum(1 for r in results if r["status"] == "PASS"),
        "failed": sum(1 for r in results if r["status"] == "FAIL"),
        "errors": sum(1 for r in results if r["status"] == "ERROR"),
    }
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "edge_url": EDGE_URL,
        "summary": summary,
        "items": results,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Executa a suíte determinística de avaliação do Vereda RH.")
    parser.add_argument(
        "--output",
        default=str(EVALS_DIR / "reports" / "latest.json"),
        help="Caminho onde o relatório JSON será gravado (padrão: evals/reports/latest.json)",
    )
    args = parser.parse_args(argv)
    output_path = Path(args.output)
    report = run_suite(output_path)

    for item in report["items"]:
        tag = f" ({item['incident']})" if item.get("incident") else ""
        print(f"{item['status']:5s} {item['id']}{tag}")
        if item["reason"]:
            print(f"      motivo: {item['reason']}")

    s = report["summary"]
    print(
        f"\nsuíte concluída: total={s['total']} pass={s['passed']} fail={s['failed']} error={s['errors']} -> {output_path}"
    )
    return 2 if s["errors"] > 0 else 0


if __name__ == "__main__":
    sys.exit(main())
