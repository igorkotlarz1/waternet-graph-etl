#!/bin/bash
# Runs only on the first start with an empty pg_data volume.
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<SQL
CREATE EXTENSION IF NOT EXISTS postgis;
-- Warehouse layers: raw (as received) -> staging (dbt) -> validation (rule results) -> marts (ready for Neo4j)
CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS staging;
CREATE SCHEMA IF NOT EXISTS validation;
CREATE SCHEMA IF NOT EXISTS marts;
SQL
