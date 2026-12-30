import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from mcp.server.mcpserver.exceptions import ToolError

import mcp_server
from db import get_db
from duplicates import looks_same
from extract import extract_with_rules
from main import app

PASSWORD = "test-password"


@pytest.fixture
def supervisor(tmp_path, monkeypatch):
    # Each test gets an empty database, and never calls the real AI
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    with TestClient(app) as client:
        client.post("/setup", json={"username": "boss", "password": PASSWORD})
        yield client


def log_in_as(supervisor, role):
    supervisor.post("/users", json={"username": role, "password": PASSWORD, "role": role})
    client = TestClient(app)
    assert client.post("/login", json={"username": role, "password": PASSWORD}).status_code == 200
    return client


def add_fault(client, **changes):
    fault = {"machine": "Lathe 2", "description": "Oil leak", "injuries": False, "damage": False}
    return client.post("/faults", json={**fault, **changes})


def change(client, fault_id, status):
    return client.patch(f"/faults/{fault_id}", json={"status": status})


# --- Faults ---

def test_new_fault_is_listed_with_reporter(supervisor):
    assert add_fault(supervisor).json()["status"] == "new"
    faults = supervisor.get("/faults").json()
    assert len(faults) == 1
    assert faults[0]["reported_by"] == "boss"


def test_injury_question_must_be_answered(supervisor):
    response = supervisor.post("/faults", json={"machine": "Lathe 2", "description": "Leak", "damage": False})
    assert response.status_code == 422


def test_full_lifecycle(supervisor):
    add_fault(supervisor)
    assert change(supervisor, 1, "in_progress").status_code == 200
    assert change(supervisor, 1, "done").json()["status"] == "done"


def test_cannot_skip_to_done(supervisor):
    add_fault(supervisor)
    assert change(supervisor, 1, "done").status_code == 400


def test_unknown_fault_returns_404(supervisor):
    assert change(supervisor, 99, "in_progress").status_code == 404


def test_urgent_faults_come_first(supervisor):
    for priority in ["low", "urgent", "medium"]:
        add_fault(supervisor, priority=priority, machine="Machine " + priority)
    assert [f["priority"] for f in supervisor.get("/faults").json()] == ["urgent", "medium", "low"]


def test_injury_is_always_urgent(supervisor):
    assert add_fault(supervisor, injuries=True, priority="low").json()["priority"] == "urgent"
    assert supervisor.patch("/faults/1/priority", json={"priority": "low"}).status_code == 400


# --- The same fault reported twice ---

def test_second_report_asks_before_saving(supervisor):
    add_fault(supervisor)
    response = add_fault(supervisor, machine="lathe number 2", description="Oil on the floor")
    assert response.status_code == 409
    assert response.json()["detail"]["similar"][0]["id"] == 1
    assert len(supervisor.get("/faults").json()) == 1


def test_person_can_say_it_is_a_different_fault(supervisor):
    add_fault(supervisor)
    fault = {"machine": "Lathe 2", "description": "Broken light", "injuries": False, "damage": False}
    assert supervisor.post("/faults?is_new=true", json=fault).json()["id"] == 2


def test_joining_keeps_a_new_injury(supervisor):
    technician = log_in_as(supervisor, "technician")
    add_fault(supervisor, priority="low")
    report = {"machine": "Lathe 2", "description": "Oil leak", "damage": False,
              "injuries": True, "injury_details": "Sami slipped"}
    fault = technician.post("/faults/1/confirm", json=report).json()
    assert (fault["priority"], fault["injuries"], fault["injury_details"]) == ("urgent", 1, "Sami slipped")
    assert fault["also_reported_by"] == "technician"


def test_details_show_what_each_person_wrote(supervisor):
    technician = log_in_as(supervisor, "technician")
    add_fault(supervisor)
    report = {"machine": "Lathe 2", "description": "The floor is wet", "injuries": False, "damage": False}
    technician.post("/faults/1/confirm", json=report)
    fault = supervisor.get("/faults/1").json()
    assert (fault["description"], fault["location"]) == ("Oil leak", "")
    assert [(r["username"], r["description"]) for r in fault["joined_reports"]] == [("technician", "The floor is wet")]
    assert supervisor.get("/faults/99").status_code == 404
    assert TestClient(app).get("/faults/1").status_code == 401


