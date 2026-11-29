#!/usr/bin/env bash
set -euo pipefail
source /etc/birdnet/birdnet.conf
script=$(readlink -f -- "${BASH_SOURCE[0]}")
root=$(cd -- "$(dirname -- "$script")/.." && pwd)
python3 "$root/scripts/migrate_global12k_config.py" "$root/birdnet.conf"
cd "$root/scripts"
exec "$root/birdnet/bin/python3" -c 'from utils.helpers import set_label_file; set_label_file()'
