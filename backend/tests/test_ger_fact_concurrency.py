"""Exercise overlapping authenticated requests on separate SQLite connections."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.orm import Session

from app.contracts.errors import ConflictError
from app.core.auth import hash_password
from app.core.config import Settings
from app.db.session import make_engine
from app.main import create_app
from app.models import Experiment, User
from app.services import experiment_lifecycle as lifecycle
from test_germination_execution import batch, configured, start


DAY = "2026-09-02"
BUSY = "其他操作正在保存实验数据"


@pytest.fixture
def authenticated_database(tmp_path):
    url = f"sqlite:///{(tmp_path / 'concurrent.db').as_posix()}"
    backend = Path(__file__).resolve().parents[1]
    config = Config(str(backend / "alembic.ini"))
    config.set_main_option("script_location", str(backend / "alembic"))
    config.attributes["database_url"] = url
    command.upgrade(config, "head")
    engine = make_engine(url)
    try:
        with Session(engine) as db:
            db.add(User(username="researcher", display_name="实验人员",
                        password_hash=hash_password("synthetic-password"), is_admin=True))
            db.commit()
    finally:
        engine.dispose()
    app = create_app(Settings(_env_file=None, seedlab_database_url=url,
                             seedlab_bootstrap_token_path=str(tmp_path / "bootstrap.token")))
    with TestClient(app) as client:
        response = client.post("/api/auth/login", json={
            "username": "researcher", "password": "synthetic-password",
        })
        assert response.status_code == 200
        engine = app.state.session_factory.kw["bind"]
        with engine.connect() as connection:
            assert connection.exec_driver_sql("PRAGMA journal_mode").scalar() == "wal"
        yield client, {"X-CSRF-Token": response.json()["csrf_token"]}, engine


def overlap(engine, first, second):
    """Pause the first writer at its first DML until the second tries to write."""
    first_write, release_first, second_write = Event(), Event(), Event()
    connections = {}

    def probe(connection, cursor, statement, parameters, context, executemany):
        sql = statement.lstrip().upper()
        if not sql.startswith(("INSERT ", "UPDATE ", "DELETE ")):
            if first_write.is_set() and sql == "BEGIN IMMEDIATE" and connection is not connections["first"][0]:
                connections["second"] = connection, connection.connection.driver_connection
                second_write.set()
            return
        if not first_write.is_set():
            connections["first"] = connection, connection.connection.driver_connection
            first_write.set()
            assert release_first.wait(10), "first request was never released"
        elif connection is not connections["first"][0]:
            # The unfixed path reaches DML after reading the old state.
            connections["second"] = connection, connection.connection.driver_connection
            second_write.set()

    event.listen(engine, "before_cursor_execute", probe)
    try:
        with ThreadPoolExecutor(max_workers=2) as workers:
            first_result = workers.submit(first)
            try:
                assert first_write.wait(10), "first request did not reach a write"
                second_result = workers.submit(second)
                assert second_write.wait(10), "second request did not reach the write boundary"
                assert connections["first"][1] is not connections["second"][1]
            finally:
                release_first.set()
            return first_result.result(timeout=15), second_result.result(timeout=15)
    finally:
        event.remove(engine, "before_cursor_execute", probe)


def sow_plan(client, headers, *, seeds=6, target=1, scope="per_dish", replicates=1):
    base, _, config = configured(client, headers, seeds=seeds, target=target,
                                 scope=scope, replicates=replicates)
    started = start(client, headers, base)
    assert started.status_code == 200
    return base, [dish["id"] for dish in started.json()["dishes"]], config


def observe(client, headers, base, dish, count, hour):
    return batch(client, headers, base, f"{DAY}T{hour:02d}:00:00+08:00",
                 [{"dish_id": dish, "new_germinated_count": count}])


def samples(client, base):
    response = client.get(f"{base}/samples")
    assert response.status_code == 200
    return response.json()


def audit_count(client, entity):
    response = client.get("/api/audit-logs", params={"entity_type": entity, "page_size": 100})
    assert response.status_code == 200
    return response.json()["total"]


def outcome(responses, statuses):
    assert [response.status_code for response in responses] == statuses, [response.text for response in responses]


@pytest.mark.parametrize("second_count,second_hour,expected_status", [
    (3, 10, 422), (1, 10, 200), (1, 9, 409),
])
def test_parallel_new_inspections_after_sampling_is_full(authenticated_database, second_count, second_hour,
                                                         expected_status):
    client, headers, engine = authenticated_database
    base, (dish,), _ = sow_plan(client, headers)
    assert observe(client, headers, base, dish, 2, 8).status_code == 200
    original_samples = samples(client, base)
    before = audit_count(client, "GerminationObservation")
    responses = overlap(engine, lambda: observe(client, headers, base, dish, 3, 9),
                        lambda: observe(client, headers, base, dish, second_count, second_hour))
    outcome(responses, [200, expected_status])
    if expected_status == 422:
        assert "最多还能记录 1 粒" in responses[1].json()["detail"]
    if expected_status == 409:
        assert "已有巡检记录" in responses[1].json()["detail"]
    assert samples(client, base) == original_samples
    assert audit_count(client, "GerminationObservation") == before + 1 + (expected_status == 200)
    assert client.get(f"{base}/execution").json()["cumulative_germinated"] == (6 if expected_status == 200 else 5)


@pytest.mark.parametrize("second_kind", ["create", "correct", "create_after_delete", "correct_after_delete"])
def test_parallel_correction_or_deletion_uses_latest_cumulative(authenticated_database, second_kind):
    client, headers, engine = authenticated_database
    base, (dish,), _ = sow_plan(client, headers)
    assert observe(client, headers, base, dish, 1, 8).status_code == 200
    original_samples = samples(client, base)
    first_observation = observe(client, headers, base, dish, 1, 9).json()["created"][0]["id"]
    second_observation = observe(client, headers, base, dish, 1, 10).json()["created"][0]["id"]
    before = audit_count(client, "GerminationObservation")

    def correct(observation, count):
        return client.patch(f"{base}/observations/{observation}",
                            json={"new_germinated_count": count}, headers=headers)

    def create():
        return observe(client, headers, base, dish, 4, 11)

    if second_kind.endswith("after_delete"):
        second = create if second_kind == "create_after_delete" else lambda: correct(first_observation, 4)
        responses = overlap(engine,
                            lambda: client.delete(f"{base}/observations/{first_observation}", headers=headers), second)
        outcome(responses, [204, 200 if second_kind == "create_after_delete" else 404])
    else:
        second = create if second_kind == "create" else lambda: correct(second_observation, 4)
        responses = overlap(engine, lambda: correct(first_observation, 4), second)
        outcome(responses, [200, 422])
        assert "最多还能" in responses[1].json()["detail"]
    assert samples(client, base) == original_samples
    assert audit_count(client, "GerminationObservation") == before + 1 + (second_kind == "create_after_delete")
    assert client.get(f"{base}/execution").json()["cumulative_germinated"] == (2 if second_kind == "correct_after_delete" else 6)


@pytest.mark.parametrize("scope,second_samples", [("per_material", 1), ("per_dish", 2)])
def test_parallel_replicates_preserve_sample_source_and_sequence(authenticated_database, scope, second_samples):
    client, headers, engine = authenticated_database
    base, (one, two), _ = sow_plan(client, headers, scope=scope, target=3, replicates=2)
    assert observe(client, headers, base, one, 1, 8).status_code == 200
    original, = samples(client, base)
    responses = overlap(engine, lambda: observe(client, headers, base, one, 1, 9),
                        lambda: observe(client, headers, base, two, 2, 9))
    outcome(responses, [200, 200])
    first_group = [row for row in samples(client, base) if row["dish_id"] == one]
    second_group = [row for row in samples(client, base) if row["dish_id"] == two]
    assert first_group[0] == original
    assert first_group[1]["sample_number"] == 2
    assert first_group[1]["source_observation_id"] == responses[0].json()["created"][0]["id"]
    assert [row["sample_number"] for row in second_group] == list(range(1, second_samples + 1))
    assert {row["source_observation_id"] for row in second_group} == {responses[1].json()["created"][0]["id"]}


@pytest.mark.parametrize("ending,observation_first,statuses,final_status", [
    ("complete", True, [200, 409], "active"),
    ("complete", False, [200, 409], "completed"),
    ("patch", True, [200, 409], "active"),
    ("patch", False, [200, 409], "completed"),
    ("terminate", True, [200, 200], "cancelled"),
    ("terminate", False, [200, 409], "cancelled"),
])
def test_parallel_ending_and_observation_follow_a_serial_order(authenticated_database, ending, observation_first,
                                                               statuses, final_status):
    client, headers, engine = authenticated_database
    base, (dish,), _ = sow_plan(client, headers)
    before = audit_count(client, "GerminationObservation")

    def finish():
        if ending == "patch":
            return client.patch(base, json={"status": "completed"}, headers=headers)
        return client.post(f"{base}/{ending}", headers=headers,
                           json={"reason": "隔离验证"} if ending == "terminate" else None)

    def record():
        return observe(client, headers, base, dish, 1, 8)

    first, second = (record, finish) if observation_first else (finish, record)
    responses = overlap(engine, first, second)
    outcome(responses, statuses)
    assert all(BUSY not in response.text for response in responses)
    assert client.get(base).json()["status"] == final_status
    assert len(samples(client, base)) == observation_first
    assert audit_count(client, "GerminationObservation") == before + observation_first


@pytest.mark.parametrize("observation_first", [True, False])
def test_sowing_correction_and_inspection_preserve_time_order(authenticated_database, observation_first):
    client, headers, engine = authenticated_database
    base, (dish,), _ = sow_plan(client, headers)

    def correct():
        return client.patch(f"{base}/sowing/{dish}", json={"sown_at": f"{DAY}T09:00:00+08:00"}, headers=headers)

    def record():
        return observe(client, headers, base, dish, 1, 8)

    first, second = (record, correct) if observation_first else (correct, record)
    responses = overlap(engine, first, second)
    outcome(responses, [200, 422])
    assert "置床时间" in responses[1].json()["detail"]
    assert len(samples(client, base)) == observation_first


def test_sowing_cannot_record_a_dish_while_cancellation_is_saved(authenticated_database):
    client, headers, engine = authenticated_database
    base, _, _ = configured(client, headers, replicates=1)
    planned = client.post(f"{base}/confirm-numbers", headers=headers)
    dish = planned.json()["dishes"][0]["id"]
    responses = overlap(engine,
                        lambda: client.post(f"{base}/sowing/{dish}/cancel",
                                            json={"reason": "隔离验证"}, headers=headers),
                        lambda: client.post(f"{base}/sowing/batch",
                                            json={"sown_at": f"{DAY}T08:00:00+08:00", "dish_ids": [dish]},
                                            headers=headers))
    outcome(responses, [200, 409])
    assert "已取消的培养皿" in responses[1].json()["detail"]
    result = client.get(f"{base}/execution").json()["dishes"][0]
    assert result["sown_at"] is None and result["cancelled_at"]


@pytest.mark.parametrize("edit", ["protocol", "dag"])
def test_numbering_confirmation_freezes_sampling_and_measurement_design(authenticated_database, edit):
    client, headers, engine = authenticated_database
    base, _, _ = configured(client, headers)
    original = client.get(f"{base}/configuration").json()
    protocol = {**original["protocol"], "sample_count": 2}
    before = audit_count(client, "ExperimentProtocol" if edit == "protocol" else "MeasurementTimepoint")

    def change_design():
        if edit == "protocol":
            return client.put(f"{base}/protocol", json=protocol, headers=headers)
        return client.post(f"{base}/dag", params={"day_after_germination": 14}, headers=headers)

    responses = overlap(engine, lambda: client.post(f"{base}/confirm-numbers", headers=headers), change_design)
    outcome(responses, [200, 409])
    assert "置床编号已确认" in responses[1].json()["detail"]
    current = client.get(f"{base}/configuration").json()
    assert current["protocol"] == original["protocol"] and current["dag_days"] == original["dag_days"]
    assert audit_count(client, "ExperimentProtocol" if edit == "protocol" else "MeasurementTimepoint") == before


def test_parallel_dag_additions_keep_both_valid_timepoints(authenticated_database):
    client, headers, engine = authenticated_database
    base, _, _ = configured(client, headers)

    def add_day(day):
        return client.post(f"{base}/dag", params={"day_after_germination": day}, headers=headers)

    outcome(overlap(engine, lambda: add_day(10), lambda: add_day(14)), [201, 201])
    assert client.get(f"{base}/configuration").json()["dag_days"] == [0, 3, 7, 10, 14]


@pytest.mark.parametrize("scenario", ["last_measurement", "cleared_measurement", "completed_correction"])
def test_completion_reads_latest_facts_and_preserves_correction_policy(authenticated_database, scenario):
    client, headers, engine = authenticated_database
    base, (dish,), _ = sow_plan(client, headers)
    recorded = observe(client, headers, base, dish, 1, 8).json()["created"][0]["id"]
    sample, = samples(client, base)
    tasks = client.get(f"{base}/measurement-tasks").json()["tasks"]
    assert len(tasks) == 3

    def measure(task):
        payload = {"sample_id": sample["id"], "timepoint_id": task["timepoint_id"],
                   "measured_at": "2026-09-20T08:00:00+08:00", "root_length_mm": 0,
                   "shoot_unavailable": True}
        return client.post(f"{base}/measurements", json=payload, headers=headers)

    for task in tasks[:-1]:
        assert measure(task).status_code == 201

    def finish():
        return client.post(f"{base}/complete", headers=headers)

    def correct():
        return client.patch(f"{base}/observations/{recorded}", json={"notes": "核对记录"}, headers=headers)

    if scenario == "cleared_measurement":
        measurement = measure(tasks[-1]).json()["id"]
        first, second = lambda: client.delete(f"{base}/measurements/{measurement}", headers=headers), finish
        expected = [204, 409]
    elif scenario == "completed_correction":
        assert measure(tasks[-1]).status_code == 201
        first, second = finish, correct
        expected = [200, 200]
    else:
        first, second = lambda: measure(tasks[-1]), finish
        expected = [201, 200]
    responses = overlap(engine, first, second)
    outcome(responses, expected)
    assert all(BUSY not in response.text for response in responses)
    assert client.get(base).json()["status"] == ("active" if scenario == "cleared_measurement" else "completed")
    assert samples(client, base) == [sample]


def test_busy_writer_and_batch_conflict_leave_no_partial_facts_or_audits(authenticated_database):
    client, headers, engine = authenticated_database
    base, (one, two), _ = sow_plan(client, headers, replicates=2)
    assert observe(client, headers, base, two, 6, 8).status_code == 200
    previous = samples(client, base)
    counts = (audit_count(client, "GerminationObservation"), audit_count(client, "SeedlingSample"))

    def short_timeout(connection, cursor, statement, parameters, context, executemany):
        if statement == "BEGIN IMMEDIATE":
            cursor.execute("PRAGMA busy_timeout=1")

    with engine.connect() as holder:
        holder.exec_driver_sql("BEGIN IMMEDIATE")
        event.listen(engine, "before_cursor_execute", short_timeout)
        try:
            # Ordinary authenticated reads can proceed while another connection owns the writer lock.
            assert client.get(f"{base}/execution").status_code == 200
            blocked = observe(client, headers, base, one, 1, 9)
        finally:
            event.remove(engine, "before_cursor_execute", short_timeout)
            holder.rollback()
    assert blocked.status_code == 409 and BUSY in blocked.json()["detail"]
    rejected = batch(client, headers, base, f"{DAY}T09:00:00+08:00",
                     [{"dish_id": dish, "new_germinated_count": 1} for dish in (one, two)])
    assert rejected.status_code == 422
    assert samples(client, base) == previous
    assert (audit_count(client, "GerminationObservation"), audit_count(client, "SeedlingSample")) == counts
    assert observe(client, headers, base, one, 0, 9).status_code == 200
    assert samples(client, base) == previous
    assert audit_count(client, "GerminationObservation") == counts[0] + 1


def test_service_refreshes_cached_facts_and_preserves_a_callers_pending_changes(authenticated_database):
    client, headers, engine = authenticated_database
    base, _, _ = sow_plan(client, headers)
    experiment_id = base.rsplit("/", 1)[-1]
    user_id = client.get("/api/auth/me").json()["user"]["id"]
    with Session(engine) as db:
        cached = db.get(Experiment, experiment_id)
        cached.name = "尚未保存"
        with pytest.raises(ConflictError, match="尚未保存"):
            lifecycle.terminate(db, experiment_id, "隔离验证", user_id)
        assert cached in db.dirty and cached.name == "尚未保存"
        db.rollback()

        connection = db.connection()
        connection.exec_driver_sql("BEGIN")
        assert cached.status == "active"
        with pytest.raises(ConflictError, match="当前操作尚未结束"):
            lifecycle.terminate(db, experiment_id, "隔离验证", user_id)
        assert connection.connection.driver_connection.in_transaction
        db.rollback()

        assert cached.status == "active"
        assert client.post(f"{base}/terminate", json={"reason": "另一会话"}, headers=headers).status_code == 200
        assert cached.status == "active"
        with pytest.raises(ConflictError, match="只有进行中的实验"):
            lifecycle.terminate(db, experiment_id, "隔离验证", user_id)
        assert db.get(Experiment, experiment_id).termination_reason == "另一会话"