def test_joining_never_removes_an_injury(supervisor):
    add_fault(supervisor, injuries=True)
    report = {"machine": "Lathe 2", "description": "Oil", "injuries": False, "damage": False, "priority": "low"}
    fault = supervisor.post("/faults/1/confirm", json=report).json()
    assert (fault["priority"], fault["injuries"]) == ("urgent", 1)


def test_a_finished_fault_is_not_a_duplicate(supervisor):
    add_fault(supervisor)
    change(supervisor, 1, "in_progress")
    change(supervisor, 1, "done")
    assert add_fault(supervisor).status_code == 200


@pytest.mark.parametrize("first, second, same", [
    (("المكينة الثالثة", ""), ("ماكينه رقم ٣", "المصنع 33"), True),
    (("المخرطة", "المصنع رقم ثلاثه"), ("مخرطة", "مصنع 3"), True),
    (("المنشار", "الورشة رقم 33"), ("منشار", "ورشة 33"), True),
    (("المنشار", "الورشة رقم 33"), ("المنشار", "الورشة رقم 12"), False),
    (("Machine 3", ""), ("Machine 33", ""), False),
    (("Laser cutter", "Hall B"), ("cutter", ""), True),
    (("Pump 7", ""), ("Lathe 7", ""), False),
])
def test_looks_same(first, second, same):
    a, b = ({"machine": machine, "location": location} for machine, location in (first, second))
    assert looks_same(a, b) is same


# --- Login and roles ---

def test_login_is_required(supervisor):
    visitor = TestClient(app)
    assert visitor.get("/faults").status_code == 401
    assert add_fault(visitor).status_code == 401


def test_wrong_password_is_rejected(supervisor):
    response = TestClient(app).post("/login", json={"username": "boss", "password": "wrong-password"})
    assert response.status_code == 401


def test_setup_works_only_once(supervisor):
    response = TestClient(app).post("/setup", json={"username": "other", "password": PASSWORD})
    assert response.status_code == 403


def test_logout_ends_the_session(supervisor):
    supervisor.post("/logout")
    assert supervisor.get("/me").status_code == 401


def test_technician_repairs_but_cannot_set_priority(supervisor):
    technician = log_in_as(supervisor, "technician")
    add_fault(technician)
    assert technician.patch("/faults/1/priority", json={"priority": "low"}).status_code == 403
    assert change(technician, 1, "in_progress").json()["assigned_to"] == "technician"


def test_engineer_sets_priority_and_repairs(supervisor):
    engineer = log_in_as(supervisor, "engineer")
    add_fault(engineer)
    assert engineer.patch("/faults/1/priority", json={"priority": "high"}).json()["priority"] == "high"
    assert change(engineer, 1, "in_progress").json()["assigned_to"] == "engineer"


def test_only_supervisor_adds_accounts(supervisor):
    technician = log_in_as(supervisor, "technician")
    response = technician.post("/users", json={"username": "x", "password": PASSWORD, "role": "supervisor"})
    assert response.status_code == 403


# --- Reports from Thiqa ---

def thiqa_reports(client, key=None, **changes):
    report = {"machine": "Pump 7", "location": "Hall B", "subject": "Temperature",
              "description": "Do not trust the temperature sensor", "priority": "high"}
    return client.post("/thiqa-reports", json={**report, **changes},
                       headers={"X-Sensor-Key": key or open("sensor_key.txt").read()})


def test_thiqa_opens_one_fault_for_each_subject(supervisor):
    assert thiqa_reports(supervisor).json() == {"fault": 1, "new": True}
    assert thiqa_reports(supervisor).json() == {"fault": 1, "new": False}
    assert thiqa_reports(supervisor, subject="machine").json() == {"fault": 2, "new": True}
    assert thiqa_reports(supervisor, machine="Pump 8").json() == {"fault": 3, "new": True}
    fault = supervisor.get("/faults/1").json()
    assert (fault["reported_by"], fault["priority"], fault["checked_by_person"]) == ("Thiqa", "high", 0)


