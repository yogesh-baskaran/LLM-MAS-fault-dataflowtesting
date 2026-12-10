#!/encs/bin/bash
set -euo pipefail
# Existing allocation; independent paired agent tests, not Phase 2.
DF_SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec bash "$DF_SCRIPT_DIR/job.sh" recommendation-metamorphic
