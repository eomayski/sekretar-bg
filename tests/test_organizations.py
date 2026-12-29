"""Тестове за организациите: членове, кратко име, гласови отпечатъци."""

import json
import re

import pytest
from test_api import _upload, env  # noqa: F401 — env е fixture

from sekretar import db, jobs
from sekretar.llm import LlmClient

ORG = {"slug": "os-plovdiv", "name": "Общински съвет", "glossary": "САК | САЩ\nИва Попова | Папова"}


def test_членовете_се_пазят_и_редактират(env) -> None:
    client, _ = env
    created = client.post("/organizations", json={**ORG, "members": [" Иван  Петров", "", "Ива Попова", "Иван Петров"]})
    assert created.status_code == 201 and created.json()["members"] == ["Иван Петров", "Ива Попова"]
    url = "/organizations/os-plovdiv"
    # Без поле „members“ членовете остават.
    assert client.put(url, json={**ORG, "name": "Ново име"}).json()["members"] == ["Иван Петров", "Ива Попова"]
    assert client.put(url, json={**ORG, "members": []}).json()["members"] == []


@pytest.mark.parametrize("wrong", [{"slug": "../тайни"}, {"slug": "../x"}, {"slug": ""}, {"slug": "ab\n"}, {"name": " "}])
def test_невалидна_организация(env, wrong) -> None:
    client, _ = env
    assert client.post("/organizations", json={**ORG, **wrong}).status_code == 422


def test_имената_влизат_в_речника_без_повторение(env) -> None:
    client, factory = env
    client.post("/organizations", json={**ORG, "members": ["Иван Петров", "Ива Попова"]})
    with factory() as session:
        org = session.query(db.Organization).filter_by(slug="os-plovdiv").one()
        glossary = jobs.glossary_of(org)
    assert glossary.terms() == ["САК", "Ива Попова", "Иван Петров"]
    assert glossary.термини[1].грешни == ["Папова"]


def test_организация_отпреди_членовете(env) -> None:
    client, factory = env
    with factory() as session:
        session.query(db.Organization).update({"members": None})
        session.commit()
    assert client.get("/organizations").json()[0]["members"] == []
    assert _upload(client)["members"] == []


def test_вижда_се_кой_има_отпечатък_но_не_и_самият_отпечатък(env, tmp_path, monkeypatch) -> None:
    client, _ = env
    monkeypatch.setenv("SEKRETAR_VOICEPRINTS_DIR", str(tmp_path))
    library = tmp_path / "sak.json"
    library.write_text(json.dumps({"Иван Петров": [{"отпечатък": [0.125]}]}), encoding="utf-8")
    response = client.get("/organizations")
    assert response.json()[0]["voiceprints"] == ["Иван Петров"] and "0.125" not in response.text
    library.write_text("{", encoding="utf-8")
    assert client.get("/organizations").json()[0]["voiceprints"] == []


def test_видът_на_протокола_се_избира_и_пази(env) -> None:
    client, _ = env
    assert client.get("/organizations").json()[0]["protocol_kind"] == "резюме"
    created = client.post("/organizations", json={**ORG, "protocol_kind": "стенографски"}).json()
    assert created["protocol_kind"] == "стенографски"
    url = "/organizations/os-plovdiv"
    assert client.put(url, json=ORG).json()["protocol_kind"] == "стенографски"  # без поле — без промяна
    assert client.put(url, json={**ORG, "protocol_kind": "резюме"}).json()["protocol_kind"] == "резюме"
    assert client.put(url, json={**ORG, "protocol_kind": "друг"}).status_code == 422


class _Verbatim(LlmClient):
    structure = '{"начала": [], "решения": []}'

    def chat(self, system, user):
        if "ОТКЪСИ:" not in user:
            return self.structure
        return re.sub(r"(?m)^(#\d+) \[[^\]]*\]", r"\1", user.split("ОТКЪСИ:\n")[1])


def test_стенографска_чернова_и_второ_мнение(env) -> None:
    client, factory = env
    client.put("/organizations/sak", json={"slug": "sak", "name": "Общински съвет", "protocol_kind": "стенографски"})
    meeting = _upload(client)
    assert meeting["protocol_kind"] == "стенографски"
    jobs.run_once(factory, {jobs.ЧЕРНОВА: lambda s, m: jobs.draft_meeting(s, m, client=_Verbatim(), with_proofread=True)})
    done = client.get(f"/meetings/{meeting['id']}").json()
    assert done["status"] == "второ мнение чака" and [j["kind"] for j in done["jobs"]] == ["чернова", "второ мнение"]
    url = f"/meetings/{meeting['id']}/protocol"
    before = client.get(url).json()
    second = _Verbatim()
    second.structure = '{"начала": [], "решения": [{"точка": 1, "откъс": 0, "текст": "Приема бюджета."}]}'
    jobs.run_once(factory, {jobs.ВТОРО_МНЕНИЕ: lambda s, m: jobs.second_opinion_meeting(s, m, client=second)})
    version = client.get(url).json()
    assert client.get(f"/meetings/{meeting['id']}").json()["status"] == "за преглед"
    # Същата версия и същият текст — нов е само списъкът.
    assert version["version"] == before["version"] and version["protocol"] == before["protocol"]
    assert [(r["вид"], r["след"], r["прегледано"]) for r in version["review"]] == [("второ мнение", "Приема бюджета.", False)]
    mark = f"{url}/{version['version']}/review"
    assert client.put(f"{mark}/0", json={"done": True}).json()["прегледано"] is True
    assert client.get(url).json()["review"][0]["прегледано"] is True
    assert client.put(f"{mark}/1", json={"done": True}).status_code == 404
    protocol = version["protocol"]
    assert protocol["вид"] == "стенографски"
    # Думите, дописани от секретаря, не са предупреждение.
    protocol["точки"][0]["изказвания"][0]["резюме"] += " Допълнение на секретаря."
    saved = client.put(url, json=protocol).json()
    assert not [w for w in saved["warnings"] if "не са разпознати" in w]
    # Второ мнение по желание: сравнява се редакцията, а провереното не се връща за преглед.
    protocol["точки"][0]["решения"] = [{"текст": "Избира комисия.", "час": protocol["точки"][0]["изказвания"][0]["час"]}]
    client.put(url, json=protocol)
    ask = f"/meetings/{meeting['id']}/second-opinion"
    assert client.post(ask).status_code == 202
    assert client.post(ask).status_code == 409  # вече чака
    jobs.run_once(factory, {jobs.ВТОРО_МНЕНИЕ: lambda s, m: jobs.second_opinion_meeting(s, m, client=second)})
    review = client.get(f"{url}?version={version['version']}").json()["review"]
    assert {(r["след"], r["прегледано"]) for r in review} == {("Приема бюджета.", True), ("Избира комисия.", False)}
