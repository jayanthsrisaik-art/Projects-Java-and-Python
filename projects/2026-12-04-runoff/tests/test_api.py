def create(client, **kw):
    body = {"title": "Team lunch", "candidates": ["Pho", "Tacos", "Curry"], "voters": 4,
            "tiebreak_seed": "lunch"}
    body.update(kw)
    r = client.post("/api/elections", json=body)
    assert r.status_code == 201, r.text
    return r.json()


def vote(client, eid, token, ranking):
    return client.post(f"/api/elections/{eid}/ballots", json={"ranking": ranking},
                       headers={"Authorization": f"Bearer {token}"})


def test_full_flow(client):
    e = create(client)
    eid = e["id"]
    info = client.get(f"/api/elections/{eid}").json()
    assert info["status"] == "open" and info["ballots_cast"] == 0
    rankings = [["Pho", "Curry"], ["Tacos", "Curry"], ["Curry", "Tacos"], ["Pho"]]
    for t, r in zip(e["tokens"], rankings):
        assert vote(client, eid, t, r).status_code == 201
    assert client.get(f"/api/elections/{eid}/results").status_code == 409
    assert client.post(f"/api/elections/{eid}/close").status_code == 403
    assert client.post(f"/api/elections/{eid}/close",
                       headers={"X-Admin-Key": e["admin_key"]}).status_code == 200
    res = client.get(f"/api/elections/{eid}/results").json()
    # R1 Pho 2, Tacos 1, Curry 1 -> tie Tacos/Curry broken by lot; either way Pho
    # has 2 of 4 and the second round decides.
    assert res["rounds"][0]["tallies"] == {"Pho": 2, "Tacos": 1, "Curry": 1}
    assert res["rounds"][0]["tiebreak"]["method"] == "lot"
    assert res["winner"] in {"Tacos", "Curry", "Pho"}
    assert len(client.get(f"/api/elections/{eid}/ballots").json()) == 4


def test_status_codes(client):
    e = create(client)
    eid, t = e["id"], e["tokens"][0]
    assert vote(client, eid, t, ["Pizza"]).status_code == 422
    assert vote(client, eid, t, []).status_code == 422
    assert vote(client, eid, "bogus", ["Pho"]).status_code == 401
    r = client.post(f"/api/elections/{eid}/ballots", json={"ranking": ["Pho"]})
    assert r.status_code == 401
    first = vote(client, eid, t, ["Pho"])
    again = vote(client, eid, t, ["Pho"])
    assert first.status_code == 201 and again.status_code == 200
    assert again.json() == {"receipt": first.json()["receipt"], "replayed": True}
    assert vote(client, eid, t, ["Tacos"]).status_code == 409
    assert client.get("/api/elections/missing").status_code == 404
    assert client.post("/api/elections", json={"title": "x", "candidates": ["a"],
                                               "voters": 1}).status_code == 422


def test_index_served(client):
    r = client.get("/")
    assert r.status_code == 200 and "runoff" in r.text
