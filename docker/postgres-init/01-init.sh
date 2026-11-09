#!/bin/bash
# Uruchamiane tylko przy pierwszym starcie pustego wolumenu pg_data.
set -euo pipefail

psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<SQL
CREATE EXTENSION IF NOT EXISTS postgis;
-- Warstwy hurtowni: raw (surowy import) -> staging (dbt) -> validation (wyniki reguł) -> marts (gotowe do Neo4j)
CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS staging;
CREATE SCHEMA IF NOT EXISTS validation;
CREATE SCHEMA IF NOT EXISTS marts;
SQL
