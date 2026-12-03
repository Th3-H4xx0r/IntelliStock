"""Login throttling (finding S-1): layered ip / net / user / global limits, soft caps, known devices."""
import pytest

from conftest import FakeClock
from mcp_server.authdb import AuthDB
from mcp_server.throttle import (
    DEFAULT_LIMITS,
    DEVICE_MAX_FAILURES,
    KnownDevices,
    LoginThrottle,
    normalize_username,
)

START = 1_800_000_000.0
DAY = 86_400


@pytest.fixture
def clock():
    return FakeClock(START)


@pytest.fixture
def db(settings):
    store = AuthDB(settings.db_path)
    yield store
    store.close()


@pytest.fixture
def lockouts():
    """Every (scope, key, seconds) the throttle reported, in order."""
    return []


def _throttle(db, clock, lockouts, **kwargs):
    return LoginThrottle(db, clock=clock, on_lockout=lambda *event: lockouts.append(event), **kwargs)


@pytest.fixture
def throttle(db, clock, lockouts):
    return _throttle(db, clock, lockouts)


@pytest.fixture
def devices(db, clock):
    return KnownDevices(db, clock=clock)


def _rows(db, table):
    return db.query_one(f"SELECT COUNT(*) AS n FROM {table}")["n"]


def test_five_failures_from_one_address_lock_that_address_for_60s(throttle, clock, lockouts):
    for kind in ("password", "password", "passkey", "totp"):
        assert throttle.record_failure("operator", kind, ip="203.0.113.9") is None
    assert throttle.check("operator", ip="203.0.113.9") is None
    assert throttle.record_failure("operator", "password", ip="203.0.113.9") == 60
    assert lockouts == [("ip", "203.0.113.9", 60)]
    assert throttle.check("operator", ip="203.0.113.9") == 60
    # Another address in another network is not locked, and neither is the user.
    assert throttle.check("operator", ip="198.51.100.7") is None
    assert throttle.check("operator") is None
    clock.advance(59.5)
    assert throttle.check("operator", ip="203.0.113.9") == 1  # rounded up: never 0 while still locked
    clock.advance(0.5)
    assert throttle.check("operator", ip="203.0.113.9") is None


def test_address_lockout_doubles_and_caps_at_an_hour(throttle, clock, lockouts):
    seen = []
    for _ in range(12):
        for _ in range(5):
            throttle.record_failure("x", "password", ip="203.0.113.9")
        seen.append(throttle.check("x", ip="203.0.113.9"))
        clock.advance(seen[-1] + 1)
    ip_seconds = [seconds for scope, _, seconds in lockouts if scope == "ip"]
    assert ip_seconds[:7] == [60, 120, 240, 480, 960, 1920, 3600]
    assert max(ip_seconds) == 3600


def test_a_network_locks_after_twenty_failures_across_its_addresses(throttle, lockouts):
    for i in range(20):
        throttle.record_failure("operator", "password", ip=f"203.0.113.{10 + (i % 4) * 10 + i // 4}")
    nets = [event for event in lockouts if event[0] == "net"]
    assert nets == [("net", "203.0.113.0/24", 300)]
    assert throttle.check("someone", ip="203.0.113.250") == 300   # a fresh address in the same /24
    assert throttle.check("someone", ip="203.0.114.1") is None


def test_ipv6_networks_are_64s(throttle, lockouts):
    for i in range(20):
        throttle.record_failure("operator", "password", ip=f"2001:db8:1:2::{i + 1:x}")
    assert ("net", "2001:db8:1:2::/64", 300) in lockouts
    assert throttle.check("x", ip="2001:db8:1:2:ffff::1") is not None
    assert throttle.check("x", ip="2001:db8:1:3::1") is None


def test_user_lockout_is_soft_and_capped_at_15_minutes(throttle, clock, lockouts):
    """S-1: an attacker spread over many networks can delay the operator, never lock them out for long."""
    worst = 0
    for round_ in range(40):
        for i in range(10):
            throttle.record_failure("operator", "password", ip=f"10.{round_}.{i}.1")
        left = throttle.check("operator", ip="192.0.2.1")
        worst = max(worst, left or 0)
        clock.advance((left or 0) + 1)
    user_seconds = [seconds for scope, _, seconds in lockouts if scope == "user"]
    assert user_seconds[:5] == [60, 120, 240, 480, 900]
    assert worst == DEFAULT_LIMITS["user"].cap_s == 900


