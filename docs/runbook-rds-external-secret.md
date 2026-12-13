# Runbook — `CreateContainerConfigError` nas Migrations / Secret do RDS desatualizada

Use este runbook sempre que o ambiente (`dev` ou `prod`) for destruído e recriado via Terragrunt ou quando os Jobs de migration (`ngo-migrate` / `donation-migrate`) ficarem presos em `CreateContainerConfigError` e os `Deployment`s da aplicação não subirem.

## Sintoma

- `kubectl get pods -n solidarytech` mostra apenas os Jobs de migration em erro (os `Deployment`s `ngo-service`, `donation-service` e `volunteer-service` ainda não aparecem):
  ```text
  NAME                     READY   STATUS                            RESTARTS   AGE
  donation-migrate-xxxxx   0/1     Init:CreateContainerConfigError   0          2m
  ngo-migrate-xxxxx        0/1     CreateContainerConfigError        0          2m
  ```
- Nos `Events` do Pod (`kubectl describe pod <pod> -n solidarytech`):
  ```text
  Warning  Failed  kubelet  Error: secret "solidarytech-db-credentials" not found
  ```
- O `ExternalSecret` `solidarytech-db-credentials` aparece com `STATUS = SecretSyncedError` e `READY = False`, com `AccessDeniedException` em `secretsmanager:GetSecretValue` no ARN antigo do RDS.

---

## Causa

1. **Novo ARN do RDS a cada recriação:** o Amazon RDS com `manage_master_user_password = true` gera um segredo gerenciado no AWS Secrets Manager com UUID aleatório novo a cada criação (`arn:aws:secretsmanager:...:secret:rds!db-<uuid>-<sufixo>`).
2. **Menor privilégio no IAM (IRSA):** o Terraform atualiza a policy IAM da role `solidarytech-<env>-irsa-external-secrets` para liberar leitura **apenas** no ARN novo. Quando o manifesto `infra/k8s/overlays/<env>/external-secrets.yaml` ainda aponta para o ARN antigo, a AWS retorna `AccessDeniedException`.
3. **Sync Waves do ArgoCD:** as migrations rodam na **Wave `1`** e os `Deployment`s da aplicação na **Wave `2`**. Enquanto a Wave `1` não finalizar como `Completed`, o ArgoCD segura a criação dos `Deployment`s da Wave `2` (evitando pods rodando sem tabelas migradas).

### Cadeia de dependência

```text
AWS Secrets Manager / SSM
        │  (IRSA: solidarytech-<env>-irsa-external-secrets)
        ▼
   SecretStore          ──► precisa estar Valid / Ready=True
        │
        ▼
  ExternalSecret        ──► precisa estar SecretSynced / Ready=True
        │
        ▼
  Secret (nativo K8s)   ──► solidarytech-db-credentials
        │
        ▼
  Wave 1 (Jobs)         ──► ngo-migrate + donation-migrate (Completed)
        │
        ▼
  Wave 2 (Deployments)  ──► ngo-service + donation-service + volunteer-service
```

---

## Diagnóstico passo a passo

### 1. Confirmar que o erro do Pod é Secret ausente

```bash
kubectl describe pod -l job-name=ngo-migrate -n solidarytech
```

Verifique na seção **`Events:`** se a imagem foi baixada (`Successfully pulled image`) e se falhou com `Error: secret "solidarytech-db-credentials" not found`.

### 2. Verificar `SecretStore` e `ExternalSecret`

```bash
kubectl get secretstore,externalsecret -n solidarytech
kubectl describe externalsecret solidarytech-db-credentials -n solidarytech
```

- Se os `SecretStore`s estiverem `Valid / True` e `solidarytech-runtime-config` estiver `SecretSynced / True`, o IRSA está saudável.
- Se `solidarytech-db-credentials` mostrar `AccessDeniedException` em `secretsmanager:GetSecretValue`, confirme o ARN atual do RDS no procedimento abaixo.

---

## Procedimento

### 1. Obter o ARN atual do segredo do RDS na AWS

```bash
aws rds describe-db-instances \
  --db-instance-identifier solidarytech-dev-postgres \
  --region us-east-1 \
  --query 'DBInstances[0].MasterUserSecret.SecretArn' \
  --output text
```

*(Alternativa via Terragrunt: `cd infra/terraform/environments/dev && terragrunt output -raw rds_secret_arn`)*

### 2. Atualizar o ARN no manifesto GitOps

Em `infra/k8s/overlays/dev/external-secrets.yaml`, substitua o valor de `remoteRef.key` nas entradas `username` e `password` pelo ARN obtido no passo anterior.

Faça commit e push na branch `main`:

```bash
git add infra/k8s/overlays/dev/external-secrets.yaml
git commit -m "fix(k8s): update RDS master secret ARN in dev external-secrets"
git push
```

### 3. Destravar o Sync Hook do ArgoCD (se o sync anterior ficou preso na Wave 1)

Se o ArgoCD já estava executando um sync preso esperando `donation-migrate` / `ngo-migrate`, cancele a operação presa e remova os Jobs antigos para o Auto-Sync reexecutar com o commit novo:

No Git Bash / Linux:
```bash
kubectl patch application solidarytech-dev -n argocd --type merge -p '{"operation": null}'
kubectl delete job donation-migrate ngo-migrate -n solidarytech --ignore-not-found
```

No Windows PowerShell 5.1:
```powershell
kubectl patch application solidarytech-dev -n argocd --type merge -p '{\"operation\": null}'
kubectl delete job donation-migrate ngo-migrate -n solidarytech --ignore-not-found
```

---

## Validação

1. Confirme que os dois `ExternalSecret`s estão sincronizados e a Secret foi criada:
   ```bash
   kubectl get externalsecret,secret -n solidarytech
   ```
   Esperado: `solidarytech-db-credentials` com `STATUS = SecretSynced` e `READY = True`.

2. Confirme que as migrations da **Wave 1** finalizaram (`Completed`) e os `Deployment`s da **Wave 2** subiram (`Running` / `1/1`):
   ```bash
   kubectl get deploy,jobs,pods -n solidarytech
   ```

3. Confirme que a Application no ArgoCD está `Synced` e `Healthy`:
   ```bash
   kubectl get application solidarytech-dev -n argocd
   ```
