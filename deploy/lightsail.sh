#!/usr/bin/env bash
# Create or update the Lightsail deployment from a laptop. This is the path the live demo uses.
#
#   AWS_PROFILE=personal deploy/lightsail.sh up  <orders.csv> <mock_payments.py> <domain>
#   AWS_PROFILE=personal deploy/lightsail.sh ship                # test, then build the last commit on the server and deploy it
#   AWS_PROFILE=personal deploy/lightsail.sh rollback
#
# `up` makes: one Ubuntu 24.04 instance (micro_3_1, 1 GB), one static IP, ports 22/80/443.
# Approver keys are generated and written to the server in a root-only file. They are printed once.
# Needs: aws cli, ssh, scp, tar, git, python3. Run `up` once. It stops if the instance already exists.
set -euo pipefail
REGION=${AWS_REGION:-ap-south-1}
NAME=${FDE_NAME:-fde-agent}
BUNDLE=${FDE_BUNDLE:-micro_3_1}
KEY=${FDE_KEY:-$HOME/.ssh/$NAME.pem}
export AWS_DEFAULT_REGION=$REGION
ROOT=$(cd "$(dirname "$0")/.." && pwd)

ip() { aws lightsail get-static-ip --static-ip-name "$NAME-ip" --query staticIp.ipAddress --output text; }
ssh_() { ssh -i "$KEY" -o StrictHostKeyChecking=accept-new "ubuntu@$(ip)" "$@"; }

# A release is the committed code, after the same gate CI runs. Nothing uncommitted can reach the server.
gate() {
  if [ -n "$(git -C "$ROOT" status --porcelain)" ]; then
    echo "refusing to ship: there are uncommitted changes. Commit first, so the server runs exactly what git holds." >&2; exit 1
  fi
  if [ "${FDE_SKIP_GATE:-}" = "1" ]; then echo "WARNING: FDE_SKIP_GATE=1, tests and evaluation skipped" >&2; return; fi
  local py="${FDE_PYTHON:-$ROOT/.venv/bin/python}"
  (cd "$ROOT" && "$py" -W ignore -m unittest discover -s tests -t . && "$py" eval/run_eval.py --min 0.95 >/dev/null \
    && "$py" eval/redteam.py --n 300 >/dev/null) || { echo "refusing to ship: tests, evaluation or red-team run failed" >&2; exit 1; }
}

upload_source() {
  git -C "$ROOT" archive --format=tar.gz HEAD -o /tmp/fde-src.tgz
  scp -i "$KEY" /tmp/fde-src.tgz "ubuntu@$(ip):/tmp/src.tgz"
  ssh_ 'cd /opt/fde/repo && tar -xzf /tmp/src.tgz && ln -sfn /opt/fde/repo/deploy /opt/fde/deploy'
}

ship() {
  gate
  upload_source
  local tag="v$(date +%Y%m%d%H%M%S)"
  ssh_ "set -e; cd /opt/fde/repo && sudo docker build -q -t fde-agent:$tag . && sudo /opt/fde/deploy/deploy.sh fde-agent:$tag"
}

case "${1:-}" in
  up)
    ORDERS=${2:?orders.csv}; MOCK=${3:?mock_payments.py}; DOMAIN=${4:-}
    aws lightsail get-instance --instance-name "$NAME" >/dev/null 2>&1 && { echo "$NAME already exists"; exit 1; }
    cat > /tmp/fde-userdata.sh <<'UD'
#!/bin/bash
set -ex
export DEBIAN_FRONTEND=noninteractive
apt-get update -y
apt-get install -y docker.io docker-compose-v2 curl
systemctl enable --now docker
mkdir -p /opt/fde/data /opt/fde/repo
chown -R ubuntu:ubuntu /opt/fde
touch /opt/fde/.ready
UD
    aws lightsail create-instances --instance-names "$NAME" --availability-zone "${REGION}a" --blueprint-id ubuntu_24_04 \
      --bundle-id "$BUNDLE" --user-data file:///tmp/fde-userdata.sh --tags key=project,value=fde >/dev/null
    aws lightsail allocate-static-ip --static-ip-name "$NAME-ip" >/dev/null
    until [ "$(aws lightsail get-instance --instance-name "$NAME" --query instance.state.name --output text)" = running ]; do sleep 5; done
    aws lightsail attach-static-ip --static-ip-name "$NAME-ip" --instance-name "$NAME" >/dev/null
    aws lightsail put-instance-public-ports --instance-name "$NAME" \
      --port-infos fromPort=22,toPort=22,protocol=tcp fromPort=80,toPort=80,protocol=tcp fromPort=443,toPort=443,protocol=tcp >/dev/null
    mkdir -p "$(dirname "$KEY")"
    aws lightsail download-default-key-pair --query privateKeyBase64 --output text > "$KEY"; chmod 600 "$KEY"
    until ssh_ 'test -f /opt/fde/.ready' 2>/dev/null; do sleep 10; done
    A=$(python3 -c "import secrets;print('rahim-'+secrets.token_urlsafe(18))"); B=$(python3 -c "import secrets;print('karim-'+secrets.token_urlsafe(18))")
    scp -i "$KEY" "$ORDERS" "$MOCK" "ubuntu@$(ip):/opt/fde/data/"
    upload_source
    SITE=${DOMAIN:+$DOMAIN, }$(ip).sslip.io
    ssh_ "echo '$SITE' | sudo tee /opt/fde/site >/dev/null; printf 'FDE_APPROVER_KEYS=rahim:$A,karim:$B\nFDE_ORDERS_CSV=/data/orders.csv\n' | sudo tee /opt/fde/secrets.env >/dev/null; sudo chmod 600 /opt/fde/secrets.env; sudo chown -R 10001 /opt/fde/data"
    echo "Approver keys (shown once): rahim:$A  karim:$B"
    echo "Server IP $(ip). ${DOMAIN:+Point an A record for $DOMAIN at it (DNS only) before the first ship, or HTTPS for that name fails.}"
    ship
    ;;
  ship) ship ;;
  rollback) ssh_ 'sudo /opt/fde/deploy/deploy.sh --rollback' ;;
  *) sed -n 2,12p "$0"; exit 1 ;;
esac
