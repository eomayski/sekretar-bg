"""Тестове за организациите: членове, кратко име, гласови отпечатъци."""

import json

import pytest
from test_api import _upload, env  # noqa: F401 — env е fixture

from sekretar import db, jobs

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
