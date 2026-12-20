"""Firm workspaces, deal walls, per-session deals, encrypted storage and retention."""
from __future__ import annotations

import contextvars
from datetime import datetime, timedelta, timezone

import pytest

from app import auth
from app.config import get_settings


@pytest.fixture()
def accounts(tmp_path, monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "work_dir", tmp_path)
    monkeypatch.setattr(s, "signup_code", "")
    return s


def test_firm_signup_signin_and_roles(accounts):
    p = auth.sign_up("Northbank Capital", "Ana", "ana@northbank.com", "correct horse battery")
    assert p["role"] == "partner" and auth.is_admin(p) and auth.data_role(p) == "clean_team"
    with pytest.raises(ValueError):
        auth.sign_in("ana@northbank.com", "wrong password!!")
    assert auth.sign_in("ANA@northbank.com ", "correct horse battery")["firm"] == "Northbank Capital"
    temp = auth.add_member(p, "Ben", "ben@northbank.com", "associate")
    ben = auth.sign_in("ben@northbank.com", temp)
    assert ben["must_change"] and auth.data_role(ben) == "deal_team" and not auth.is_admin(ben)
    with pytest.raises(PermissionError):
        auth.add_member(ben, "Cat", "cat@northbank.com", "partner")
    auth.change_password("ben@northbank.com", temp, "a new long password")
    assert not auth.user("ben@northbank.com")["must_change"]
    with pytest.raises(ValueError):  # a firm keeps at least one partner
        auth.set_role(p, "ana@northbank.com", "associate")
    raw = auth.path().read_text()
    assert "correct horse" not in raw and "scrypt$" in raw  # only hashes are stored
    assert {e["action"] for e in auth.access_log(p["firm_id"])} >= {"firm_created", "signed_in", "member_added", "sign_in_failed"}


def test_signup_code(accounts, monkeypatch):
    monkeypatch.setattr(accounts, "signup_code", "letmein")
    with pytest.raises(ValueError):
        auth.sign_up("X", "x", "x@x.com", "long enough pw", code="nope")
    assert auth.sign_up("X", "x", "x@x.com", "long enough pw", code="letmein")["role"] == "partner"


def test_deal_walls(accounts):
    a = auth.sign_up("Firm A", "A", "a@a.com", "long enough pw")
    b = auth.sign_up("Firm B", "B", "b@b.com", "long enough pw")
    auth.register_deal("deal_a", a)
    auth.register_deal("deal_g", dict(auth.GUEST), guest_session="browser1")
    da, dg, sample = {"deal_id": "deal_a"}, {"deal_id": "deal_g"}, {"deal_id": "najm", "sample": True}
    assert auth.can_see(a, da) and not auth.can_see(b, da) and not auth.can_see(auth.GUEST, da, "browser1")
    assert auth.can_see(auth.GUEST, dg, "browser1") and not auth.can_see(auth.GUEST, dg, "browser2") and not auth.can_see(a, dg)
    assert all(auth.can_see(u, sample) for u in (a, b, auth.GUEST))
    assert auth.can_delete(a, da) and not auth.can_delete(b, da) and not auth.can_delete(a, sample)
    assoc = auth.user(a["email"]) | {"role": "associate"}
    assert not auth.can_delete(assoc, da)
    assert not auth.can_see(a, {"deal_id": "unregistered"})  # deals from before sign-in existed belong to nobody


def test_retention(accounts, monkeypatch):
    a = auth.sign_up("Firm A", "A", "a@a.com", "long enough pw")
    auth.register_deal("firm_deal", a)
    auth.register_deal("guest_deal", dict(auth.GUEST), guest_session="g")
    later = datetime.now(timezone.utc) + timedelta(hours=25)
    assert auth.expired_deals(later) == ["guest_deal"]  # firm deals are kept until deleted by default
    monkeypatch.setattr(accounts, "retention_days", 30)
    assert set(auth.expired_deals(datetime.now(timezone.utc) + timedelta(days=31))) == {"firm_deal", "guest_deal"}


