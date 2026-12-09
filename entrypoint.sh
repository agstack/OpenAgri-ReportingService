#!/bin/bash

# Exit script on error
set -e


# Check whether these values have been passed
if [ -z "${REPORTING_POSTGRES_USER}" ]; then
  echo "Postgres username is not set in env"
  exit
fi

if [ -z "${REPORTING_POSTGRES_PASSWORD}" ]; then
  echo "Postgres password is not set in env"
  exit
fi





# Before the migrations can take place, we need to build the connection string in the alembic.ini file
# Defaults as in the service's own settings (app/core/config.py); only user and password must be given.
: "${REPORTING_POSTGRES_HOST:=reportingdb}"
: "${REPORTING_POSTGRES_PORT:=5432}"
: "${REPORTING_POSTGRES_DB:=reporting}"

sed -i -e "s/PGU/${REPORTING_POSTGRES_USER}/g" -e "s/PGP/${REPORTING_POSTGRES_PASSWORD}/g" -e "s/PGH/${REPORTING_POSTGRES_HOST}/g" -e "s/PGO/${REPORTING_POSTGRES_PORT}/g" -e "s/PGD/${REPORTING_POSTGRES_DB}/g" ./alembic.ini


# Migrate sqlalchemy models to postgres via alembic
echo "Starting db migrations"

alembic upgrade head

echo "Finished db migrations"


# Start the FastAPI app with uvicorn
echo "Starting Uvicorn server"

exec uvicorn --host 0.0.0.0 --port "$1" --app-dir=app 'main:app'

echo "Started Uvicorn server"