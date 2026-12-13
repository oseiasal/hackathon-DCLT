# Troubleshooting — SolidaryTech (EKS + ArgoCD)

Guia rápido com os problemas mais comuns no ambiente `dev` e os comandos que resolvem.

## 1. Começando a investigação

Quando algo não sobe no namespace `solidarytech`:

```bash
kubectl get pods -n solidarytech
kubectl describe pod <nome-do-pod> -n solidarytech
kubectl logs <nome-do-pod> -n solidarytech
```

Olhe sempre a seção **Events** no final do `describe` — quase sempre o motivo real está ali.

---

## 2. Pod em `CreateContainerConfigError` (Secret não encontrada)

Se os eventos mostrarem `Error: secret "solidarytech-db-credentials" not found`, o External Secrets Operator não conseguiu sincronizar a credencial da AWS.

Verifique o `ExternalSecret` e o `SecretStore`:

```bash
kubectl describe externalsecret,secretstore -n solidarytech
kubectl get pods -n external-secrets
```

**Causa mais comum:** ao destruir e recriar o ambiente `dev`, o RDS gera um novo segredo no AWS Secrets Manager (com ARN novo). O arquivo `infra/k8s/overlays/dev/external-secrets.yaml` fica apontando para o ARN antigo e retorna `AccessDeniedException`.

**Como resolver:**
1. Pegue o ARN atual na policy da role `solidarytech-dev-irsa-external-secrets` (ou no output do Terragrunt):
   ```bash
   aws iam get-role-policy \
     --role-name solidarytech-dev-irsa-external-secrets \
     --policy-name secretsmanager-and-ssm-read \
     --region us-east-1
   ```
2. Atualize o ARN em `infra/k8s/overlays/dev/external-secrets.yaml` e faça `git push`.

> Para o passo a passo completo (incluindo diagrama da cadeia ESO/Sync Waves e destravamento do ArgoCD), consulte o runbook dedicado em [docs/runbook-rds-external-secret.md](./runbook-rds-external-secret.md).

---

## 3. ArgoCD não sincroniza um commit novo (travado em Sync Hook)

Se você fez `git push`, a app aparece `OutOfSync`, mas nada muda, confira o status da aplicação:

```bash
kubectl describe application solidarytech-dev -n argocd
```

Se aparecer `waiting for completion of hook batch/Job/donation-migrate`, o sync anterior travou esperando um job que não vai terminar sem o commit novo.

**Como destravar:**

No Git Bash / Linux:
```bash
kubectl patch application solidarytech-dev -n argocd --type merge -p '{"operation": null}'
kubectl delete job donation-migrate ngo-migrate -n solidarytech
```

No Windows PowerShell 5.1 (escape as aspas do JSON):
```powershell
kubectl patch application solidarytech-dev -n argocd --type merge -p '{\"operation\": null}'
kubectl delete job donation-migrate ngo-migrate -n solidarytech
```

Isso cancela o sync preso e apaga os jobs antigos. Em poucos segundos o Auto-Sync do ArgoCD aplica o commit novo e recria as migrations.

---

## 4. `terragrunt destroy` falha com `DependencyViolation` na VPC

Acontece quando o EKS é destruído sem remover antes os Services do tipo `LoadBalancer` (como o `ingress-nginx`). A AWS deixa um Security Group órfão (`k8s-elb-...`) preso na VPC.

**Para evitar:** antes de rodar `terragrunt destroy`, remova os LoadBalancers pelo Kubernetes e aguarde ~1 minuto:

```bash
kubectl delete svc --all-namespaces --field-selector spec.type=LoadBalancer
```

**Se já travou:** liste os Security Groups da VPC, apague o `k8s-elb-*` manualmente e rode o `destroy` novamente:

```bash
aws ec2 describe-security-groups --region us-east-1 --filters Name=vpc-id,Values=<vpc-id>
aws ec2 delete-security-group --region us-east-1 --group-id <sg-id>
```

---

## 5. Acessos rápidos (Port-forward)

**Ingress NGINX (APIs locais em `http://localhost:8080`):**
```bash
kubectl port-forward svc/ingress-nginx-controller -n ingress-nginx 8080:80
```

**Grafana (`http://localhost:3000`, usuário `admin`):**
```bash
kubectl port-forward svc/kube-prometheus-stack-grafana -n observability 3000:80
```

Para pegar a senha do Grafana (Git Bash):
```bash
kubectl get secret kube-prometheus-stack-grafana -n observability -o jsonpath="{.data.admin-password}" | base64 -d; echo
```

---

## 6. Traces não aparecem no New Relic APM

Consulte o runbook dedicado em [docs/runbook-newrelic-secret.md](./runbook-newrelic-secret.md).