def test_each_session_has_its_own_deal(tmp_path):
    from app.config import set_active_deal_dir
    from app.rules import deal

    root = get_settings().data_dir
    other = next(p for p in (root / "samples").iterdir() if (p / "deal.yaml").exists())

    def name_in(path):
        ctx = contextvars.copy_context()
        return ctx.run(lambda: (set_active_deal_dir(path), deal()["deal_id"])[1])

    a, b = name_in(root), name_in(other)
    assert a != b  # two sessions read two different deals at the same time


def test_encrypted_storage_roundtrip(accounts, monkeypatch, tmp_path):
    moto = pytest.importorskip("moto")
    import boto3

    from app import storage

    for k, v in {"r2_bucket": "dra-test", "r2_access_key_id": "k", "r2_secret_access_key": "s",
                 "r2_endpoint": "https://s3.us-east-1.amazonaws.com", "data_encryption_passphrase": "six random words for the test"}.items():
        monkeypatch.setattr(accounts, k, v)
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with moto.mock_aws():
        storage.reset()
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="dra-test")
        assert storage.enabled()
        f = tmp_path / "deals" / "d1" / "input" / "dataroom" / "contract.txt"
        f.parent.mkdir(parents=True)
        f.write_text("Customer may terminate on a change of control.")
        (tmp_path / "deals" / "d1" / "vdr.duckdb").write_bytes(b"index")  # derived: never stored
        storage.push(tmp_path / "deals")
        assert storage.flush() == 1
        keys = [o["Key"] for o in storage._client().list_objects_v2(Bucket="dra-test")["Contents"]]
        assert keys == ["v1/deals/d1/input/dataroom/contract.txt.enc"]
        blob = storage._client().get_object(Bucket="dra-test", Key=keys[0])["Body"].read()
        assert b"terminate" not in blob  # the provider holds ciphertext only
        f.unlink()
        assert storage.restore(force=True) == 1 and "change of control" in f.read_text()
        assert storage.check()[0]
        assert storage.delete_prefix(tmp_path / "deals" / "d1") == 1
        assert "Contents" not in storage._client().list_objects_v2(Bucket="dra-test", Prefix="v1/deals/")
    storage.reset()


def test_wrong_passphrase_cannot_read(accounts, monkeypatch, tmp_path):
    moto = pytest.importorskip("moto")
    import boto3
    from cryptography.fernet import InvalidToken

    from app import storage

    for k, v in {"r2_bucket": "dra-test2", "r2_access_key_id": "k", "r2_secret_access_key": "s",
                 "r2_endpoint": "https://s3.us-east-1.amazonaws.com", "data_encryption_passphrase": "the right phrase"}.items():
        monkeypatch.setattr(accounts, k, v)
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    with moto.mock_aws():
        storage.reset()
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="dra-test2")
        (tmp_path / "auth").mkdir()
        (tmp_path / "auth" / "accounts.json").write_text("{}")
        storage.push(tmp_path / "auth" / "accounts.json")
        storage.flush()
        monkeypatch.setattr(accounts, "data_encryption_passphrase", "a wrong phrase")
        storage.reset()
        (tmp_path / "auth" / "accounts.json").unlink()
        with pytest.raises(InvalidToken):
            storage.restore(force=True)
    storage.reset()


def test_each_workspace_has_its_own_join_code(accounts):
    a = auth.sign_up("Northbank Capital", "Ana", "ana@northbank.com", "correct horse battery")
    b = auth.sign_up("Harbour Partners", "Hal", "hal@harbour.com", "correct horse battery")
    ca, cb = auth.join_code(a)["code"], auth.join_code(b)["code"]
    assert ca != cb and len(ca) == 14
    with pytest.raises(ValueError):
        auth.join("WRONG-CODE-0000", "Zed", "zed@x.com", "correct horse battery")
    j = auth.join(ca.lower().replace("-", " "), "Ben", "ben@northbank.com", "correct horse battery")
    assert j["firm_id"] == a["firm_id"] and j["role"] == "associate" and not auth.is_admin(j)
    with pytest.raises(PermissionError):
        auth.join_code(j)
    auth.set_join(a, role="clean_team")
    assert auth.join(ca, "Cy", "cy@northbank.com", "correct horse battery")["role"] == "clean_team"
    with pytest.raises(ValueError):
        auth.set_join(a, role="partner")
    new = auth.set_join(a, new_code=True)["code"]
    with pytest.raises(ValueError):
        auth.join(ca, "Di", "di@northbank.com", "correct horse battery")  # the old code stops working
    auth.set_join(a, enabled=False)
    with pytest.raises(ValueError):
        auth.join(new, "Di", "di@northbank.com", "correct horse battery")
    assert auth.join(cb, "Ed", "ed@harbour.com", "correct horse battery")["firm_id"] == b["firm_id"]


