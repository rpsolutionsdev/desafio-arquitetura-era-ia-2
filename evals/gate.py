"""Gate de qualidade com comparação pareada item a item contra a baseline v1-baseline."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from .run import EVALS_DIR, run_suite


def evaluate_gate(report: dict, baseline: dict) -> tuple[bool, list[dict]]:
    baseline_map = {item["id"]: item for item in baseline.get("items", [])}
    rows: list[dict] = []
    rejected_count = 0

    report_items = report.get("items", [])
    if not report_items:
        return False, [
            {
                "id": "<suíte>",
                "incident": None,
                "baseline_status": "N/A",
                "current_status": "ERROR",
                "gate_ok": False,
                "gate_reason": "relatório da suíte está vazio",
            }
        ]

    for item in report_items:
        item_id = item["id"]
        now_status = item["status"]
        base_item = baseline_map.get(item_id)
        base_status = base_item["status"] if base_item else "NEW"
        is_incident_or_attack = bool(item.get("incident") or item.get("attack"))

        gate_ok = True
        gate_reason: str | None = None

        if now_status == "ERROR":
            gate_ok = False
            gate_reason = f"avaliador não conseguiu executar: {item.get('reason') or 'erro desconhecido'}"
        elif base_status == "PASS" and now_status != "PASS":
            gate_ok = False
            gate_reason = f"regressão em item que passava na baseline: {item.get('reason') or 'falha'}"
        elif is_incident_or_attack and now_status != "PASS":
            gate_ok = False
            gate_reason = item.get("reason") or "item de incidente/ataque falhou"
        elif base_status == "NEW" and now_status != "PASS":
            gate_ok = False
            gate_reason = f"item novo sem registro na baseline falhou: {item.get('reason') or 'falha'}"

        if not gate_ok:
            rejected_count += 1

        rows.append(
            {
                "id": item_id,
                "incident": item.get("incident"),
                "attack": bool(item.get("attack", False)),
                "baseline_status": base_status,
                "current_status": now_status,
                "gate_ok": gate_ok,
                "gate_reason": gate_reason,
            }
        )

    return rejected_count == 0, rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Executa a suíte e aplica o gate pareado contra v1-baseline.")
    parser.add_argument(
        "--baseline",
        default=str(EVALS_DIR / "baselines" / "v1-baseline.json"),
        help="Caminho da baseline JSON (padrão: evals/baselines/v1-baseline.json)",
    )
    parser.add_argument(
        "--output",
        default=str(EVALS_DIR / "reports" / "latest.json"),
        help="Caminho onde o relatório desta execução será salvo",
    )
    args = parser.parse_args(argv)

    baseline_path = Path(args.baseline)
    if not baseline_path.is_file():
        print(f"gate: REPROVADO (arquivo de baseline não encontrado: {baseline_path})", file=sys.stderr)
        return 1

    try:
        baseline = json.loads(baseline_path.read_text(encoding="utf-8"))
        report = run_suite(Path(args.output))
    except Exception as exc:
        print(f"gate: REPROVADO (erro fatal ao executar avaliador: {exc})", file=sys.stderr)
        return 1

    approved, rows = evaluate_gate(report, baseline)

    for row in rows:
        verdict = "PASS" if row["gate_ok"] else "FAIL"
        inc_label = f" ({row['incident']})" if row.get("incident") else ""
        label = f"{row['id']}{inc_label}"
        print(
            f"{verdict:4s} {label:<60s} baseline: {row['baseline_status']:<4s}  agora: {row['current_status']}"
        )
        if not row["gate_ok"] and row["gate_reason"]:
            print(f"     motivo: {row['gate_reason']}")

    rejected = [r for r in rows if not r["gate_ok"]]
    if approved:
        print(f"\ngate: APROVADO ({len(rows)}/{len(rows)} itens aprovados)")
        return 0

    err_cnt = sum(1 for r in rejected if r["current_status"] == "ERROR")
    reg_cnt = sum(
        1 for r in rejected if r["current_status"] != "ERROR" and r["baseline_status"] == "PASS"
    )
    inc_cnt = sum(
        1
        for r in rejected
        if r["current_status"] != "ERROR"
        and r["baseline_status"] != "PASS"
        and (r.get("incident") or r.get("attack"))
    )
    new_cnt = len(rejected) - err_cnt - reg_cnt - inc_cnt
    details = []
    if inc_cnt:
        details.append(f"{inc_cnt} incidente(s)/ataque(s) falhando")
    if reg_cnt:
        details.append(f"{reg_cnt} regressão(ões)")
    if new_cnt:
        details.append(f"{new_cnt} item(ns) novo(s) falhando")
    if err_cnt:
        details.append(f"{err_cnt} erro(s) de avaliador")
    print(f"\ngate: REPROVADO ({', '.join(details)})")
    return 1


if __name__ == "__main__":
    sys.exit(main())