def test_a_fault_becomes_urgent_when_it_gets_worse(supervisor):
    thiqa_reports(supervisor)
    thiqa_reports(supervisor, priority="urgent", description="Temperature is over its limit")
    thiqa_reports(supervisor)  # a later, milder report does not lower it
    fault = supervisor.get("/faults/1").json()
    assert (fault["priority"], fault["checked_by_person"]) == ("urgent", 0)  # still nobody has looked at it
    changes = supervisor.get("/faults/1").json()["changes"]
    assert [(c["username"], c["new_value"], c["reason"]) for c in changes] == [
        ("Thiqa", "urgent", "Temperature is over its limit")]


def test_a_persons_report_does_not_hide_an_alarm(supervisor):
    add_fault(supervisor, machine="Pump 7", location="Hall B", description="Broken light")
    assert thiqa_reports(supervisor).json() == {"fault": 2, "new": True}


def test_thiqa_opens_a_new_fault_if_the_problem_returns(supervisor):
    thiqa_reports(supervisor)
    change(supervisor, 1, "in_progress")
    change(supervisor, 1, "done")
    assert thiqa_reports(supervisor).json() == {"fault": 2, "new": True}


def test_reports_need_the_sensor_key(supervisor):
    assert thiqa_reports(supervisor, key="wrong").status_code == 401
    assert supervisor.post("/thiqa-reports", json={}).status_code == 401
    assert TestClient(app).get("/machines").status_code == 401


def test_nobody_can_be_called_sensor(supervisor):
    new = {"username": "Sensor", "password": PASSWORD, "role": "technician"}
    assert supervisor.post("/users", json=new).status_code == 422


# --- Machines ---

def machine_states(client):
    return {row["machine"]: row["state"] for row in client.get("/machines").json()}


def test_machine_state_follows_the_repair(supervisor):
    add_fault(supervisor, machine_stopped=True)
    assert machine_states(supervisor) == {"Lathe 2": "stopped"}
    change(supervisor, 1, "in_progress")
    assert machine_states(supervisor) == {"Lathe 2": "under_repair"}
    change(supervisor, 1, "done")
    assert machine_states(supervisor) == {}  # nothing is wrong with it any more


def test_machine_that_needs_someone_comes_first(supervisor):
    thiqa_reports(supervisor)
    add_fault(supervisor, machine_stopped=True)
    assert machine_states(supervisor) == {"Lathe 2": "stopped", "Pump 7": "needs_repair"}
    assert list(machine_states(supervisor)) == ["Lathe 2", "Pump 7"]


def test_reports_of_one_machine_are_joined(supervisor):
    thiqa_reports(supervisor)
    fault = {"machine": "pump number 7", "description": "Noise", "injuries": False, "damage": False}
    supervisor.post("/faults?is_new=true", json=fault)
    rows = supervisor.get("/machines").json()
    assert [(row["machine"], row["location"], row["open_orders"]) for row in rows] == [("Pump 7", "Hall B", [1, 2])]


def test_same_name_in_two_places_is_two_machines(supervisor):
    add_fault(supervisor, location="Hall A")
    fault = {"machine": "Lathe 2", "location": "Hall B", "description": "Leak", "injuries": False, "damage": False}
    supervisor.post("/faults?is_new=true", json=fault)
    supervisor.post("/faults?is_new=true", json={**fault, "location": ""})  # no way to know which one
    assert len(supervisor.get("/machines").json()) == 3


# --- Corrections and history ---

def correct(client, **changes):
    values = {"machine": "Lathe 2", "location": "", "description": "Oil leak", "machine_stopped": False,
              "injuries": False, "injury_details": "", "damage": False, "damage_details": "",
              "reason": "Chosen by mistake"}
    return client.patch("/faults/1/correct", json={**values, **changes})


