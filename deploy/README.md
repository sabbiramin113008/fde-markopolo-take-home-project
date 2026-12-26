# Deploying

The live demo uses Lightsail: see `deploy/lightsail.sh` and the main README.

**Lightsail, as code.** `lightsail.cloudformation.yaml` defines the instance, the static IP and the ports (SSH only from the address you pass as `SshCidr`). It passes `cfn-lint` and has not been created as a stack; the live server was made by `lightsail.sh up`, which does the same steps. After the stack exists, copy the client's `orders.csv` and `mock_payments.py` to `/opt/fde/data`, write `/opt/fde/secrets.env`, and run `lightsail.sh ship`.

**Releases to Lightsail.** `lightsail.sh ship` refuses uncommitted code and runs the unit tests, the evaluation gate and the red-team run before it ships the committed code. The `deploy-lightsail` job in `.github/workflows/release.yml` does the same from GitHub after the gate passes. It needs the repository variable `LIGHTSAIL_HOST` and the secret `LIGHTSAIL_SSH_KEY`, and has not been run. `rollback-lightsail.yml` runs `deploy.sh --rollback` over SSH.

The rest of this page describes the EC2 CloudFormation alternative, which has not been run end to end.

One small AWS instance (t4g.small), one encrypted data volume for SQLite, a fixed IP, HTTPS from Caddy at `https://<ip>.sslip.io`. The template is `cloudformation.yaml`. The service is one process on one SQLite file by design (see the main README, limits), so this is one box, not a cluster.

## First time

1. Create the secrets (never in git):

        aws ssm put-parameter --name /fde/approver_keys --type SecureString --value 'rahim:KEY1-at-least-16-chars,karim:KEY2-at-least-16-chars'
        aws ssm put-parameter --name /fde/anthropic_api_key --type SecureString --value 'sk-ant-...'   # or the word none

2. Create the stack. Pick a public subnet. `Image` is the first image (CI publishes `ghcr.io/<owner>/<repo>:<sha>`; make that package public or pre-login the server):

        aws cloudformation deploy --stack-name fde --template-file deploy/cloudformation.yaml --capabilities CAPABILITY_IAM \
          --parameter-overrides Image=ghcr.io/OWNER/REPO:SHA RepoUrl=https://github.com/OWNER/REPO.git VpcId=vpc-... SubnetId=subnet-...

3. Put the client's data on the data volume (they are not in the image or the repo). Use SSM Session Manager (`aws ssm start-session --target <InstanceId>`) and copy `orders.csv` and `mock_payments.py` to `/opt/fde/data/`, then `sudo /opt/fde/deploy/deploy.sh <image>`.
4. `curl https://<ip>.sslip.io/health`.

## Every release

Push to `main`. `release.yml` runs the tests and the evaluation gate. If the gate fails, nothing ships. If it passes, it builds the image, then (when the repository variables `AWS_ROLE_ARN`, `AWS_REGION` and `FDE_INSTANCE_ID` are set) tells the server to deploy it. `deploy.sh` waits for `/health` and puts the previous image back by itself if the new one does not come up, and the job fails.

## Rollback

Run the `rollback` workflow, or on the server `sudo /opt/fde/deploy/deploy.sh --rollback`. The database is on its own volume, so no data moves.

## Changing a policy without a release

Policies live on the data volume at `/opt/fde/data/policies/*.json` (seeded from the repo on first deploy). Add a new version with its `effective_from` date to the brand's file. The service re-reads the file when it changes, keeps the last good copy if the edit is malformed, and records the policy version on every decision. No restart, no deploy.

## Cost

About USD 15 a month on demand (t4g.small, 22 GB of gp3, one fixed IP). For a 7 day review, about USD 3.
