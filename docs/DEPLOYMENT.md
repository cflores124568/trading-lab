# Rebuild the AWS demo

The [Terraform stack](../infra/) creates a separate IPv4 VPC, public subnet,
internet route, Elastic IP and Ubuntu 24.04 ARM64 instance. The security group has no inbound
rules. Root Compose binds Nginx to host loopback only. It serves SolidJS
and proxies /api to FastAPI. The API remains unauthenticated and allows
writes. Treat everyone with tunnel or host access as a trusted operator.
Never publish this workspace as a public demo. Use demo data only.

## Operator access

After launch, run this on your workstation with the operator profile,
region and instance ID selected. IAM must allow the forwarding document.
See [AWS port forwarding](https://docs.aws.amazon.com/systems-manager/latest/userguide/session-manager-working-with-sessions-start.html).

```bash
aws ssm start-session --target "${id:?}" \
  --document-name AWS-StartPortForwardingSession \
  --parameters '{"portNumber":["80"],"localPortNumber":["18080"]}'
```

Keep the session open. Visit http://127.0.0.1:18080 in a trusted browser.
Close the tunnel when finished. Local Compose users can still open
http://127.0.0.1 directly.

### Existing hosts

Merging does not update running hosts. Verify SSM access first. Keep the
original Terraform revision pinned and review the plan for removal of
HTTP ingress only. Stop if replacement or unrelated changes appear.
After approval and application, verify all attached security groups.
Update the root Compose web binding on the host in a reviewed maintenance
window and run `docker compose up -d --no-deps web` from the project directory.
Check `docker compose port web 80` returns `127.0.0.1:80`. Check the legacy
host separately. Verify operator access and remove public HTTP access
on that host before migration. Remove old external links. Treat previously
published addresses as known even after removal from the guide. Neither the Terraform change nor the root Compose policy
covers independent deployments such as backend/docker-compose.yml.

The new demo, state bucket and password parameter use Northern California
(us-west-1). The original trading-lab host in Virginia (us-east-1) stays outside both states.
Do not import it or reuse its security group. See [ADR 004](adr/004-rebuild-demo.md)
and [ADR 005](adr/005-session-manager.md).

## Budget and prerequisites

No known Free Plan exclusion for this configuration. Check credits, plan
expiry (2027-02-27), EC2 vCPU and public IPv4 quotas before running two
hosts. Check that the selected Canonical image is Free Tier eligible.
For 730 hours in us-west-1 before credits, excluding the old host and tax:

| Item | Calculation | USD/month |
| --- | --- | ---: |
| [Linux t4g.small](https://aws.amazon.com/ec2/instance-types/t4/) | 730 × $0.0200, Standard credits | 14.60 |
| [Encrypted gp3](https://aws.amazon.com/ebs/pricing/) | 30 GiB × $0.096, baseline throughput and IOPS | 2.88 |
| [One Elastic IP](https://aws.amazon.com/vpc/pricing/) | 730 × $0.005, including idle hours | 3.65 |
| [S3 Standard](https://aws.amazon.com/s3/pricing/) | $0.026/GB including versions, $0.0055/1k PUT/LIST and $0.00044/1k GET | <0.01 at 100 MB, 500 writes/lists and 1k reads |
| [Internet egress](https://aws.amazon.com/ec2/pricing/on-demand/) | first 100 GB/month shared across services, then typically $0.09/GB | 0 within allowance |
| [KMS requests](https://aws.amazon.com/kms/pricing/) | AWS-managed keys, $0.03/10k eligible symmetric requests beyond free allowance | 0 at demo volume |

Allow about **$21.14/month** with light usage. Versioned state and lock
objects accumulate. [Session Manager and standard parameters](https://aws.amazon.com/systems-manager/pricing/)
at standard throughput, IAM, basic metrics and this VPC routing add no
fixed charge. No scheduled snapshots. Keep independent database backups.

Use Terraform 1.17.3, a current AWS CLI v2 with [aws login](https://docs.aws.amazon.com/cli/latest/userguide/cli-configure-sign-in.html),
the Session Manager plugin, Git and OpenSSL. Run from the repo root in Bash.
Keep credentials, state, plans and dumps private. Before bootstrap, anyone
can check both configurations without AWS credentials or backend access.

```bash
terraform fmt -check -recursive infra
for root in infra/bootstrap infra; do
  terraform -chdir="$root" init -backend=false -lockfile=readonly &&
    terraform -chdir="$root" validate || break
done
```

## Bootstrap once (operator only)

The operator uses trading-lab-admin for bootstrap and applies. Use the
same IAM user for every bootstrap operation. The trust policy takes the
exact caller ARN and rejects root and role sessions. Check it before
applying, including on later runs when another user could change trust.

The Bash helper below lets the pinned Terraform backend and provider use
CLI login sessions even without native login support. It passes temporary
credentials only to the command subshell. Keep tracing off and never print
the export output. Define the helper in each shell that runs Terraform.

```bash
umask 077
set +x
export AWS_REGION=us-west-1 TF_VAR_region=us-west-1
terraform_session() (
  set +x
  unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN
  session=$(aws configure export-credentials --profile "${AWS_PROFILE:?}" --format env) || exit 1
  eval "$session"
  unset AWS_PROFILE
  terraform "$@"
)
```

```bash
export AWS_PROFILE=trading-lab-admin
aws login --profile trading-lab-admin
aws sts get-caller-identity
terraform_session -chdir=infra/bootstrap init
terraform_session -chdir=infra/bootstrap plan -out=bucket.tfplan
terraform_session -chdir=infra/bootstrap show bucket.tfplan
# Expect eight additions. Check user trust, bucket controls, lock path and secret deny.
# Only after review, the operator runs
terraform_session -chdir=infra/bootstrap apply bucket.tfplan
bucket=$(terraform_session -chdir=infra/bootstrap output -raw bucket)
role=$(terraform_session -chdir=infra/bootstrap output -raw planner_role_arn)
echo "$bucket"
aws configure set role_arn "$role" --profile trading-lab-readonly
aws configure set source_profile trading-lab-admin --profile trading-lab-readonly
aws configure set region "$AWS_REGION" --profile trading-lab-readonly
```

Keep infra/bootstrap/terraform.tfstate and its backup local. Back them up
securely outside Git after every change. On another machine, restore this
state before managing bootstrap again. Record the bucket name for planning.
Allow 15 minutes for first-time S3 versioning propagation.

Only infra/ uses S3. Its default workspace stores demo/terraform.tfstate.
TerraformReadOnly has AWS ReadOnlyAccess and can put and delete only
demo/terraform.tfstate.tflock in this bucket. Keep locking enabled.
The role cannot write state. Reserve admin operations for the operator.

TerraformReadOnly cannot read Trading Lab secrets under /trading-lab/ in
this account in any region. An explicit deny overrides ReadOnlyAccess for
single, batch, path and history reads. It also blocks path queries at /
and /trading-lab because [recursive parent queries](https://docs.aws.amazon.com/java/api/latest/software/amazon/awssdk/services/ssm/model/GetParametersByPathRequest.html)
can expose descendants. Terraform has no aws_ssm_parameter data source.
Only the instance fetches the password during boot. Planning needs no
additional KMS grant.

## Create the secret once (operator only)

Generate a URL-safe password without putting its value in command arguments,
Git, Terraform or user data. Disable shell tracing. Omit KeyId to use
alias/aws/ssm. Reuse the existing parameter on rebuild. Changing it alone
does not rotate an initialized PostgreSQL role.

```bash
set +x
export AWS_PROFILE=trading-lab-admin
set -o pipefail
openssl rand -hex 32 | tr -d '\n' | aws ssm put-parameter \
  --name /trading-lab/demo/POSTGRES_PASSWORD --type SecureString \
  --tier Standard --value file:///dev/stdin
```

## Verify the planning role

After the operator creates the parameter, confirm the caller ARN contains
assumed-role/TerraformReadOnly/ in the intended account. Then run the read
check. Standard output is discarded to keep the value hidden if it succeeds.

```bash
export AWS_PROFILE=trading-lab-readonly
aws sts get-caller-identity --profile trading-lab-readonly
aws ssm get-parameter --name /trading-lab/demo/POSTGRES_PASSWORD --with-decryption \
  --profile trading-lab-readonly > /dev/null
```

Require **AccessDenied** (or AccessDeniedException) for ssm:GetParameter
with an explicit deny. Stop on success, ParameterNotFound, a login failure
or any other result. A KMS error alone does not verify the SSM policy.

## Plan and launch

Use a reviewed commit already on public main. Record the SHA with the
bucket name and reuse it for subsequent plans. The revision selects first
boot code. Changing it requests replacement, blocked by prevent_destroy.
New AMIs are selected on creation only. Back up and plan a separate
migration before explicitly removing that guard for replacement.

After bootstrap, use only trading-lab-readonly for live plans of infra/.
Set bucket to the recorded name, define the helper above and verify the
caller is assumed-role/TerraformReadOnly before continuing. Stop if the
profile fails. The operator can renew the source login.

```bash
export AWS_PROFILE=trading-lab-readonly
aws sts get-caller-identity --profile trading-lab-readonly
git fetch origin main
export TF_VAR_revision=$(git rev-parse origin/main)
terraform fmt -check -recursive infra
terraform_session -chdir=infra init -backend-config="bucket=${bucket:?}" -backend-config="region=$AWS_REGION"
terraform -chdir=infra validate
terraform_session -chdir=infra plan -out=demo.tfplan
terraform -chdir=infra show demo.tfplan
# First launch only, expect 12 adds and no changes or destroys.
# Review account, AMI, alias/aws/ebs, ingress and role before applying.
```

The operator alone reviews the saved plan and applies it in the same
checkout with the admin profile. The backend and provider inherit session
credentials at runtime. Use this profile for the operator cutover below.

```bash
export AWS_PROFILE=trading-lab-admin
aws sts get-caller-identity
terraform_session -chdir=infra apply demo.tfplan
id=$(terraform_session -chdir=infra output -raw instance_id)
ip=$(terraform_session -chdir=infra output -raw public_ip)
aws ssm start-session --target "$id"
```

The EIP attaches after launch. Cloud-init waits for networking, installs
Docker from its Ubuntu repository, enables the SSM agent, creates 2 GiB
swap, checks out the revision and writes a root-only .env. Docker admins
can read container secrets. Avoid dumping Compose configuration or env.
In the new Session Manager shell run:

```bash
sudo -i
cloud-init status --wait --long
cd /opt/trading-lab
swapon --show
docker compose ps
curl -fsS http://127.0.0.1/healthz
```

Expect five healthy services. Inspect /var/log/cloud-init-output.log and
docker compose logs --tail=100 api locally if needed. If SSM never connects,
check the profile, route, EIP, agent and EC2 system log. The first DB start
loads backend/db/schema.sql. Market history needs a restore or ingestion.
Never run docker compose down -v. The pgdata volume lives on the root disk
and will be lost on termination.

## Cutover

1. Arrange a quiet window. Pause user activity and confirm no running paper
   sessions or queued research jobs. A dump is a point-in-time copy. Writes
   on the old public IP after it starts will not follow. If writes continue,
   defer cutover and repeat into another fresh database. Verify Postgres 16,
   matching TimescaleDB versions and default user/database on both hosts.
   Check free disk for the restore. Inventory any separate backend/data
   inputs and back them up independently. A database dump excludes files.
2. On the operator machine use the old host's existing SSH access and actual
   Compose directory. This reads the old database without changing its stack.
   Store the archive on encrypted storage. Use PostgreSQL 16 client tools.

```bash
umask 077
dump=$(mktemp "$HOME/trading-lab.XXXXXXXX")
ssh -T "ubuntu@${LEGACY_HOST:?Set LEGACY_HOST from verified private inventory}" 'cd ~/trading-lab && docker compose exec -T db pg_dump -U trading -d trading_lab -Fc' > "$dump" &&
  pg_restore --list "$dump" >/dev/null && shasum -a 256 "$dump"
```

3. Stop on any error. In the **new** root session in /opt/trading-lab,
   stop writers and create a separate empty target. Keep db running.

```bash
docker compose stop web api paper_runner research_worker
docker compose exec -T db createdb -U trading -T template0 restored_demo
docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$(docker compose ps -q db)"
```

4. In a second local terminal with the same region and new instance ID,
   substitute the printed container IP for DB_IP. Keep this session open.
   This tunnel requires operator permission for the forwarding document.

```bash
aws ssm start-session --target "$id" \
  --document-name AWS-StartPortForwardingSessionToRemoteHost \
  --parameters '{"host":["DB_IP"],"portNumber":["5432"],"localPortNumber":["15432"]}'
```

5. In the original local Bash shell, use the [Timescale logical restore procedure](https://docs.timescale.com/self-hosted/latest/backup-and-restore/logical-backup/).
   Use one job. If anything fails leave services stopped and investigate.
   Compare counts and latest bar time with the source before switching.

```bash
(
  set -e
  set +x
  export PGHOST=127.0.0.1 PGPORT=15432 PGUSER=trading PGDATABASE=restored_demo
  PGPASSWORD=$(aws ssm get-parameter --name /trading-lab/demo/POSTGRES_PASSWORD \
    --with-decryption --query Parameter.Value --output text)
  export PGPASSWORD
  psql -X -v ON_ERROR_STOP=1 -c 'CREATE EXTENSION IF NOT EXISTS timescaledb'
  psql -X -v ON_ERROR_STOP=1 -c 'SELECT timescaledb_pre_restore()'
  pg_restore --exit-on-error --no-owner --no-privileges -d restored_demo "$dump"
  psql -X -v ON_ERROR_STOP=1 -c 'SELECT timescaledb_post_restore()'
  psql -X -c 'SELECT count(*), max(ts) FROM ohlcv_1m' \
    -c 'SELECT count(*) FROM backtests' -c 'SELECT count(*) FROM replay_sessions'
)
```

6. Close the tunnel. On the new host only, switch Compose to the restored
   database. The initial trading_lab database remains available.

```bash
echo 'POSTGRES_DB=restored_demo' >> .env
docker compose up -d --wait
docker compose ps
```

7. Through the tunnel run `curl -fsS http://127.0.0.1:18080/healthz` and expect ok.
   This checks Nginx only. Browse symbols and historical charts, open a
   restored backtest, run and save a new backtest and reopen it after reload.
   Launch a standalone replay, advance bars, save, leave and resume at the
   saved position. Verify a migrated replay too.
8. Remove public demo links. Verify the workspace through the tunnel.
   If checks fail, retain both instances for investigation and keep public
   ingress closed. Preserve and reconcile new writes before switching.
   Save a fresh verified dump of restored_demo off-host.
9. **Operator only.** In EC2 us-east-1 confirm the old Name trading-lab,
   instance ID, zone and address against private inventory. Compare
   against Terraform outputs. Review attached disks and deletion settings,
   confirm backups, select only that old ID, choose Instance state → Terminate
   and confirm. Check for retained volumes or idle addresses and verify the
   tunnel again. Terraform never performs this retirement.

## Capacity and later work

Local ARM64 measurements for the five containers were 505 MiB idle and
531 MiB during a 50,000-bar backtest. About 1.48 GiB remains before OS,
Docker, cache and build overhead. Measure under load before adding one
AI trader worker using the existing x-backend Compose anchor. Swap is a
fallback. Keep one Uvicorn worker.

Later, scope Bedrock access through the instance role without API keys.
IMDSv2 currently limits responses to one hop. Design container isolation
before enabling worker access to role credentials. Keep any future public preview
isolated from operator data and actions. Caddy
with 443, GitHub OIDC deployments over SSM and monitoring are separate changes.
