#!/usr/bin/env bash
set -euo pipefail

# =============================================================================
# SolidaryTech — Bootstrap GitOps (Amazon EKS + ArgoCD App of Apps)
# Configura kubeconfig, instala ArgoCD via Helm e aplica project.yaml + root-app.yaml.
# O ArgoCD assume declarativamente ingress-nginx, external-secrets e solidarytech-dev.
# =============================================================================

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"

AWS_REGION="${AWS_REGION:-us-east-1}"
ENVIRONMENT="${ENVIRONMENT:-dev}"
EKS_CLUSTER_NAME="${EKS_CLUSTER_NAME:-solidarytech-${ENVIRONMENT}-eks}"
ARGOCD_NAMESPACE="${ARGOCD_NAMESPACE:-argocd}"
APP_NAMESPACE="${APP_NAMESPACE:-solidarytech}"

echo "==> [1/5] Validando pré-requisitos (aws, kubectl, helm)..."
for cmd in aws kubectl helm; do
  if ! command -v "${cmd}" >/dev/null 2>&1; then
    echo "ERRO: comando '${cmd}' não encontrado no PATH." >&2
    exit 1
  fi
done

echo "==> [2/5] Configurando kubeconfig para o cluster EKS '${EKS_CLUSTER_NAME}' (${AWS_REGION})..."
aws eks update-kubeconfig --region "${AWS_REGION}" --name "${EKS_CLUSTER_NAME}"
kubectl get nodes

echo "==> [3/5] Instalando/atualizando ArgoCD via Helm..."
helm repo add argo https://argoproj.github.io/argo-helm >/dev/null 2>&1 || true
helm repo update >/dev/null

helm upgrade --install argocd argo/argo-cd \
  --namespace "${ARGOCD_NAMESPACE}" \
  --create-namespace \
  --set server.service.type=ClusterIP \
  --wait \
  --timeout 5m

echo "==> [4/5] Aplicando AppProject e Root App (App of Apps)..."
kubectl apply -f "${REPO_ROOT}/infra/k8s/argocd/project.yaml"
kubectl apply -f "${REPO_ROOT}/infra/k8s/argocd/root-app.yaml"

echo "==> [5/5] Status inicial das Applications no ArgoCD..."
sleep 5
kubectl get applications -n "${ARGOCD_NAMESPACE}"

ARGOCD_PASS="$(kubectl -n "${ARGOCD_NAMESPACE}" get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' 2>/dev/null | base64 -d || true)"

echo ""
echo "=== Acesso à UI do ArgoCD ==="
echo "  Comando:  kubectl port-forward svc/argocd-server -n ${ARGOCD_NAMESPACE} 8080:443"
echo "  URL:      https://localhost:8080"
echo "  Usuário:  admin"
if [[ -z "${CI:-}" && -n "${ARGOCD_PASS}" ]]; then
  echo "  Senha:    ${ARGOCD_PASS}"
else
  echo "  Senha:    kubectl -n ${ARGOCD_NAMESPACE} get secret argocd-initial-admin-secret -o jsonpath='{.data.password}' | base64 -d"
fi
echo ""
echo "Acompanhe a sincronização das Sync Waves (-2 -> -1 -> 0):"
echo "  kubectl get applications -n ${ARGOCD_NAMESPACE} -w"
echo "  kubectl get pods,ingress -n ${APP_NAMESPACE}"
