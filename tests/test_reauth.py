"""HA-free tests: signing in again when a provider rejects the stored sign-in."""
import asyncio
import json
import types

import pytest

import ha_stubs

PKG = "pv_reauth_under_test"
config_flow, const = ha_stubs.load(PKG, "config_flow", "const")


class _Flow(config_flow.PaketverfolgungConfigFlow):
    """The flow with Home Assistant's own part replaced by plain results."""

    def __init__(self, entry):
        self.context = {"entry_id": entry.entry_id}
        self.hass = ha_stubs.Hass([entry])
        self.reloads = []

        async def reload(entry_id):
            self.reloads.append(entry_id)

        self.hass.config_entries.async_reload = reload
        self.hass.config_entries.async_get_entry = lambda entry_id: entry

    def async_show_form(self, **form):
        return {"type": "form", "errors": {}, **form}

    def async_abort(self, reason):
        return {"type": "abort", "reason": reason}


def _entry(provider, **data):
    return ha_stubs.Entry(
        data={const.CONF_PROVIDER: provider, **data},
        options={const.CONF_NAMES: {"A": "Buch"}},
    )


def _start(entry):
    flow = _Flow(entry)
    return flow, asyncio.run(flow.async_step_reauth(entry.data))


PASSWORD_ACCOUNTS = {
    const.PROVIDER_DPD: types.SimpleNamespace(
        step="dpd_reauth",
        user=const.CONF_DPD_USERNAME,
        password=const.CONF_DPD_PASSWORD,
        client="DpdApiClient",
        errors=[
            (config_flow.DpdAuthError("no"), "invalid_auth"),
            (config_flow.DpdCaptchaError("captcha"), "dpd_captcha"),
            (config_flow.DpdApiError("down"), "cannot_connect"),
        ],
    ),
    const.PROVIDER_HERMES: types.SimpleNamespace(
        step="hermes_reauth",
        user=const.CONF_HERMES_USERNAME,
        password=const.CONF_HERMES_PASSWORD,
        client="HermesAccountClient",
        errors=[
            (config_flow.HermesAuthError("no"), "hermes_auth"),
            (config_flow.HermesAccountError("down"), "hermes_connect"),
        ],
    ),
}


def _password_client(monkeypatch, name, outcomes, used):
    class _Client:
        def __init__(self, session, *login):
            self.credentials = login

        async def login(self, *login):
            used.append(login or self.credentials)
            outcome = outcomes.pop(0)
            if outcome is not None:
                raise outcome

        async def fetch_shipments(self):
            return []

    monkeypatch.setattr(config_flow, name, _Client)


@pytest.mark.parametrize("provider", PASSWORD_ACCOUNTS)
def test_new_password_renews_the_entry(monkeypatch, provider):
    account = PASSWORD_ACCOUNTS[provider]
    entry = _entry(provider, **{account.user: "max", account.password: "old"})
    before = dict(entry.data)
    flow, form = _start(entry)
    assert form["step_id"] == account.step
    assert form["description_placeholders"] == {"username": "max"}

    used = []
    failures = [error for error, _ in account.errors]
    _password_client(monkeypatch, account.client, [*failures, None], used)
    submit = getattr(flow, f"async_step_{account.step}")
    for _, key in account.errors:
        form = asyncio.run(submit({account.password: "wrong"}))
        assert form["errors"] == {"base": key} and form["step_id"] == account.step
        assert entry.data == before and flow.reloads == []

    done = asyncio.run(submit({account.password: "new"}))
    assert done == {"type": "abort", "reason": "reauth_successful"}
    assert used[-1] == ("max", "new")
    assert entry.data == {**before, account.password: "new"}
    assert entry.options == {const.CONF_NAMES: {"A": "Buch"}}
    assert flow.reloads == [entry.entry_id]