def test_deal_teams_lockout_and_two_step(accounts):
    import time as _t

    from app import auth

    p = auth.sign_up("Acme", "Pat", "pat@acme.com", "correct horse battery")
    code = auth.join_code(p)["code"]
    a1 = auth.join(code, "Ann", "ann@acme.com", "correct horse battery")
    a2 = auth.join(code, "Bob", "bob@acme.com", "correct horse battery")
    auth.register_deal("d_ann", a1)
    deal = {"deal_id": "d_ann"}
    # need-to-know: creator and partners see it; another associate in the same firm does not
    assert auth.can_see(a1, deal) and auth.can_see(p, deal) and not auth.can_see(a2, deal)
    auth.set_deal_team(p, "d_ann", ["ann@acme.com", "bob@acme.com", "eve@other.com"])
    assert auth.can_see(a2, deal) and "eve@other.com" not in auth.deal_team("d_ann")
    with pytest.raises(PermissionError):
        auth.set_deal_team(a1, "d_ann", [])
    auth.remove_member(p, "bob@acme.com")
    assert "bob@acme.com" not in auth.deal_team("d_ann")

    # lockout after repeated wrong passwords; a partner can unlock
    for _ in range(5):
        with pytest.raises(ValueError):
            auth.sign_in("ann@acme.com", "wrong password!")
    with pytest.raises(ValueError, match="locked"):
        auth.sign_in("ann@acme.com", "correct horse battery")
    auth.unlock(p, "ann@acme.com")
    assert auth.sign_in("ann@acme.com", "correct horse battery")["email"] == "ann@acme.com"

    # two-step sign-in (RFC 6238 test vector, then a real enrolment)
    assert auth._totp("GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ", 59 // 30) == "287082"
    sec = auth.new_totp_secret()
    auth.enable_two_step("ann@acme.com", sec, auth._totp(sec, int(_t.time() // 30)))
    with pytest.raises(auth.NeedsCode):
        auth.sign_in("ann@acme.com", "correct horse battery")
    with pytest.raises(auth.NeedsCode):
        auth.sign_in("ann@acme.com", "correct horse battery", "000000" if auth._totp(sec, int(_t.time() // 30)) != "000000" else "111111")
    assert auth.sign_in("ann@acme.com", "correct horse battery", auth._totp(sec, int(_t.time() // 30)))["two_step"]

    # firm policy: members without two-step must enrol
    auth.set_firm_policy(p, require_two_step=True)
    assert auth.user("pat@acme.com")["must_enrol"] and not auth.user("ann@acme.com")["must_enrol"]
    with pytest.raises(PermissionError):
        auth.disable_two_step("ann@acme.com", "correct horse battery")

    # access events land in the firm's log; guests are not logged
    auth.log_event(a1, "source_viewed", "d_ann: SPA.pdf")
    auth.log_event(auth.GUEST, "source_viewed", "x")
    acts = [e["action"] for e in auth.access_log(p["firm_id"])]
    assert "source_viewed" in acts and "account_locked" in acts and "deal_team_added" in acts


def test_security_controls_map():
    from app import security_controls as sc

    cs = sc.controls()
    assert len(cs) >= 15 and all(c["iso"] and c["soc2"] and c["status"] in (sc.IMPLEMENTED, sc.PARTIAL, sc.ORG) for c in cs)
    assert sc.summary()["total"] == len(cs) and "| ISO 27001:2022 |" in sc.markdown()
