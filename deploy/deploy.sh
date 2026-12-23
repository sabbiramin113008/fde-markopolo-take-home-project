#!/usr/bin/env bash
# Runs ON the server. Usage: deploy.sh <image>   |   deploy.sh --rollback
# Deploys the image, waits for /health, and puts the previous image back if the new one is not healthy.
set -euo pipefail
cd /opt/fde
STATE=/opt/fde/current_image
PREV=/opt/fde/previous_image
PREFIX=${SSM_PREFIX:-/fde}

if [ "${1:-}" = "--rollback" ]; then
  [ -f "$PREV" ] || { echo "no previous image recorded"; exit 1; }
  IMAGE=$(cat "$PREV")
else
  IMAGE=${1:?usage: deploy.sh <image> | --rollback}
fi
CURRENT=$(cat "$STATE" 2>/dev/null || true)

# Secrets. Lightsail and any plain server: a root-only file /opt/fde/secrets.env. AWS with an instance role: SSM.
if [ -f /opt/fde/secrets.env ]; then
  { cat /opt/fde/secrets.env; echo "FDE_MODEL=${FDE_MODEL:-claude-haiku-5-5}"; } > /opt/fde/.env.new
else
  REGION=${AWS_REGION:-$(curl -s -H "X-aws-ec2-metadata-token: $(curl -s -X PUT -H 'X-aws-ec2-metadata-token-ttl-seconds: 60' http://169.254.169.254/latest/api/token)" http://169.254.169.254/latest/meta-data/placement/region)}
  {
    echo "FDE_APPROVER_KEYS=$(aws ssm get-parameter --region "$REGION" --name "$PREFIX/approver_keys" --with-decryption --query Parameter.Value --output text)"
    k=$(aws ssm get-parameter --region "$REGION" --name "$PREFIX/anthropic_api_key" --with-decryption --query Parameter.Value --output text 2>/dev/null || true)
    [ -n "$k" ] && [ "$k" != "none" ] && echo "ANTHROPIC_API_KEY=$k"
    echo "FDE_MODEL=${FDE_MODEL:-claude-haiku-5-5}"
  } > /opt/fde/.env.new
fi
chmod 600 /opt/fde/.env.new && mv /opt/fde/.env.new /opt/fde/.env

# Policies live on the data volume so they can change without a release. Seeded once from the repo.
mkdir -p /opt/fde/data/policies
[ -n "$(ls -A /opt/fde/data/policies 2>/dev/null)" ] || cp /opt/fde/repo/policies/*.json /opt/fde/data/policies/

export IMAGE SITE=$(cat /opt/fde/site)
# An image built on this server has no registry to pull from.
docker image inspect "$IMAGE" >/dev/null 2>&1 || docker compose -f deploy/docker-compose.yml pull app
docker compose -f deploy/docker-compose.yml up -d --remove-orphans

healthy() { for _ in $(seq 1 30); do
  docker compose -f deploy/docker-compose.yml exec -T app python -c "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health', timeout=2)" >/dev/null 2>&1 && return 0
  sleep 2; done; return 1; }

if healthy; then
  [ -n "$CURRENT" ] && [ "$CURRENT" != "$IMAGE" ] && echo "$CURRENT" > "$PREV"
  echo "$IMAGE" > "$STATE"
  echo "deployed $IMAGE"
else
  echo "UNHEALTHY: $IMAGE did not come up"
  if [ -n "$CURRENT" ] && [ "$CURRENT" != "$IMAGE" ]; then
    export IMAGE="$CURRENT"
    docker compose -f deploy/docker-compose.yml up -d app
    echo "rolled back to $CURRENT"
  fi
  exit 1
fi
