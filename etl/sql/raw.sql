-- Raw layer (docs/context.md section 4): CSV rows exactly as received, one load per run_id.
-- Every column is text: casting, geometry and validation happen in dbt (staging), and the
-- raw layer must accept invalid rows (duplicate IDs, unknown types) so the rules can find them.
CREATE SCHEMA IF NOT EXISTS raw;

CREATE TABLE IF NOT EXISTS raw.runs (
    run_id       bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    loaded_at    timestamptz NOT NULL DEFAULT now(),
    network      text NOT NULL,
    seed         integer,
    source_dir   text NOT NULL,
    nodes_rows   integer NOT NULL,
    edges_rows   integer NOT NULL,
    nodes_sha256 text NOT NULL,
    edges_sha256 text NOT NULL,
    params       jsonb
);

CREATE TABLE IF NOT EXISTS raw.nodes (
    run_id          bigint NOT NULL REFERENCES raw.runs (run_id) ON DELETE CASCADE,
    line_no         integer NOT NULL,  -- data row number in the source CSV, from 1
    node_id         text,
    node_type       text,
    elevation_m     text,
    base_demand_lps text,
    geom_wkt        text
);

CREATE TABLE IF NOT EXISTS raw.edges (
    run_id          bigint NOT NULL REFERENCES raw.runs (run_id) ON DELETE CASCADE,
    line_no         integer NOT NULL,  -- data row number in the source CSV, from 1
    edge_id         text,
    edge_type       text,
    from_node       text,
    to_node         text,
    length_m        text,
    length_m_epanet text,
    diameter_mm     text,
    roughness       text,
    status          text,
    valve_type      text,
    geom_wkt        text
);

CREATE INDEX IF NOT EXISTS nodes_run_id_idx ON raw.nodes (run_id, line_no);
CREATE INDEX IF NOT EXISTS edges_run_id_idx ON raw.edges (run_id, line_no);
