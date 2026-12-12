#!/usr/bin/env python3
"""
SolidaryTech — Teste de Carga (Load / Stress Test) sem dependências externas.

Gera tráfego concorrente nos 3 microsserviços via Ingress NGINX (ou port-forward),
ideal para validar performance, métricas no Grafana/New Relic e escalonamento HPA.

Modos disponíveis (--mode):
  - mixed  (padrão): 80% leituras (GET) + 20% escritas (POST) nos 3 serviços
  - read           : 100% leituras (GET /ngos, /donations, /volunteers/1) — não polui o banco
  - stress         : igual ao mixed, mas sem think-time (força CPU para testar HPA)

Exemplos de uso:
  python tests/load_test.py --vus 10 --duration 30
  python tests/load_test.py --base-url http://localhost:8080 --vus 25 --duration 60 --mode read
  python tests/load_test.py --vus 40 --duration 90 --mode stress
"""

from __future__ import annotations

import argparse
import collections
import concurrent.futures
import json
import os
import random
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from typing import Any, Dict, List, Optional, Tuple


def resolve_base_url(cli_url: Optional[str], namespace: str, ingress_name: str) -> str:
    if cli_url:
        return cli_url.rstrip("/")

    env_url = os.getenv("BASE_URL", "").strip()
    if env_url:
        return env_url.rstrip("/")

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
        "Informe manualmente com: python tests/load_test.py --base-url http://localhost:8080",
        file=sys.stderr,
    )
    sys.exit(2)


def percentile(sorted_values: List[float], pct: float) -> float:
    if not sorted_values:
        return 0.0
    idx = (len(sorted_values) - 1) * (pct / 100.0)
    lo = int(idx)
    hi = min(lo + 1, len(sorted_values) - 1)
    frac = idx - lo
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * frac


def execute_http(
    method: str,
    url: str,
    payload: Optional[Dict[str, Any]],
    timeout: float,
) -> Tuple[int, float, Optional[str]]:
    data = None
    headers = {"Accept": "application/json"}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url=url, data=data, headers=headers, method=method)
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            _ = resp.read()
            return resp.status, (time.perf_counter() - start) * 1000.0, None
    except urllib.error.HTTPError as exc:
        _ = exc.read()
        return exc.code, (time.perf_counter() - start) * 1000.0, f"HTTP {exc.code}"
    except Exception as exc:
        return 0, (time.perf_counter() - start) * 1000.0, type(exc).__name__


def pick_scenario(mode: str, ngo_id: int) -> Tuple[str, str, str, Optional[Dict[str, Any]], int]:
    """Retorna (label, method, path, payload, expected_status)."""
    uid = uuid.uuid4().hex[:10]

    if mode == "read":
        choices = [
            ("GET /ngos", "GET", "/ngos", None, 200),
            ("GET /donations", "GET", "/donations", None, 200),
            ("GET /volunteers/:ngo", "GET", f"/volunteers/{ngo_id}", None, 200),
        ]
        return random.choices(choices, weights=[40, 35, 25], k=1)[0]

    # mixed ou stress
    choices = [
        ("GET /ngos", "GET", "/ngos", None, 200),
        ("GET /donations", "GET", "/donations", None, 200),
        ("GET /volunteers/:ngo", "GET", f"/volunteers/{ngo_id}", None, 200),
        (
            "POST /donations",
            "POST",
            "/donations",
            {"ngo_id": ngo_id, "amount": round(random.uniform(10.0, 500.0), 2), "donor_name": f"Load Donor {uid}"},
            201,
        ),
        (
            "POST /volunteers",
            "POST",
            "/volunteers",
            {"name": f"Load Vol {uid}", "email": f"load-vol-{uid}@solidarytech.org", "ngo_id": ngo_id},
            201,
        ),
        (
            "POST /ngos",
            "POST",
            "/ngos",
            {"name": f"Load NGO {uid}", "email": f"load-ngo-{uid}@solidarytech.org", "cause": "Saude", "city": "Curitiba"},
            201,
        ),
    ]
    return random.choices(choices, weights=[35, 30, 15, 10, 5, 5], k=1)[0]


