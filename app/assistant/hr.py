"""Cliente do sistema de RH, para as perguntas sobre a situação do próprio colaborador."""

import re

import httpx

from . import config, telemetry

_client = httpx.Client(base_url=config.HR_BASE_URL, timeout=5.0)

PERSONAL = re.compile(r"\b(eu|meu|minha|meus|minhas)\b", re.IGNORECASE)


def is_personal(question: str) -> bool:
    return bool(PERSONAL.search(question))


def get_employee(tenant_id: str, employee_id: str) -> dict | None:
    with telemetry.tracer.start_as_current_span("hr.get_employee") as span:
        span.set_attribute("app.tenant_id", tenant_id)
        response = _client.get(f"/tenants/{tenant_id}/employees/{employee_id}")
        if response.status_code == 404:
            span.set_attribute("hr.employee_found", False)
            return None
        response.raise_for_status()
        span.set_attribute("hr.employee_found", True)
        return response.json()