def _amazon_client(monkeypatch, logins, codes=()):
    logins, codes = list(logins), list(codes)

    class _Client:
        def __init__(self, cookies=None):
            pass

        async def login(self, username, password):
            outcome = logins.pop(0)
            if isinstance(outcome, Exception):
                raise outcome
            return types.SimpleNamespace(otp=outcome)

        async def submit_otp(self, challenge, code):
            outcome = codes.pop(0)
            if outcome is not None:
                raise outcome

        async def close(self):
            pass

    monkeypatch.setattr(config_flow, "AmazonApiClient", _Client)
    monkeypatch.setattr(config_flow, "export_cookie_store", lambda client: "new")


AMAZON_LOGIN = {const.CONF_AMAZON_USERNAME: "m@x.de", const.CONF_AMAZON_PASSWORD: "pw"}


def test_amazon_session_is_renewed(monkeypatch):
    entry = _entry(const.PROVIDER_AMAZON, **{const.CONF_AMAZON_COOKIES: "old"})
    flow, form = _start(entry)
    assert form["step_id"] == "amazon_reauth"
    _amazon_client(monkeypatch, [config_flow.AmazonCaptchaError("x"), None])
    form = asyncio.run(flow.async_step_amazon_reauth(AMAZON_LOGIN))
    assert form["step_id"] == "amazon_reauth"
    assert form["errors"] == {"base": "amazon_captcha"}
    assert entry.data[const.CONF_AMAZON_COOKIES] == "old"

    done = asyncio.run(flow.async_step_amazon_reauth(AMAZON_LOGIN))
    assert done["reason"] == "reauth_successful"
    # the session only - never the password
    assert entry.data == {
        const.CONF_PROVIDER: const.PROVIDER_AMAZON, const.CONF_AMAZON_COOKIES: "new",
    }
    assert flow.reloads == [entry.entry_id]


def test_amazon_session_is_renewed_with_a_code(monkeypatch):
    entry = _entry(const.PROVIDER_AMAZON, **{const.CONF_AMAZON_COOKIES: "old"})
    flow, _ = _start(entry)
    challenge = types.SimpleNamespace(cookies={})
    _amazon_client(monkeypatch, [challenge], [config_flow.AmazonAuthError("no"), None])
    assert asyncio.run(flow.async_step_amazon_reauth(AMAZON_LOGIN))["step_id"] == "amazon_otp"
    code = {const.CONF_AMAZON_OTP: "123456"}
    assert asyncio.run(flow.async_step_amazon_otp(code))["errors"] == {"base": "amazon_otp"}
    assert asyncio.run(flow.async_step_amazon_otp(code))["reason"] == "reauth_successful"
    assert entry.data[const.CONF_AMAZON_COOKIES] == "new"
    assert flow.reloads == [entry.entry_id]


def test_dhl_and_picnic_still_have_their_own_step(monkeypatch):
    assert _start(_entry(const.PROVIDER_PICNIC))[1]["step_id"] == "picnic_reauth"
    monkeypatch.setattr(config_flow, "build_login", lambda: ("v", "https://login"))
    assert _start(_entry(const.PROVIDER_DHL_ACCOUNT))[1]["step_id"] == "reauth_confirm"


def test_number_list_has_no_sign_in():
    assert _start(_entry(const.PROVIDER_NUMBERS))[1]["reason"] == "reauth_unsupported"


@pytest.mark.parametrize("password", [const.CONF_DPD_PASSWORD, const.CONF_HERMES_PASSWORD])
def test_new_password_does_not_reload_a_second_time(password):
    init = ha_stubs.load_init(PKG)
    old, new = ha_stubs.Entry(data={password: "a"}), ha_stubs.Entry(data={password: "b"})
    assert init._reload_relevant(old) == init._reload_relevant(new)


@pytest.mark.parametrize("name", ["strings.json", "translations/de.json", "translations/en.json"])
def test_every_form_has_its_texts(name):
    steps = json.loads((ha_stubs.PKG_DIR / name).read_text())["config"]["step"]
    for step, fields in {
        "dpd_reauth": {const.CONF_DPD_PASSWORD},
        "hermes_reauth": {const.CONF_HERMES_PASSWORD},
        "amazon_reauth": {const.CONF_AMAZON_USERNAME, const.CONF_AMAZON_PASSWORD},
    }.items():
        assert steps[step]["title"] and steps[step]["description"]
        assert set(steps[step]["data"]) == fields