def history(client):
    return [(c["username"], c["field"], c["old_value"], c["new_value"])
            for c in client.get("/faults/1").json()["changes"]]


def test_history_shows_who_changed_what(supervisor):
    engineer = log_in_as(supervisor, "engineer")
    add_fault(engineer)
    engineer.patch("/faults/1/priority", json={"priority": "high"})
    engineer.patch("/faults/1/priority", json={"priority": "high"})  # no change, so not recorded
    change(supervisor, 1, "in_progress")
    assert history(supervisor) == [("engineer", "priority", "medium", "high"), ("boss", "status", "new", "in_progress")]


def test_correcting_an_injury_unlocks_the_priority_and_keeps_the_old_value(supervisor):
    add_fault(supervisor, injuries=True, injury_details="Hand")
    fault = correct(supervisor).json()
    assert (fault["injuries"], fault["injury_details"], fault["priority"]) == (0, "", "urgent")
    assert ("boss", "injuries", 1, 0) in history(supervisor)
    assert supervisor.get("/faults/1").json()["changes"][0]["reason"] == "Chosen by mistake"
    assert supervisor.patch("/faults/1/priority", json={"priority": "low"}).status_code == 200


def test_correcting_to_an_injury_makes_it_urgent(supervisor):
    add_fault(supervisor, priority="low")
    assert correct(supervisor, injuries=True).json()["priority"] == "urgent"


def test_corrections_that_are_refused(supervisor):
    add_fault(supervisor)
    assert correct(supervisor, location="Hall B", reason="").status_code == 422
    assert correct(supervisor).status_code == 400


def test_reporter_corrects_only_their_own_new_report(supervisor):
    technician, engineer = log_in_as(supervisor, "technician"), log_in_as(supervisor, "engineer")
    add_fault(technician)
    assert correct(engineer, location="Hall B").status_code == 403
    assert correct(technician, location="Hall B").json()["location"] == "Hall B"
    change(engineer, 1, "in_progress")
    assert correct(technician, location="Hall C").status_code == 403
    assert correct(supervisor, location="Hall C").status_code == 200


def test_reporter_can_add_an_injury_but_not_remove_it(supervisor):
    technician = log_in_as(supervisor, "technician")
    add_fault(technician)
    injured = {"injuries": True, "injury_details": "Hand"}
    assert correct(technician, **injured).json()["priority"] == "urgent"
    assert correct(technician).status_code == 403
    assert correct(technician, injuries=True, injury_details=" ").status_code == 403
    assert correct(technician, **injured, location="Hall B").status_code == 200
    assert correct(supervisor).json()["injuries"] == 0


def test_history_of_joined_and_thiqa_changes(supervisor):
    thiqa_reports(supervisor)
    thiqa_reports(supervisor, priority="urgent")
    report = {"machine": "Pump 7", "description": "Hot", "injuries": True, "damage": False}
    supervisor.post("/faults/1/confirm", json=report)
    assert history(supervisor) == [("Thiqa", "priority", "high", "urgent"), ("boss", "injuries", 0, 1)]


# --- Passwords ---

def try_login(username, password):
    return TestClient(app).post("/login", json={"username": username, "password": password}).status_code


def test_too_many_wrong_passwords_lock_the_name(supervisor, monkeypatch):
    assert [try_login("boss", "wrong-password") for _ in range(6)] == [401] * 5 + [429]
    assert try_login("BOSS", PASSWORD) == 429  # even the right one, in any letter case
    assert [try_login("nobody", "wrong-password") for _ in range(6)] == [401] * 5 + [429]
    monkeypatch.setattr("auth.LOCK_SECONDS", -1)  # the lock time has passed
    assert try_login("boss", PASSWORD) == 200


def test_a_right_password_clears_the_wrong_tries(supervisor):
    for _ in range(3):
        assert [try_login("boss", "wrong-password") for _ in range(4)] == [401] * 4
        assert try_login("boss", PASSWORD) == 200


