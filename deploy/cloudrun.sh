#!/usr/bin/env bash
# Host the whole site LIVE on Google Cloud Run: one URL that serves the site and the live API from one container
# (docker/host.Dockerfile + `make live`), so every visitor's landing page and Live run page compute fresh episodes.
# Optional for the hackathon (`make live` / `make docker-live` do the same on your machine).
# This is the owner's step: it needs your own Google Cloud project with billing, and it creates a PUBLIC endpoint.
#
#   PROJECT=my-project REGION=us-central1 bash deploy/cloudrun.sh
#
# The printed URL is the live site. Optionally set it as the GitHub repo variable LIVE_URL so the GitHub Pages copy of
# the site also runs live against it. Cost control: scales to zero when idle; LIVE_WORKERS simultaneous runs per
# instance (more visitors get the recorded replay, labelled as such); at most MAX_INSTANCES instances; 300 s per request.
set -euo pipefail
: "${PROJECT:?set PROJECT}"; REGION="${REGION:-us-central1}"; SERVICE="${SERVICE:-lockstep-live}"; MAX_INSTANCES="${MAX_INSTANCES:-2}"
cd "$(dirname "$0")/.."
IMAGE="$REGION-docker.pkg.dev/$PROJECT/lockstep/$SERVICE"
gcloud artifacts repositories describe lockstep --project "$PROJECT" --location "$REGION" >/dev/null 2>&1 \
  || gcloud artifacts repositories create lockstep --project "$PROJECT" --location "$REGION" --repository-format docker
gcloud builds submit --project "$PROJECT" --region "$REGION" --tag "$IMAGE" --file docker/host.Dockerfile . 2>/dev/null \
  || gcloud builds submit --project "$PROJECT" --region "$REGION" --config <(printf 'steps:\n- name: gcr.io/cloud-builders/docker\n  args: [build, -f, docker/host.Dockerfile, -t, %s, .]\nimages: [%s]\n' "$IMAGE" "$IMAGE") .
gcloud run deploy "$SERVICE" --project "$PROJECT" --region "$REGION" --image "$IMAGE" \
  --command make --args live,LIVE_HOST=0.0.0.0 --set-env-vars LIVE_WORKERS=2 \
  --cpu 2 --memory 4Gi --concurrency 16 --max-instances "$MAX_INSTANCES" --min-instances 0 --timeout 300 \
  --allow-unauthenticated
gcloud run services describe "$SERVICE" --project "$PROJECT" --region "$REGION" --format 'value(status.url)'
