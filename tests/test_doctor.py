from etl.doctor import CheckResult, check_neo4j, check_postgis, run_checks


def test_run_checks_collects_results_and_survives_crashes(settings):
    def ok(_s):
        return [CheckResult("a", True, "fine")]

    def boom(_s):
        raise RuntimeError("unexpected\nsecond line")

    results = run_checks(settings, (ok, boom))
    assert results[0] == CheckResult("a", True, "fine")
    assert results[1] == CheckResult("boom", False, "unexpected")


def test_unreachable_postgis_is_reported(settings):
    s = settings.model_copy(update={"pg_host": "127.0.0.1", "pg_port": 1})
    results = check_postgis(s)
    assert len(results) == 1
    assert results[0].name == "PostgreSQL"
    assert not results[0].ok


def test_unreachable_neo4j_is_reported(settings):
    s = settings.model_copy(update={"neo4j_uri": "bolt://127.0.0.1:1"})
    results = check_neo4j(s)
    assert len(results) == 1
    assert results[0].name == "Neo4j"
    assert not results[0].ok
