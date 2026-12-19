# 004. Rebuild the demo alongside the original instance

**Accepted.** Terraform owns a separate network, host and Elastic IP.
Importing the hand-built server would put the only working demo and its
database at risk during the first reconciliation. It would also leave the
manual installation steps untested.

Pay for both hosts briefly. Restore a logical backup, compare the data and
test the new address before changing links. The original IP stays available
for rollback until the operator retires it manually. Neither Terraform state
includes the original host. See the [cutover procedure](../DEPLOYMENT.md#cutover).