def test_supervisor_can_unlock_with_a_new_password(supervisor):
    log_in_as(supervisor, "technician")
    for _ in range(6):
        try_login("technician", "wrong-password")
    supervisor.patch("/users/2", json={"password": "another-password"})
    assert try_login("technician", "another-password") == 200


def test_changing_my_password(supervisor):
    other_device = TestClient(app)
    other_device.post("/login", json={"username": "boss", "password": PASSWORD})
    change = {"current": "wrong-password", "new": "another-password"}
    assert supervisor.post("/me/password", json=change).status_code == 400
    assert supervisor.post("/me/password", json={**change, "current": PASSWORD}).status_code == 200
    assert supervisor.get("/me").status_code == 200
    assert other_device.get("/me").status_code == 401
    assert (try_login("boss", PASSWORD), try_login("boss", "another-password")) == (401, 200)


def test_a_stolen_database_cannot_be_used_to_log_in(supervisor):
    secret = supervisor.post("/connect/start").json()["secret"]
    stolen = open("maintenance.db", "rb").read()
    for value in [PASSWORD, supervisor.cookies["session"], secret]:
        assert value.encode() not in stolen

    with get_db() as db:
        stored = db.execute("SELECT token FROM sessions").fetchone()["token"]
    thief = TestClient(app, cookies={"session": stored})
    assert thief.get("/me").status_code == 401


# --- Editing accounts (the supervisor is account 1, the next one is 2) ---

def test_rename_keeps_the_persons_reports(supervisor):
    technician = log_in_as(supervisor, "technician")
    add_fault(technician)
    change(technician, 1, "in_progress")
    assert supervisor.patch("/users/2", json={"username": "saleh"}).status_code == 200
    fault = supervisor.get("/faults").json()[0]
    assert (fault["reported_by"], fault["assigned_to"]) == ("saleh", "saleh")


def test_new_role_applies_at_once(supervisor):
    technician = log_in_as(supervisor, "technician")
    supervisor.patch("/users/2", json={"role": "engineer"})
    assert technician.get("/me").json()["role"] == "engineer"


def test_new_password_logs_the_person_out(supervisor):
    technician = log_in_as(supervisor, "technician")
    supervisor.patch("/users/2", json={"password": "another-password"})
    assert technician.get("/me").status_code == 401
    login = {"username": "technician", "password": "another-password"}
    assert technician.post("/login", json=login).status_code == 200


def test_deactivated_account_cannot_be_used(supervisor):
    technician = log_in_as(supervisor, "technician")
    login = {"username": "technician", "password": PASSWORD}
    supervisor.patch("/users/2", json={"active": False})
    assert technician.get("/me").status_code == 401
    assert technician.post("/login", json=login).status_code == 403
    supervisor.patch("/users/2", json={"active": True})
    assert technician.post("/login", json=login).status_code == 200


def test_account_edits_that_are_refused(supervisor):
    engineer = log_in_as(supervisor, "engineer")
    assert engineer.patch("/users/2", json={"role": "technician"}).status_code == 403
    assert supervisor.patch("/users/1", json={"active": False}).status_code == 403
    assert supervisor.patch("/users/2", json={"username": "BOSS"}).status_code == 409
    assert supervisor.patch("/users/2", json={"role": "supervisor"}).status_code == 422
    assert supervisor.patch("/users/99", json={"active": False}).status_code == 404


# --- Reading a report ---

