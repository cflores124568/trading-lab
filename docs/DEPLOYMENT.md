# Rebuild the AWS demo

The [Terraform stack](../infra/) creates a separate IPv4 VPC, public subnet,
internet route, Elastic IP and Ubuntu 24.04 ARM64 instance. Only Nginx
accepts inbound traffic on TCP 80. It serves SolidJS and proxies /api to
FastAPI. TimescaleDB, the API and both workers stay on the Compose network.
HTTP is public and unauthenticated. Use demo data only.

The original trading-lab host at 18.208.247.42 stays outside both states.
Do not import it or reuse its security group. See [ADR 004](adr/004-rebuild-demo.md)
and [ADR 005](adr/005-session-manager.md).

## Budget and prerequisites

No known Free Plan exclusion for this configuration. Check credits, plan
expiry (2027-02-27), EC2 vCPU and public IPv4 quotas before running two
hosts. Check that the selected Canonical image is Free Tier eligible.
For 730 hours in us-east-1 before credits, excluding the old host and tax:

| Item | Calculation | USD/month |
| --- | --- | ---: |
| [Linux t4g.small](https://aws.amazon.com/ec2/instance-types/t4/) | 730 × $0.0168, Standard credits | 12.26 |
| [Encrypted gp3](https://aws.amazon.com/ebs/pricing/) | 30 GiB × $0.08, baseline throughput and IOPS | 2.40 |
| [One Elastic IP](https://aws.amazon.com/vpc/pricing/) | 730 × $0.005, including idle hours | 3.65 |
| [S3 Standard](https://aws.amazon.com/s3/pricing/) | $0.023/GB including versions, $0.005/1k PUT/LIST and $0.0004/1k GET | <0.01 at 100 MB, 500 writes/lists and 1k reads |
| [Internet egress](https://aws.amazon.com/ec2/pricing/on-demand/) | first 100 GB/month shared across services, then typically $0.09/GB | 0 within allowance |
| [KMS requests](https://aws.amazon.com/kms/pricing/) | AWS-managed keys, $0.03/10k eligible symmetric requests beyond free allowance | 0 at demo volume |

Allow about **$18.32/month** with light usage. Versioned state and lock
objects accumulate. [Session Manager and standard parameters](https://aws.amazon.com/systems-manager/pricing/)
at standard throughput, IAM, basic metrics and this VPC routing add no
fixed charge. No scheduled snapshots. Keep independent database backups.

Use Terraform 1.13.5, AWS CLI v2 with the Session Manager plugin, Git,
OpenSSL and an authorized operator profile. Run from the repo root in Bash.
Use the same region for both roots and the parameter. Keep state, plans,
credentials and dumps private. The commands below are for the operator.

## Bootstrap once

Skip creation when a state bucket already exists. Record its name outside
the repo. The first run needs local state until S3 exists.

```bash
umask 077
export AWS_REGION=us-east-1 TF_VAR_region=us-east-1
aws sts get-caller-identity
terraform -chdir=infra/bootstrap init
terraform -chdir=infra/bootstrap validate
terraform -chdir=infra/bootstrap plan -out=bucket.tfplan
# Review three additions, then approve by running this yourself
terraform -chdir=infra/bootstrap apply bucket.tfplan
bucket=$(terraform -chdir=infra/bootstrap output -raw bucket)
echo "$bucket"
```

Allow 15 minutes for first-time S3 versioning propagation. Migrate the
bootstrap state too. On a fresh checkout with an existing bucket, set
bucket to its recorded name and use init without -migrate-state below.
Check that state list returns the three bucket resources before proceeding.

```bash
cp infra/bootstrap/backend.tf.example infra/bootstrap/backend.tf
terraform -chdir=infra/bootstrap init -migrate-state \
  -backend-config="bucket=$bucket" -backend-config="region=$AWS_REGION"
terraform -chdir=infra/bootstrap state list
```

Both roots use separate encrypted keys and native S3 locking. Grant operators
ListBucket and GetObject/PutObject on the two state keys and their .tflock
objects, plus DeleteObject on locks. Restrict bucket administration to
bootstrap operators. Never disable locking to work around another writer.

## Create the secret once

Generate a URL-safe password without putting its value in command arguments,
Git, Terraform or user data. Disable shell tracing. Omit KeyId to use
alias/aws/ssm. Reuse the existing parameter on rebuild. Changing it alone
does not rotate an initialized PostgreSQL role.

```bash
set +x
set -o pipefail
openssl rand -hex 32 | tr -d '\n' | aws ssm put-parameter \
  --name /trading-lab/demo/POSTGRES_PASSWORD --type SecureString \
  --tier Standard --value file:///dev/stdin
```

## Plan and launch

Use a reviewed commit already on public main. Record the SHA with the
bucket name and reuse it for subsequent plans. The revision selects first
boot code. Changing it requests replacement, blocked by prevent_destroy.
New AMIs are selected on creation only. Back up and plan a separate
migration before explicitly removing that guard for replacement.

```bash
git fetch origin main
export TF_VAR_revision=$(git rev-parse origin/main)
terraform fmt -check -recursive infra
terraform -chdir=infra init -backend-config="bucket=$bucket" -backend-config="region=$AWS_REGION"
terraform -chdir=infra validate
terraform -chdir=infra plan -out=demo.tfplan
terraform -chdir=infra show demo.tfplan
# First launch only, expect 12 adds and no changes or destroys.
# Review account, AMI, alias/aws/ebs, ingress and role before applying.
terraform -chdir=infra apply demo.tfplan
id=$(terraform -chdir=infra output -raw instance_id)
ip=$(terraform -chdir=infra output -raw public_ip)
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
ssh -T ubuntu@18.208.247.42 'cd ~/trading-lab && docker compose exec -T db pg_dump -U trading -d trading_lab -Fc' > "$dump" &&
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

7. From outside AWS run `curl -fsS "http://$ip/healthz"` and expect ok.
   This checks Nginx only. Browse symbols and historical charts, open a
   restored backtest, run and save a new backtest and reopen it after reload.
   Launch a standalone replay, advance bars, save, leave and resume at the
   saved position. Verify a migrated replay too.
8. Update shared links to the Elastic IP only after checks pass. If they
   fail, keep or revert links to the old IP. Preserve new writes separately
   and reconcile them before another switch. Retain the old instance until
   satisfied. Save a fresh verified dump of restored_demo off-host.
9. **Operator only.** In EC2 us-east-1 confirm the old Name trading-lab,
   ID i-05c073069cd89efa8, zone us-east-1c and IP 18.208.247.42. Compare
   against Terraform outputs. Review attached disks and deletion settings,
   confirm backups, select only that old ID, choose Instance state → Terminate
   and confirm. Check for retained volumes or idle addresses and verify the
   new URL again. Terraform never performs this retirement.

## Capacity and later work

Local ARM64 measurements for the five containers were 505 MiB idle and
531 MiB during a 50,000-bar backtest. About 1.48 GiB remains before OS,
Docker, cache and build overhead. Measure under load before adding one
Phase 5B worker using the existing x-backend Compose anchor. Swap is a
fallback. Keep one Uvicorn worker.

Later, scope Bedrock access through the instance role without API keys.
IMDSv2 currently limits responses to one hop. Design container isolation
before enabling worker access to role credentials. Keep paid-model views
read-only on the public demo and restrict new runs to operators. Caddy
with 443, GitHub OIDC deployments over SSM and monitoring are separate changes.
