#!/usr/bin/env bash
# Deploy Sahayak to Cloud Run. Reads settings from backend/.env.
# First run: ./deploy.sh setup   (service account, roles, operator-key secret)
# Then:      ./deploy.sh
set -euo pipefail
cd "$(dirname "$0")"
set -a; source backend/.env; set +a

PROJECT="${GOOGLE_CLOUD_PROJECT:?set GOOGLE_CLOUD_PROJECT in backend/.env}"
REGION="${RUN_REGION:-asia-south1}"
SA="sahayak-run@${PROJECT}.iam.gserviceaccount.com"

if [[ "${1:-}" == "setup" ]]; then
  gcloud iam service-accounts create sahayak-run --project "$PROJECT" --display-name "Sahayak Cloud Run" || true
  for role in roles/aiplatform.user roles/datastore.user roles/logging.logWriter roles/secretmanager.secretAccessor; do
    gcloud projects add-iam-policy-binding "$PROJECT" --member "serviceAccount:${SA}" --role "$role" --condition=None >/dev/null
  done
  printf '%s' "${OPERATOR_KEY:?set OPERATOR_KEY in backend/.env}" | \
    gcloud secrets create operator-key --project "$PROJECT" --data-file=- 2>/dev/null || \
    printf '%s' "$OPERATOR_KEY" | gcloud secrets versions add operator-key --project "$PROJECT" --data-file=-
  echo "Setup done. Now run: ./deploy.sh"
  exit 0
fi

# --max-instances 1 + session affinity: state lives in memory (Firestore is a mirror), see PLAN.md.
gcloud run deploy sahayak \
  --project "$PROJECT" --region "$REGION" --source . \
  --service-account "$SA" \
  --allow-unauthenticated \
  --min-instances 0 --max-instances 1 --session-affinity \
  --timeout 3600 --cpu 1 --memory 1Gi --concurrency 40 \
  --set-env-vars "GOOGLE_GENAI_USE_VERTEXAI=TRUE,GOOGLE_CLOUD_PROJECT=${PROJECT},GOOGLE_CLOUD_LOCATION=${GOOGLE_CLOUD_LOCATION},LIVE_MODEL=${LIVE_MODEL},VISION_MODEL=${VISION_MODEL:-gemini-2.5-flash},VOICE_NAME=${VOICE_NAME:-},USE_FIRESTORE=1,MAX_SESSION_SECONDS=${MAX_SESSION_SECONDS:-600},VAD_START_SENSITIVITY=${VAD_START_SENSITIVITY:-LOW},VAD_END_SENSITIVITY=${VAD_END_SENSITIVITY:-HIGH},VAD_SILENCE_MS=${VAD_SILENCE_MS:-700},MAX_LIVE_SESSIONS=${MAX_LIVE_SESSIONS:-5},MAX_SESSIONS_PER_DAY=${MAX_SESSIONS_PER_DAY:-300}" \
  --set-secrets "OPERATOR_KEY=operator-key:latest"
