#!/usr/bin/env bash
set -euo pipefail

check_ports() {
  POSTGRES_PASSWORD=ci_only docker compose --env-file /dev/null -f "$1" "${@:3}" config --format json |
    jq -e --argjson expected "$2" '
      .services as $services |
      all($services[]; .network_mode != "host") and
      ([$services | to_entries[] | .key as $name | .value.ports[]? |
        [$name, .host_ip, .published, .target, .protocol]] | sort) == $expected
    '
}

check_ports compose.yaml '[["web","127.0.0.1","80",80,"tcp"]]'
check_ports compose.yaml '[
  ["prometheus","127.0.0.1","9090",9090,"tcp"],
  ["web","127.0.0.1","80",80,"tcp"]
]' -f compose.monitoring.yaml
check_ports backend/docker-compose.yml '[
  ["api","127.0.0.1","8000",8000,"tcp"],
  ["db","127.0.0.1","5432",5432,"tcp"]
]'

# Static guard for this root module. Review the actual plan before rollout.
grep -Eq '^[[:space:]]*ingress = \[\]$' infra/network.tf
if grep -En '^[[:space:]]*(ingress([[:space:]{=]|$)|dynamic "ingress"|resource "(aws_security_group_rule|aws_vpc_security_group_ingress_rule)")' infra/*.tf |
    grep -Ev ':[[:space:]]*ingress = \[\]$'; then
  echo "Review demo ingress before changing the private deployment policy." >&2
  exit 1
fi