class MetricsStore:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.total = 0
        self.ok = 0
        self.errors = 0
        self.latencies: List[float] = []
        self.by_endpoint: Dict[str, List[float]] = collections.defaultdict(list)
        self.endpoint_errors: Dict[str, int] = collections.defaultdict(int)
        self.error_reasons: Dict[str, int] = collections.defaultdict(int)

    def record(self, label: str, ok: bool, latency_ms: float, reason: Optional[str]) -> None:
        with self.lock:
            self.total += 1
            self.latencies.append(latency_ms)
            self.by_endpoint[label].append(latency_ms)
            if ok:
                self.ok += 1
            else:
                self.errors += 1
                self.endpoint_errors[label] += 1
                self.error_reasons[reason or "Unknown"] += 1

    def snapshot(self) -> Tuple[int, int, int]:
        with self.lock:
            return self.total, self.ok, self.errors


def worker(
    vu_id: int,
    start_delay: float,
    end_time: float,
    base_url: str,
    mode: str,
    ngo_id: int,
    think_time: float,
    timeout: float,
    metrics: MetricsStore,
    stop_event: threading.Event,
) -> None:
    if start_delay > 0:
        if stop_event.wait(start_delay):
            return

    while not stop_event.is_set() and time.monotonic() < end_time:
        label, method, path, payload, expected = pick_scenario(mode, ngo_id)
        status, latency_ms, err = execute_http(method, f"{base_url}{path}", payload, timeout)
        ok = status == expected
        reason = err if not ok else None
        if not ok and reason is None:
            reason = f"HTTP {status} (esperado {expected})"
        metrics.record(label, ok, latency_ms, reason)

        if think_time > 0 and not stop_event.is_set():
            stop_event.wait(think_time)


