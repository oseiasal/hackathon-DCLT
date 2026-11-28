#!/usr/bin/env bash
set -euo pipefail

# =============================================================================
# SolidaryTech — Smoke Test End-to-End (Amazon EKS + Ingress NGINX)
# Valida ExternalSecrets, Rollout dos 3 Deployments e o fluxo HTTP completo:
#   - ngo-service       (RDS PostgreSQL ngo_db)
#   - donation-service  (RDS PostgreSQL donation_db + AWS SQS via IRSA)
#   - volunteer-service (AWS DynamoDB + GSI ngo_id-index via IRSA)
#
# Uso:
#   ./scripts/smoke_test_k8s.sh
#   BASE_URL="http://<NLB-DNS>" ./scripts/smoke_test_k8s.sh
# =============================================================================

APP_NAMESPACE="${APP_NAMESPACE:-solidarytech}"
INGRESS_NAME="${INGRESS_NAME:-solidarytech-ingress}"
BASE_URL="${BASE_URL:-}"
TIMEOUT="${TIMEOUT:-15}"

PASS=0
FAIL=0

pass() { echo "  [PASS] $1"; PASS=$((PASS + 1)); }
fail() { echo "  [FAIL] $1" >&2; FAIL=$((FAIL + 1)); }

echo "==> [1/4] Verificando pré-requisitos (kubectl, curl)..."
for cmd in kubectl curl; do
  if ! command -v "${cmd}" >/dev/null 2>&1; then
    echo "ERRO: comando '${cmd}' não encontrado no PATH." >&2
    exit 1
  fi
done

echo "==> [2/4] Verificando saúde do Kubernetes no namespace '${APP_NAMESPACE}'..."
for es in solidarytech-db-credentials solidarytech-runtime-config; do
  STATUS="$(kubectl get externalsecret "${es}" -n "${APP_NAMESPACE}" -o jsonpath='{.status.conditions[?(@.type=="Ready")].status}' 2>/dev/null || true)"
  if [[ "${STATUS}" == "True" ]]; then
    pass "ExternalSecret '${es}' sincronizado (Ready=True)"
  else
    fail "ExternalSecret '${es}' não está Ready (status='${STATUS:-desconhecido}')"
  fi
done

for deploy in ngo-service donation-service volunteer-service; do
  if kubectl rollout status "deployment/${deploy}" -n "${APP_NAMESPACE}" --timeout=60s >/dev/null 2>&1; then
    pass "Deployment '${deploy}' pronto"
  else
    fail "Deployment '${deploy}' não está pronto"
  fi
done

echo "==> [3/4] Resolvendo endpoint público do Ingress..."
if [[ -z "${BASE_URL}" ]]; then
  LB_HOST="$(kubectl get ingress "${INGRESS_NAME}" -n "${APP_NAMESPACE}" -o jsonpath='{.status.loadBalancer.ingress[0].hostname}' 2>/dev/null || true)"
  if [[ -z "${LB_HOST}" ]]; then
    LB_HOST="$(kubectl get ingress "${INGRESS_NAME}" -n "${APP_NAMESPACE}" -o jsonpath='{.status.loadBalancer.ingress[0].ip}' 2>/dev/null || true)"
  fi
  if [[ -z "${LB_HOST}" ]]; then
    LB_HOST="$(kubectl get svc -n ingress-nginx -l app.kubernetes.io/component=controller -o jsonpath='{.items[0].status.loadBalancer.ingress[0].hostname}' 2>/dev/null || true)"
  fi
  if [[ -z "${LB_HOST}" ]]; then
    echo "ERRO: não foi possível obter o hostname/IP do Ingress '${INGRESS_NAME}'." >&2
    echo "Dica: informe manualmente com BASE_URL=http://<host> ./scripts/smoke_test_k8s.sh" >&2
    exit 1
  fi
  BASE_URL="http://${LB_HOST}"
fi
echo "  Alvo: ${BASE_URL}"

http_check() {
  local label="$1"
  local method="$2"
  local path="$3"
  local expected_code="$4"
  local body="${5:-}"
  local tmp_file
  tmp_file="$(mktemp)"

  local code
  if [[ -n "${body}" ]]; then
    code="$(curl -sS -m "${TIMEOUT}" -o "${tmp_file}" -w "%{http_code}" \
      -X "${method}" -H "Content-Type: application/json" -d "${body}" \
      "${BASE_URL}${path}" || echo "000")"
  else
    code="$(curl -sS -m "${TIMEOUT}" -o "${tmp_file}" -w "%{http_code}" \
      -X "${method}" "${BASE_URL}${path}" || echo "000")"
  fi

  LAST_BODY="$(cat "${tmp_file}")"
  rm -f "${tmp_file}"

  if [[ "${code}" == "${expected_code}" ]]; then
    pass "${label} (${method} ${path} -> HTTP ${code})"
  else
    fail "${label} (${method} ${path} -> esperado HTTP ${expected_code}, recebido HTTP ${code} | body: ${LAST_BODY})"
  fi
}

echo "==> [4/4] Executando testes funcionais E2E via Ingress..."
RUN_ID="$(date +%s)"

# 1. NGO Service (PostgreSQL)
http_check "Listar ONGs" "GET" "/ngos" "200"
http_check "Cadastrar ONG (smoke)" "POST" "/ngos" "201" \
  "{\"name\":\"Smoke NGO ${RUN_ID}\",\"email\":\"smoke-${RUN_ID}@solidarytech.org\",\"cause\":\"Educacao\",\"city\":\"Sao Paulo\"}"

NGO_ID="$(echo "${LAST_BODY}" | sed -n 's/.*"id"[[:space:]]*:[[:space:]]*\([0-9][0-9]*\).*/\1/p' | head -n1)"
NGO_ID="${NGO_ID:-1}"

# 2. Donation Service (PostgreSQL + SQS via IRSA)
http_check "Registrar doação (RDS + SQS)" "POST" "/donations" "201" \
  "{\"ngo_id\":${NGO_ID},\"amount\":50.00,\"donor_name\":\"Smoke Tester ${RUN_ID}\"}"
http_check "Listar doações" "GET" "/donations" "200"

# 3. Volunteer Service (DynamoDB + GSI via IRSA)
http_check "Cadastrar voluntário (DynamoDB)" "POST" "/volunteers" "201" \
  "{\"name\":\"Smoke Voluntario ${RUN_ID}\",\"email\":\"vol-${RUN_ID}@solidarytech.org\",\"ngo_id\":${NGO_ID}}"
http_check "Consultar voluntários por ONG (GSI)" "GET" "/volunteers/${NGO_ID}" "200"

echo ""
echo "=========================================="
echo " Smoke Test SolidaryTech: ${PASS} PASS | ${FAIL} FAIL"
echo "=========================================="

if [[ "${FAIL}" -gt 0 ]]; then
  exit 1
fi