def test_global_burst_locks_everyone_but_never_escalates(throttle, clock, lockouts):
    for i in range(50):
        throttle.record_failure(f"user{i}", "password", ip=f"10.{i}.0.1")
    assert ("global", None, 600) in lockouts
    assert throttle.check("anyone", ip="192.0.2.1") == 600
    clock.advance(601)
    for i in range(50):
        throttle.record_failure(f"user{i}", "password", ip=f"10.{i}.1.1")
    assert [event for event in lockouts if event[0] == "global"] == [("global", None, 600)] * 2


def test_without_an_address_only_user_and_global_count(throttle, lockouts):
    for _ in range(10):
        throttle.record_failure("operator", "password")
    assert lockouts == [("user", "operator", 60)]


def test_a_known_device_skips_every_lockout(throttle, devices, lockouts):
    token = devices.issue("u-1", "Operator")
    device = devices.match(token, " operator ")
    assert device is not None
    for i in range(60):
        throttle.record_failure(f"x{i}", "password", ip="203.0.113.9")
    assert throttle.check("operator", ip="203.0.113.9") is not None
    assert throttle.check("operator", ip="203.0.113.9", device=device) is None


def test_a_device_cookie_is_bound_to_its_user(devices):
    token = devices.issue("u-1", "operator")
    assert devices.match(token, "operator") is not None
    assert devices.match(token, "someone-else") is None
    assert devices.match("mcpdv_" + "x" * 40, "operator") is None
    assert devices.match(None, "operator") is None


def test_device_expires(devices, clock):
    token = devices.issue("u-1", "operator")
    clock.advance(91 * DAY)
    assert devices.match(token, "operator") is None


def test_ten_device_failures_forget_the_device(throttle, devices, db, lockouts):
    token = devices.issue("u-1", "operator")
    device = devices.match(token, "operator")
    for _ in range(DEVICE_MAX_FAILURES - 1):
        assert throttle.record_failure("operator", "password", ip="203.0.113.9", device=device) is None
    assert devices.match(token, "operator") is not None
    throttle.record_failure("operator", "password", ip="203.0.113.9", device=device)
    assert devices.match(token, "operator") is None
    assert lockouts == []   # a device's failures never lock anyone else


def test_device_success_resets_its_count(throttle, devices):
    token = devices.issue("u-1", "operator")
    device = devices.match(token, "operator")
    for _ in range(DEVICE_MAX_FAILURES - 1):
        throttle.record_failure("operator", "password", device=device)
    throttle.record_success("operator", device=device)
    for _ in range(DEVICE_MAX_FAILURES - 1):
        throttle.record_failure("operator", "password", device=device)
    assert devices.match(token, "operator") is not None


def test_a_user_keeps_at_most_ten_devices(devices, db, clock):
    tokens = []
    for _ in range(12):
        tokens.append(devices.issue("u-1", "operator"))
        clock.advance(1)
    assert _rows(db, "known_devices") == 10
    assert devices.match(tokens[0], "operator") is None
    assert devices.match(tokens[-1], "operator") is not None


def test_failures_before_a_lockout_do_not_count_again(throttle, clock, lockouts):
    for _ in range(5):
        throttle.record_failure("operator", "password", ip="203.0.113.9")
    clock.advance(61)
    assert throttle.record_failure("operator", "password", ip="203.0.113.9") is None


def test_success_clears_the_users_failures_but_keeps_the_level(throttle, clock, lockouts):
    for _ in range(9):
        throttle.record_failure("operator", "password")
    throttle.record_success("operator")
    assert throttle.record_failure("operator", "password") is None


def test_failures_expire_after_window(throttle, clock):
    for _ in range(4):
        throttle.record_failure("operator", "password", ip="203.0.113.9")
    clock.advance(901)
    assert throttle.record_failure("operator", "password", ip="203.0.113.9") is None


