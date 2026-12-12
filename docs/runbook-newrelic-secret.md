# Runbook — Chave do New Relic ausente ou placeholder no OTel Collector

Use este runbook sempre que o ambiente `dev` for recriado do zero ou quando os traces pararem de aparecer no **New Relic APM**.

## Sintoma

- Traces não chegam no New Relic APM mesmo com os microsserviços rodando.
- Nos logs do `otel-collector` aparece:
  ```text
  Configuration references unset environment variable {"name": "NEW_RELIC_LICENSE_KEY"}
  ```
  ou erro de autenticação (`401` / `403` / `Unauthenticated`) ao exportar para `otlp.nr-data.net:4317`.
- A Secret `otel-newrelic-secret` (namespace `observability`) ainda contém o valor inicial `REPLACE_ME_IN_AWS_SSM`.

## Causa

1. O Terraform cria `/solidarytech/dev/new_relic_license_key` no AWS SSM com o placeholder `REPLACE_ME_IN_AWS_SSM` para nunca versionar a chave no Git.
2. O `ExternalSecret` `otel-newrelic-secret` tem `refreshInterval: 1h`, então não atualiza a Secret imediatamente após editar o SSM.
3. O pod `otel-collector` só lê a variável de ambiente `NEW_RELIC_LICENSE_KEY` ao iniciar — se subir antes da Secret existir ou antes do sync, fica sem a chave até ser reiniciado.

---

## Procedimento

### 1. Gravar a Ingest License Key real no AWS SSM

```bash
aws ssm put-parameter \
  --name "/solidarytech/dev/new_relic_license_key" \
  --type "SecureString" \
  --value "<SUA_NEW_RELIC_INGEST_KEY>" \
  --overwrite \
  --region us-east-1
```

### 2. Forçar a sincronização do ExternalSecret (sem esperar 1h)

No Git Bash / Linux:
```bash
kubectl annotate externalsecret otel-newrelic-secret -n observability force-sync=$(date +%s) --overwrite
```

No PowerShell:
```powershell
kubectl annotate externalsecret otel-newrelic-secret -n observability force-sync=1 --overwrite
```

### 3. Reiniciar o OTel Collector para carregar a nova Secret

```bash
kubectl rollout restart deployment/otel-collector-opentelemetry-collector -n observability
kubectl rollout status deployment/otel-collector-opentelemetry-collector -n observability
```

### 4. Validar

1. Confirme nos logs que o collector subiu sem o warning de `NEW_RELIC_LICENSE_KEY` e sem erros de exportação:
   ```bash
   kubectl logs -n observability -l app.kubernetes.io/name=opentelemetry-collector --tail=30
   ```
2. Gere tráfego real nos 3 microsserviços:
   ```bash
   python tests/smoke_test.py
   ```
3. Aguarde ~1 minuto e valide os serviços e traces distribuídos em **New Relic → APM & Services**.