@pytest.mark.parametrize("text, machine, stopped, injuries, damage", [
    ("المكينة رقم 3 وقفت وفيه عامل انجرح", "المكينة رقم 3", True, True, None),
    ("المكينة الثالثة تطلع صوت غريب وما فيه إصابات", "المكينة الثالثة", None, False, None),
    ("ما فيه أضرار بس واحد انصاب", None, None, True, False),
    ("المكبس الأول وقف وعامل انصاب بيده", "المكبس الأول", True, True, None),
    ("Pump 7 stopped, no injuries but the pipe is damaged", "Pump 7", True, False, True),
    ("ماكينه الCNC اللي في المصنع رقم 5 توقفت بعد التشغيل مباشره وما فيه اي اصابات او اضرار",
     "ماكينه الCNC", True, False, False),
    ("ما فيه اضرار او اصابات", None, None, False, False),
    ("Pump 7 stopped with no injuries or damage", "Pump 7", True, False, False),
    ("no damage or smoke but Sami is injured", None, None, True, False),
    ("ما فيه اضرار وواحد انصاب", None, None, True, False),
    ("فيه مشكلة", None, None, None, None),
])
def test_keyword_rules(text, machine, stopped, injuries, damage):
    fields = extract_with_rules(text)
    assert (fields.machine, fields.machine_stopped, fields.injuries, fields.damage) == (machine, stopped, injuries, damage)


def test_rules_on_an_english_report():
    fields = extract_with_rules("The laser cutter in the first location has injured one of the technicians, "
                                "Tariq; it's stopped for now, and there is no property damage")
    assert fields.machine == "laser cutter"
    assert fields.location == "first location"
    assert "Tariq" in fields.injury_details
    assert (fields.machine_stopped, fields.injuries, fields.damage) == (True, True, False)


def test_rules_on_an_arabic_report():
    fields = extract_with_rules("الماكينه الثالثه في المصنع رقم 33 وقفت عن الشغل ما في اصابة ولا في اي ضرر بالممتلكات")
    assert fields.machine == "الماكينه الثالثه"
    assert fields.location == "المصنع رقم 33"
    assert (fields.machine_stopped, fields.injuries, fields.damage) == (True, False, False)


@pytest.mark.parametrize("text, machine, location", [
    ("Pump 7 is leaking in hall B", "Pump 7", "hall B"),
    ("The machine is making a strange noise", "machine", None),
    ("مكينة الليزر في الورشة الثانية تحمى", "مكينة الليزر", "الورشة الثانية"),
    ("الرافعة في المستودع رقم 2 ما تشتغل", "الرافعة", "المستودع رقم 2"),
    ("المخرطة في المصنع رقم ثلاثه طلع منها صوت غريب", "المخرطة", "المصنع رقم ثلاثه"),
    ("Pump seven stopped near line three", "Pump seven", "line three"),
    ("المكينة اليوم تطلع صوت", None, None),
])
def test_machine_and_location(text, machine, location):
    fields = extract_with_rules(text)
    assert (fields.machine, fields.location) == (machine, location)


def test_extract_uses_rules_without_a_key(supervisor):
    response = supervisor.post("/extract", json={"text": "Pump 7 stopped"}).json()
    assert response["source"] == "rules"
    assert response["fields"]["priority"] == "urgent"


def test_extract_falls_back_when_ai_fails(supervisor, monkeypatch):
    def broken(text):
        raise RuntimeError("no network")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-real-key")
    monkeypatch.setattr("extract.extract_with_ai", broken)
    assert supervisor.post("/extract", json={"text": "Pump 7 stopped"}).json()["source"] == "rules"


# --- MCP server ---

@pytest.fixture
def claude(supervisor, monkeypatch):
    opened = []
    monkeypatch.setattr(mcp_server, "api", TestClient(app))
    monkeypatch.setattr(mcp_server, "pending", {})
    monkeypatch.setattr(mcp_server.webbrowser, "open", opened.append)
    return opened


def allow_latest(person):
    return person.post("/connect/allow", json={"code": mcp_server.pending["code"]})


def test_claude_acts_as_the_person_who_allowed_it(supervisor, claude):
    engineer = log_in_as(supervisor, "engineer")
    with pytest.raises(ToolError, match="press Allow"):
        mcp_server.who_is_connected()
    assert mcp_server.pending["code"] in claude[0]
    assert allow_latest(engineer).status_code == 200

    fault = mcp_server.report_fault("Pump 7", "Oil leak", "low", False, injuries=True, damage=False)
    assert (fault["reported_by"], fault["priority"]) == ("engineer", "urgent")
    assert mcp_server.update_fault_status(1, "in_progress")["assigned_to"] == "engineer"