def test_username_normalized(throttle, lockouts):
    for name in (" Operator", "OPERATOR", "operator ") * 4:
        throttle.record_failure(name, "password")
    assert ("user", "operator", 60) in lockouts
    assert normalize_username("  A" * 100) == ("  a" * 100).strip()[:128]


def test_user_named_global_does_not_lock_everyone(throttle, lockouts):
    for _ in range(10):
        throttle.record_failure("global", "password")
    assert lockouts == [("user", "global", 60)]
    assert throttle.check("operator") is None


def test_active_lockouts_and_clear(throttle):
    for _ in range(5):
        throttle.record_failure("operator", "password", ip="203.0.113.9")
    for _ in range(5):
        throttle.record_failure("operator", "password")
    kinds = sorted(scope for scope, _, _ in throttle.active_lockouts())
    assert kinds == ["ip", "user"]
    assert throttle.clear() == 2
    assert throttle.active_lockouts() == []


def test_purge_keeps_lockouts_that_still_matter(throttle, clock, db):
    for _ in range(5):
        throttle.record_failure("operator", "password", ip="203.0.113.9")
    clock.advance(DAY - 100)
    throttle.purge()
    assert _rows(db, "lockouts") == 1   # it ended under a day ago: it still raises the next level
    clock.advance(200 + 60)
    throttle.purge()
    assert _rows(db, "lockouts") == 0
    assert _rows(db, "login_failures") == 0


# -- adversarial review fixes (2026-12-02) --------------------------------------------------------------------


def test_a_success_spends_failures_for_the_user_scope_only(throttle, clock, lockouts):
    """Review finding A-5: record_success used to delete the username's failures, so every operator sign-in handed
    a guesser on the same address fresh attempts. Now the address keeps counting them; the user's count restarts."""
    for _ in range(4):
        throttle.record_failure("operator", "password", ip="203.0.113.9")
    throttle.record_success("operator")
    assert throttle.record_failure("operator", "password", ip="203.0.113.9") == 60      # the 5th from that address
    assert lockouts == [("ip", "203.0.113.9", 60)]
    clock.advance(61)
    for n in range(9):                                       # 9 from 9 networks: the user count is 9
        throttle.record_failure("operator", "password", ip=f"198.51.{n}.7")
    throttle.record_success("operator")
    clock.advance(1)
    throttle.record_failure("operator", "password", ip="192.0.2.77")                    # 1 after the success
    assert throttle.check("operator", ip="192.0.2.78") is None
    assert [scope for scope, _, _ in lockouts] == ["ip"]
    # The success row never reads as a lockout, and a real one after it starts at level 1.
    assert [kind for kind, _, _ in throttle.active_lockouts()] == []
    for n in range(8):
        throttle.record_failure("operator", "password", ip=f"100.{n}.0.1")
    assert lockouts[-1][0] == "ip"                                                      # 9 since the success
    throttle.record_failure("operator", "password", ip="100.9.0.1")
    assert lockouts[-1] == ("user", "operator", 60)


def test_an_enrolment_ignores_the_network_and_global_lockouts(throttle, clock, lockouts):
    """Review finding A-4: a sprayed global lockout blocked every enrolment, the CLI's preapproved link included."""
    from mcp_server.throttle import ENROLL_SCOPES
    for n in range(DEFAULT_LIMITS["global"].limit):
        throttle.record_failure(f"guess{n}", "password", ip=f"198.51.{n % 3}.{n}")
    assert ("global", None, 600) in lockouts
    assert throttle.check("operator", ip="203.0.113.9") == 600
    assert throttle.check("operator", ip="203.0.113.9", scopes=ENROLL_SCOPES) is None
    # An enrolment's own failures count for its address and user only.
    for _ in range(4):
        assert throttle.record_failure("operator", "enroll", ip="203.0.113.9", scopes=ENROLL_SCOPES) is None
    assert throttle.record_failure("operator", "enroll", ip="203.0.113.9", scopes=ENROLL_SCOPES) == 60
    assert lockouts[-1] == ("ip", "203.0.113.9", 60)
