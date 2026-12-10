#!/encs/bin/bash
set -euo pipefail
# Reuse an existing SPEED allocation and the prepared payment environment.
DF_SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec bash "$DF_SCRIPT_DIR/job.sh" payment-metamorphic