def test_claude_loses_access_when_the_account_is_deactivated(supervisor, claude):
    technician = log_in_as(supervisor, "technician")
    with pytest.raises(ToolError):
        mcp_server.who_is_connected()
    allow_latest(technician)
    assert mcp_server.who_is_connected()["username"] == "technician"
    supervisor.patch("/users/2", json={"active": False})
    with pytest.raises(ToolError, match="press Allow"):
        mcp_server.list_faults()


def test_claude_can_switch_to_another_person(supervisor, claude):
    for role in ["engineer", "technician"]:
        person = log_in_as(supervisor, role)
        with pytest.raises(ToolError):
            mcp_server.who_is_connected()
        allow_latest(person)
        assert mcp_server.who_is_connected()["username"] == role
        mcp_server.disconnect()


def test_waiting_does_not_open_a_second_page(supervisor, claude):
    for _ in range(2):
        with pytest.raises(ToolError, match="press Allow"):
            mcp_server.list_faults()
    assert len(claude) == 1


def test_allow_needs_login_and_works_once(supervisor):
    visitor = TestClient(app)
    request = visitor.post("/connect/start").json()
    code = {"code": request["code"]}
    assert visitor.post("/connect/allow", json=code).status_code == 401
    assert supervisor.post("/connect/allow", json=code).status_code == 200
    assert supervisor.post("/connect/allow", json=code).status_code == 404

    secret = {"secret": request["secret"]}
    assert TestClient(app).post("/connect/finish", json=secret).status_code == 200
    assert TestClient(app).post("/connect/finish", json=secret).status_code == 404


def test_expired_request_is_rejected(supervisor, monkeypatch):
    monkeypatch.setattr("auth.CONNECT_SECONDS", -1)
    code = supervisor.post("/connect/start").json()["code"]
    assert supervisor.post("/connect/allow", json={"code": code}).status_code == 404


def test_claude_can_join_or_separate_a_duplicate(supervisor, claude):
    with pytest.raises(ToolError):
        mcp_server.who_is_connected()
    allow_latest(supervisor)
    report = dict(machine="Pump 7", description="Oil leak", priority="low",
                  machine_stopped=False, injuries=False, damage=False)
    mcp_server.report_fault(**report)
    with pytest.raises(ToolError, match="already be reported"):
        mcp_server.report_fault(**report)
    assert mcp_server.report_fault(**report, same_as=1)["id"] == 1
    assert mcp_server.report_fault(**report, is_new=True)["id"] == 2


# --- Pages ---

def test_every_file_the_pages_need_is_there(supervisor):
    for page in ("/", "/login", "/connect", "/static/style.css", "/static/app.js"):
        text = supervisor.get(page).text
        links = re.findall(r'"(/[a-z]+(?:/[\w.-]+)?\.(?:svg|css|js))', text)
        links += ["/static/" + name for name in re.findall(r"url\((fonts/[\w.-]+)\)", text)]
        assert links, page
        for link in links:
            assert supervisor.get(link).status_code == 200, link


def test_every_icon_exists():
    def read(name):
        return (Path(__file__).parent / name).read_text(encoding="utf-8")

    script = read("static/app.js")
    icons = set(re.findall(r'id="([a-z]+)"', read("static/icons.svg")))
    used = set(re.findall(r"icons\.svg#([a-z]+)", read("index.html")))
    used |= set(re.findall(r'\["([a-z]+)", /', script))  # machines
    used |= set(re.findall(r'(?:icon|button)\("([a-z]+)"', script)) | {"machine"}
    used |= {name for line in re.findall(r"const (?:NEXT|STATES|ROLES) = .*", script)
             for name in re.findall(r', "([a-z]+)"\]', line)}
    used |= {name for line in re.findall(r"const tags = .*\n.*", script) for name in re.findall(r'\["([a-z]+)"', line)}
    assert len(used) > 20
    assert used <= icons