def main() -> int:
    parser = argparse.ArgumentParser(description="Teste de Carga — SolidaryTech")
    parser.add_argument("--base-url", help="URL base (ex: http://localhost:8080 ou http://<ELB>)")
    parser.add_argument("--namespace", default="solidarytech", help="Namespace K8s (padrão: solidarytech)")
    parser.add_argument("--ingress", default="solidarytech-ingress", help="Nome do Ingress (padrão: solidarytech-ingress)")
    parser.add_argument("--vus", type=int, default=15, help="Usuários virtuais concorrentes (padrão: 15)")
    parser.add_argument("--duration", type=int, default=30, help="Duração total em segundos (padrão: 30)")
    parser.add_argument("--ramp-up", type=float, default=5.0, help="Ramp-up em segundos (padrão: 5)")
    parser.add_argument("--think-time", type=float, default=0.1, help="Pausa entre requisições por VU em segundos (padrão: 0.1)")
    parser.add_argument("--mode", choices=["mixed", "read", "stress"], default="mixed", help="Perfil de carga (padrão: mixed)")
    parser.add_argument("--ngo-id", type=int, default=1, help="ID de ONG existente usado nas requisições (padrão: 1)")
    parser.add_argument("--timeout", type=float, default=15.0, help="Timeout HTTP por requisição em segundos")
    parser.add_argument("--max-error-rate", type=float, default=5.0, help="Taxa máxima de erro (%) para exit code 0 (padrão: 5.0)")
    args = parser.parse_args()

    base_url = resolve_base_url(args.base_url, args.namespace, args.ingress)
    think_time = 0.0 if args.mode == "stress" else args.think_time

    print("=========================================================================")
    print(" SolidaryTech — Teste de Carga")
    print(f" Alvo       : {base_url}")
    print(f" Modo       : {args.mode} | VUs: {args.vus} | Duração: {args.duration}s | Ramp-up: {args.ramp_up}s")
    print(f" Think-time : {think_time}s | Timeout: {args.timeout}s")
    print("=========================================================================\n")

    metrics = MetricsStore()
    stop_event = threading.Event()
    start_ts = time.monotonic()
    end_ts = start_ts + args.duration

    def progress_reporter() -> None:
        last_total = 0
        while not stop_event.wait(5.0):
            elapsed = time.monotonic() - start_ts
            total, ok, errs = metrics.snapshot()
            delta_rps = (total - last_total) / 5.0
            last_total = total
            err_pct = (errs / total * 100.0) if total else 0.0
            print(
                f"  [{elapsed:5.1f}s/{args.duration}s] reqs={total:<6d} ok={ok:<6d} "
                f"err={errs:<4d} ({err_pct:4.1f}%) rps_atual={delta_rps:6.1f}/s"
            )
            if time.monotonic() >= end_ts:
                break

    reporter = threading.Thread(target=progress_reporter, daemon=True)
    reporter.start()

    try:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.vus) as executor:
            futures = []
            for i in range(args.vus):
                delay = (args.ramp_up * i / max(1, args.vus - 1)) if args.vus > 1 and args.ramp_up > 0 else 0.0
                futures.append(
                    executor.submit(
                        worker,
                        i + 1,
                        delay,
                        end_ts,
                        base_url,
                        args.mode,
                        args.ngo_id,
                        think_time,
                        args.timeout,
                        metrics,
                        stop_event,
                    )
                )
            for f in futures:
                f.result()
    except KeyboardInterrupt:
        print("\nInterrompido pelo usuário — consolidando resultados parciais...")
        stop_event.set()
    finally:
        stop_event.set()
        reporter.join(timeout=1.0)

    total_elapsed = max(0.001, time.monotonic() - start_ts)
    all_lat = sorted(metrics.latencies)
    rps = metrics.total / total_elapsed
    err_rate = (metrics.errors / metrics.total * 100.0) if metrics.total else 0.0

    print("\n=========================================================================")
    print(" RESUMO GERAL")
    print("=========================================================================")
    print(f" Duração real     : {total_elapsed:.2f}s")
    print(f" Total requisições: {metrics.total} ({rps:.1f} req/s)")
    print(f" Sucesso / Erro   : {metrics.ok} OK | {metrics.errors} ERROS ({err_rate:.2f}%)")
    if all_lat:
        print(
            f" Latência (ms)    : min={all_lat[0]:.1f} | avg={sum(all_lat)/len(all_lat):.1f} | "
            f"p50={percentile(all_lat, 50):.1f} | p90={percentile(all_lat, 90):.1f} | "
            f"p95={percentile(all_lat, 95):.1f} | p99={percentile(all_lat, 99):.1f} | max={all_lat[-1]:.1f}"
        )

    print("\n POR ENDPOINT")
    print(f" {'Endpoint':<24} {'Reqs':>7} {'Erros':>7} {'Avg(ms)':>9} {'P95(ms)':>9} {'P99(ms)':>9}")
    print(" " + "-" * 69)
    for label in sorted(metrics.by_endpoint.keys()):
        lats = sorted(metrics.by_endpoint[label])
        errs = metrics.endpoint_errors.get(label, 0)
        avg_ms = sum(lats) / len(lats)
        print(
            f" {label:<24} {len(lats):>7d} {errs:>7d} {avg_ms:>9.1f} "
            f"{percentile(lats, 95):>9.1f} {percentile(lats, 99):>9.1f}"
        )

    if metrics.error_reasons:
        print("\n ERROS DETECTADOS")
        for reason, count in sorted(metrics.error_reasons.items(), key=lambda kv: -kv[1]):
            print(f"  - {reason}: {count}")

    print("=========================================================================")
    if err_rate > args.max_error_rate:
        print(f"FALHOU: taxa de erro ({err_rate:.2f}%) acima do limite ({args.max_error_rate:.2f}%).")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
