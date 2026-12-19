#!/bin/sh
# Thread helper setup. Run it once, on the machine with Immich, in the
# folder with the helper's compose.yaml, before starting the helper:
#
#   sudo sh setup.sh
#
# It gives the helper its own read-only login to Immich's database: only
# the columns it reads, nothing it can change. It needs no password: it
# runs the SQL inside Immich's database container (docker exec), where
# Postgres trusts it. The login's password goes in this folder's .env.
#
# Safe to run again (it keeps the password and refreshes what the login
# may read): do so when the helper asks after an update.
#
#   sh setup.sh --print   shows the SQL instead of running it.
set -eu
cd "$(dirname "$0")"

say() { printf 'setup: %s\n' "$*"; }
fail() { printf 'setup: %s\n' "$*" >&2; exit 1; }
# A KEY=value from an env file (last one wins, quotes dropped), or empty.
get() { [ -r "$2" ] && sed -n "s/^[[:space:]]*$1[[:space:]]*=[[:space:]]*//p" "$2" | tail -n 1 | sed -e "s/^[\"']//" -e "s/[\"'][[:space:]]*$//" || true; }

[ -f compose.yaml ] || fail "run this in the folder with the helper's compose.yaml"
command -v docker >/dev/null || fail "docker isn't installed here"

if [ "${1:-}" = "--print" ]; then
  HELPER_DB_PASSWORD=choose-a-long-password docker compose run --rm --no-deps -T -e HELPER_DB_PASSWORD helper thread-helper-sql
  exit 0
fi

[ -f .env ] || { [ -f .env.example ] && cp .env.example .env || : > .env; }
[ -w .env ] || fail "can't write .env here: run it with sudo (sudo sh setup.sh)"

IMMICH_DIR=$(get IMMICH_DIR .env); IMMICH_DIR=${IMMICH_DIR:-/opt/stacks/immich}
CONTAINER=$(get DB_HOSTNAME .env); CONTAINER=${CONTAINER:-immich_postgres}
# Immich's database user and name (not its password: none is needed).
ADMIN=$(get DB_USERNAME "$IMMICH_DIR/.env"); ADMIN=${ADMIN:-postgres}
DATABASE=$(get DB_DATABASE_NAME "$IMMICH_DIR/.env"); DATABASE=${DATABASE:-immich}

docker inspect "$CONTAINER" >/dev/null 2>&1 \
  || fail "no container called $CONTAINER: is Immich running? If its database container has another name, set DB_HOSTNAME in .env"

PASSWORD=$(get HELPER_DB_PASSWORD .env)
if [ -z "$PASSWORD" ]; then
  PASSWORD=$(head -c 48 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | cut -c 1-40)
  [ ${#PASSWORD} -ge 32 ] || fail "couldn't make a password"
  if grep -q '^[[:space:]]*HELPER_DB_PASSWORD[[:space:]]*=' .env; then
    sed -i "s/^[[:space:]]*HELPER_DB_PASSWORD[[:space:]]*=.*/HELPER_DB_PASSWORD=$PASSWORD/" .env
  else
    printf '\n# Made by setup.sh: the helper'"'"'s read-only database login.\nHELPER_DB_PASSWORD=%s\n' "$PASSWORD" >> .env
  fi
  say "made a password for the helper's login (in .env)"
fi
# A database not called immich: the helper needs to know too.
if [ "$DATABASE" != immich ] && [ -z "$(get DB_DATABASE_NAME .env)" ]; then
  printf 'DB_DATABASE_NAME=%s\n' "$DATABASE" >> .env
fi
# Only its owner can read .env now: it holds that password.
chmod 600 .env

export HELPER_DB_PASSWORD="$PASSWORD" DB_DATABASE_NAME="$DATABASE"
SQL=$(docker compose run --rm --no-deps -T -e HELPER_DB_PASSWORD -e DB_DATABASE_NAME helper thread-helper-sql) \
  || fail "couldn't get the helper's image (is the network up?)"
printf '%s\n' "$SQL" | docker exec -i "$CONTAINER" psql -v ON_ERROR_STOP=1 -q -U "$ADMIN" -d "$DATABASE" >/dev/null \
  || fail "Immich's database refused the setup (see above)"

say "done: the helper can read Immich's database, read-only."
say "start it (docker compose up -d, or start in Dockge), or restart it if it was running."
