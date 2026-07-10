#!/bin/sh
set -e

DATA_DIR=/app/data
SEED_DIR=/app/data_seed

mkdir -p "${DATA_DIR}/chat_sessions"

if [ -d "${SEED_DIR}" ]; then
  for seed_file in "${SEED_DIR}"/*; do
    [ -e "${seed_file}" ] || continue
    name=$(basename "${seed_file}")
    target="${DATA_DIR}/${name}"
    if [ ! -e "${target}" ]; then
      echo "Seeding ${target} from image defaults"
      cp "${seed_file}" "${target}"
    fi
  done
fi

exec "$@"
