# 005. Administer the demo through Session Manager

**Accepted.** The host opens outbound HTTPS connections to Systems Manager.
IAM controls operator sessions, so we can revoke access centrally without
rotating a shared SSH key or changing a firewall rule when an operator moves.

This depends on the agent, instance profile and internet route working.
Check EC2 console output if first boot fails before registration. A session
with sudo can read the database password. Restrict session access accordingly.
The [instance policy](../../infra/iam.tf) grants the agent its channels and
a single parameter read. Future deployment automation will need its own
scoped operator permissions.
