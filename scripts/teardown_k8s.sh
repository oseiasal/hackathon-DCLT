#!/usr/bin/env bash
set -euo pipefail

# =============================================================================
# SolidaryTech — Teardown GitOps (Amazon EKS + ArgoCD)
# Remove solidarytech-root em cascata (liberando NLB/ENIs do ingress-nginx na AWS),
# desinstala o ArgoCD via Helm e limpa namespaces antes de `terragrunt destroy`.
# =============================================================================

AWS_REGION="${AWS_REGION:-us-east-1}"
EKS_CLUSTER_NAME="${EKS_CLUSTER_NAME:-solidarytech-dev-eks}"
ARGOCD_NAMESPACE="${ARGOCD_NAMESPACE:-argocd}"
APP_NAMESPACE="${APP_NAMESPACE:-solidarytech}"

echo "==> [1/4] Validando ferramentas e conectando ao cluster '${EKS_CLUSTER_NAME}'..."
for cmd in aws kubectl helm; do
  if ! command -v "${cmd}" >/dev/null 2>&1; then
    echo "ERRO: comando '${cmd}' não encontrado no PATH." >&2
    exit 1
  fi
done
aws eks update-kubeconfig --region "${AWS_REGION}" --name "${EKS_CLUSTER_NAME}"

echo "==> [2/4] Removendo Root App do ArgoCD (deleção em cascata das Applications + NLB)..."
kubectl delete application solidarytech-root -n "${ARGOCD_NAMESPACE}" --ignore-not-found=true --wait=true --timeout=300s || true
kubectl delete appproject solidarytech -n "${ARGOCD_NAMESPACE}" --ignore-not-found=true || true

echo "==> [3/4] Garantindo remoção de ingress-nginx e external-secrets (Load Balancers / ENIs)..."
kubectl delete namespace "${APP_NAMESPACE}" --ignore-not-found=true --wait=true --timeout=180s
kubectl delete namespace ingress-nginx --ignore-not-found=true --wait=true --timeout=180s
kubectl delete namespace external-secrets --ignore-not-found=true --wait=true --timeout=180s

echo "==> [4/4] Desinstalando ArgoCD..."
if helm status argocd -n "${ARGOCD_NAMESPACE}" >/dev/null 2>&1; then
  helm uninstall argocd -n "${ARGOCD_NAMESPACE}" --wait --timeout 5m
fi
kubectl delete namespace "${ARGOCD_NAMESPACE}" --ignore-not-found=true --wait=true --timeout=180s

echo ""
echo "Teardown GitOps concluído! Cluster limpo para 'terragrunt destroy'."
