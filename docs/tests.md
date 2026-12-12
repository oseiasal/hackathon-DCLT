# Testes — SolidaryTech

Os scripts ficam em `tests/` e usam apenas **Python 3 padrão** (não precisa instalar nada).

Por padrão, os dois scripts descobrem o endereço do LoadBalancer automaticamente via `kubectl`. Se quiser apontar para outro alvo (ex.: `port-forward` ou Docker Compose), passe `--base-url http://localhost:8080`.

---

## 1. Smoke Test (`tests/smoke_test.py`)

Valida de ponta a ponta os três microsserviços passando pelo Ingress NGINX:

- **ngo-service:** lista ONGs e cadastra uma nova (PostgreSQL `ngo_db`)
- **donation-service:** cria uma doação para essa ONG e confirma na listagem (PostgreSQL `donation_db` + SQS)
- **volunteer-service:** cadastra um voluntário e consulta pela ONG (DynamoDB + GSI `ngo_id-index`)

**Como rodar:**
```bash
python tests/smoke_test.py
```

Com URL manual:
```bash
python tests/smoke_test.py --base-url http://localhost:8080
```

Retorna exit code `0` se tudo passar e `1` se algum passo falhar.

---

## 2. Teste de Carga (`tests/load_test.py`)

Gera requisições concorrentes nos três serviços e imprime progresso a cada 5s + resumo final com RPS, taxa de erro e latência (`min`, `avg`, `p50`, `p90`, `p95`, `p99`, `max`) por endpoint.

### Modos disponíveis (`--mode`)
- `mixed` (padrão): 80% leituras (`GET`) + 20% escritas (`POST`) — bom para gerar tráfego realista no Grafana e New Relic.
- `read`: 100% `GET` — útil para testar performance sem criar registros no banco.
- `stress`: igual ao `mixed`, mas sem pausa entre requisições (`think-time = 0`) — ideal para forçar CPU e validar o HPA.

### Exemplos

Carga moderada (15 usuários virtuais por 60s):
```bash
python tests/load_test.py --vus 15 --duration 60 --mode mixed
```

Apenas leitura:
```bash
python tests/load_test.py --vus 25 --duration 60 --mode read
```

Stress para testar autoscaling (HPA):
```bash
python tests/load_test.py --vus 40 --duration 120 --mode stress
```

Em outro terminal, acompanhe o HPA e os pods escalando:
```bash
kubectl get hpa,pods -n solidarytech -w
```

### Parâmetros úteis
- `--vus`: quantidade de usuários simultâneos (padrão: `15`)
- `--duration`: duração em segundos (padrão: `30`)
- `--ramp-up`: tempo de subida gradual dos usuários em segundos (padrão: `5`)
- `--max-error-rate`: limite de erro em `%` para considerar o teste aprovado (padrão: `5.0`)
