---
name: new-rule
description: Adds a validation rule Vxx to the HDiSED project following one shared pattern (dbt test, rule catalog entry, documentation, test on data with injected errors). Use when implementing rules V01–V16 in sessions 7–9 or adding a new rule.
argument-hint: "<rule ID, e.g. V07>"
---

# New validation rule $ARGUMENTS

All rules share the same shape so that the report, the quality gate and the evaluation work without changes.

## 1. Specification
- Read the row for rule `$ARGUMENTS` in `docs/context.md` §5 (name, implementation, severity) and the matching error in §6.
- If the rule is not in the catalog, ask the user for its name, group, severity and detection method, then add it to §5.

## 2. Rule catalog
Add a row to `dbt/seeds/validation_rules.csv`:
`rule_id,name,rule_group,severity,object_type,description`
Groups: `attributes`, `geometry`, `topology`, `domain`. `object_type`: `node` or `edge`.

## 3. dbt test
- Rules based on built-in dbt tests (`unique`, `not_null`, `accepted_values`, `relationships`) and the `in_range` macro: add the test in the staging model's `schema.yml` with `name: <rule_id>_<description>`.
- Everything else: a file `dbt/tests/<rule_id_lowercase>_<description>.sql`, e.g. `v07_endpoint_mismatch.sql`.
- Every test returns the columns `object_id`, `details` (jsonb with the measured values) and `geom` where applicable.
- Configuration at the top of the file:
  ```sql
  {{ config(severity='warn', store_failures=true, tags=['validation', 'geometry'], meta={'rule_id': 'V07'}) }}
  ```
  Use `severity='error'` for ERROR rules. Tolerances only via `var()` with a default, never hard-coded.
- Use PostGIS functions that can use a GiST index (`ST_DWithin` instead of `ST_Distance < x` in joins).

## 4. Include in validation.issues
Make sure the `validation.issues` model picks up the new results table (usually through a macro iterating over the rules in the seed). After `dbt build`, check that the rule's rows appear in `issues` with the correct `rule_id` and `severity`.

## 5. Verify on data
- Clean network: the rule returns 0 rows.
- Data with injected errors: the rule detects the objects in `ground_truth.csv` with `expected_rule = $ARGUMENTS`.
- Add a pytest test in `tests/validation/test_rules.py`, parametrised by `rule_id`, that loads a small test dataset and checks both cases.

## 6. Documentation
Describe the rule in `schema.yml` (`description` field): what it checks, why it is an error in a water network, the tolerance and the severity. `dbt docs` builds the required "description of validation rules" from this. Write it in English.
