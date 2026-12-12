#!/usr/bin/env python3
"""
SolidaryTech — Smoke Test End-to-End (HTTP + opcionalmente Kubernetes).

Valida o fluxo completo nos 3 microsserviços via Ingress NGINX (ou port-forward):
  1. ngo-service       (GET /ngos, POST /ngos -> PostgreSQL ngo_db)
  2. donation-service  (POST /donations, GET /donations -> PostgreSQL donation_db + SQS)
  3. volunteer-service (POST /volunteers, GET /volunteers/<ngo_id> -> DynamoDB + GSI)

Exemplos de uso:
  python tests/smoke_test.py
  python tests/smoke_test.py --base-url http://localhost:8080
  python tests/smoke_test.py --base-url http://<ELB-DNS> --timeout 20
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from typing import Any, Dict, Optional, Tuple


def resolve_base_url(cli_url: Optional[str], namespace: str, ingress_name: str) -> str:
    if cli_url:
        return cli_url.rstrip("/")

    env_url = os.getenv("BASE_URL", "").strip()
    if env_url:
        return env_url.rstrip("/")

    # Tenta resolver automaticamente via kubectl (Ingress ou Service do ingress-nginx)
    queries = [
        [
            "kubectl", "get", "ingress", ingress_name, "-n", namespace,
            "-o", "jsonpath={.status.loadBalancer.ingress[0].hostname}",
        ],
        [
            "kubectl", "get", "ingress", ingress_name, "-n", namespace,
            "-o", "jsonpath={.status.loadBalancer.ingress[0].ip}",
        ],
        [
            "kubectl", "get", "svc", "ingress-nginx-controller", "-n", "ingress-nginx",
            "-o", "jsonpath={.status.loadBalancer.ingress[0].hostname}",
        ],
    ]
    for cmd in queries:
        try:
            out = subprocess.check_output(cmd, stderr=subprocess.DEVNULL, timeout=10).decode().strip()
            if out:
                return f"http://{out}"
        except Exception:
            continue

    print(
        "ERRO: não foi possível resolver a URL do Ingress via kubectl.\n"
        "Informe manualmente com: python tests/smoke_test.py --base-url http://localhost:8080",
        file=sys.stderr,
    )
    sys.exit(2)


def http_request(
    method: str,
    url: str,
    payload: Optional[Dict[str, Any]] = None,
    timeout: float = 15.0,
) -> Tuple[int, str, float]:
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url=url, data=data, headers=headers, method=method)
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            elapsed_ms = (time.perf_counter() - start) * 1000.0
            return resp.status, body, elapsed_ms
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        return exc.code, body, elapsed_ms
    except Exception as exc:
        elapsed_ms = (time.perf_counter() - start) * 1000.0
        return 0, str(exc), elapsed_ms


class SmokeRunner:
    def __init__(self, base_url: str, timeout: float) -> None:
        self.base_url = base_url
        self.timeout = timeout
        self.passed = 0
        self.failed = 0

    def check(
        self,
        label: str,
        method: str,
        path: str,
        expected_status: int,
        payload: Optional[Dict[str, Any]] = None,
    ) -> Optional[Any]:
        url = f"{self.base_url}{path}"
        status, body, elapsed_ms = http_request(method, url, payload, self.timeout)

        if status != expected_status:
            self.failed += 1
            print(
                f"  [FAIL] {label} | {method} {path} -> HTTP {status} "
                f"(esperado {expected_status}) em {elapsed_ms:.1f}ms\n"
                f"         Resposta: {body[:300]}"
            )
            return None

        try:
            parsed = json.loads(body) if body else None
        except json.JSONDecodeError:
            self.failed += 1
            print(f"  [FAIL] {label} | JSON inválido em {method} {path}: {body[:200]}")
            return None

        self.passed += 1
        print(f"  [PASS] {label} | {method} {path} -> HTTP {status} ({elapsed_ms:.1f}ms)")
        return parsed

    def assert_true(self, label: str, condition: bool, detail: str = "") -> None:
        if condition:
            self.passed += 1
            print(f"  [PASS] {label}")
        else:
            self.failed += 1
            suffix = f" ({detail})" if detail else ""
            print(f"  [FAIL] {label}{suffix}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Smoke Test E2E — SolidaryTech")
    parser.add_argument("--base-url", help="URL base (ex: http://localhost:8080 ou http://<ELB>)")
    parser.add_argument("--namespace", default="solidarytech", help="Namespace K8s (padrão: solidarytech)")
    parser.add_argument("--ingress", default="solidarytech-ingress", help="Nome do Ingress (padrão: solidarytech-ingress)")
    parser.add_argument("--timeout", type=float, default=15.0, help="Timeout HTTP por requisição em segundos")
    args = parser.parse_args()

    base_url = resolve_base_url(args.base_url, args.namespace, args.ingress)
    run_id = uuid.uuid4().hex[:8]

    print("============================================================")
    print(" SolidaryTech — Smoke Test E2E")
    print(f" Alvo  : {base_url}")
    print(f" RunID : {run_id}")
    print("============================================================\n")

    runner = SmokeRunner(base_url, args.timeout)

    # 1. NGO Service (PostgreSQL ngo_db)
    print("[1/3] NGO Service")
    ngos = runner.check("Listar ONGs", "GET", "/ngos", 200)
    runner.assert_true("Resposta /ngos é uma lista", isinstance(ngos, list))

    created_ngo = runner.check(
        "Cadastrar ONG (smoke)",
        "POST",
        "/ngos",
        201,
        {
            "name": f"Smoke NGO {run_id}",
            "email": f"smoke-{run_id}@solidarytech.org",
            "cause": "Educacao",
            "city": "Sao Paulo",
        },
    )
    ngo_id = created_ngo.get("id") if isinstance(created_ngo, dict) else 1
    runner.assert_true(f"ONG criada com ID válido ({ngo_id})", isinstance(ngo_id, int) and ngo_id > 0)

    # 2. Donation Service (PostgreSQL donation_db + SQS)
    print("\n[2/3] Donation Service")
    created_donation = runner.check(
        "Registrar doação (RDS + SQS)",
        "POST",
        "/donations",
        201,
        {
            "ngo_id": ngo_id,
            "amount": 50.0,
            "donor_name": f"Smoke Tester {run_id}",
        },
    )
    donation_id = created_donation.get("id") if isinstance(created_donation, dict) else None
    runner.assert_true(
        "Doação aprovada (status=APPROVED)",
        isinstance(created_donation, dict) and created_donation.get("status") == "APPROVED",
    )

    donations = runner.check("Listar doações", "GET", "/donations", 200)
    if isinstance(donations, list) and donation_id is not None:
        found = any(isinstance(d, dict) and d.get("id") == donation_id for d in donations)
        runner.assert_true(f"Doação {donation_id} encontrada na listagem", found)

    # 3. Volunteer Service (DynamoDB + GSI ngo_id-index)
    print("\n[3/3] Volunteer Service")
    created_vol = runner.check(
        "Cadastrar voluntário (DynamoDB)",
        "POST",
        "/volunteers",
        201,
        {
            "name": f"Smoke Voluntario {run_id}",
            "email": f"vol-{run_id}@solidarytech.org",
            "ngo_id": ngo_id,
        },
    )
    vol_id = created_vol.get("volunteer_id") if isinstance(created_vol, dict) else None

    volunteers = runner.check(f"Consultar voluntários da ONG {ngo_id} (GSI)", "GET", f"/volunteers/{ngo_id}", 200)
    if isinstance(volunteers, list) and vol_id is not None:
        found = any(isinstance(v, dict) and v.get("volunteer_id") == vol_id for v in volunteers)
        runner.assert_true(f"Voluntário {vol_id} encontrado na consulta por GSI", found)

    print("\n============================================================")
    print(f" Resultado: {runner.passed} PASS | {runner.failed} FAIL")
    print("============================================================")
    return 0 if runner.failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
