"""Config flow for the Paketverfolgung integration."""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import (
    async_create_clientsession,
    async_get_clientsession,
)

from .amazon_api import (
    AmazonApiClient,
    AmazonAuthError,
    AmazonCaptchaError,
    AmazonOtpChallenge,
)
from .amazon_session import export_cookie_store
from .const import (
    CONF_AMAZON_COOKIES,
    CONF_AMAZON_OTP,
    CONF_AMAZON_PASSWORD,
    CONF_AMAZON_USERNAME,
    CONF_CARRIER_OVERRIDES,
    CONF_DIRECTION_OVERRIDES,
    CONF_DEFAULT_POSTCODE,
    CONF_DHL_AUTO_DISCOVERY,
    CONF_DHL_REDIRECT,
    CONF_DHL_SESSION,
    CONF_HERMES_PASSWORD,
    CONF_HERMES_USERNAME,
    CONF_MANUAL_ARCHIVE,
    CONF_NAMES,
    CONF_DPD_PASSWORD,
    CONF_DPD_USERNAME,
    CONF_PICNIC_CODE,
    CONF_PICNIC_COUNTRY,
    CONF_PICNIC_HISTORY_DAYS,
    CONF_PICNIC_PASSWORD,
    CONF_PICNIC_TOKEN,
    CONF_PICNIC_USERNAME,
    CONF_PROVIDER,
    CONF_TRACKING_NUMBERS,
    CONF_UPDATE_INTERVAL,
    DEFAULT_PICNIC_HISTORY_DAYS,
    DEFAULT_UPDATE_INTERVAL_MINUTES,
    DOMAIN,
    MAX_PICNIC_HISTORY_DAYS,
    MIN_UPDATE_INTERVAL_MINUTES,
    PICNIC_COUNTRIES,
    PICNIC_DEFAULT_COUNTRY,
    PICNIC_SESSION_KWARGS,
    PROVIDER_AMAZON,
    PROVIDER_DHL_ACCOUNT,
    PROVIDER_DPD,
    PROVIDER_HERMES,
    PROVIDER_NUMBERS,
    PROVIDER_PICNIC,
)
from .dhl_account import (
    DhlAccountClient,
    DhlAuthError,
    DhlConnectionError,
    account_label,
    build_login,
    extract_code,
)
from .dpd_api import DpdApiClient, DpdApiError, DpdAuthError, DpdCaptchaError
from .hermes_account import HermesAccountClient, HermesAccountError, HermesAuthError
from .picnic_account import (
    PicnicAccountClient,
    PicnicAccountError,
    PicnicAuthError,
    PicnicTwoFactorError,
    PicnicTwoFactorRequired,
)

_LOGGER = logging.getLogger(__name__)


def _clean_tracking_numbers(raw: list[str] | None) -> list[str]:
    if not raw:
        return []
    seen: list[str] = []
    for value in raw:
        cleaned = value.strip()
        if cleaned and cleaned not in seen:
            seen.append(cleaned)
    return seen


def _tracking_numbers_schema(
    default: list[str], postcode: str | None = None
) -> vol.Schema:
    return vol.Schema(
        {
            vol.Optional(
                CONF_TRACKING_NUMBERS, default=default
            ): selector.TextSelector(selector.TextSelectorConfig(multiple=True)),
            vol.Optional(
                CONF_DEFAULT_POSTCODE, default=postcode or ""
            ): selector.TextSelector(),
        }
    )


def _update_interval_schema(default: int) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_UPDATE_INTERVAL, default=default): vol.All(
                vol.Coerce(int), vol.Range(min=MIN_UPDATE_INTERVAL_MINUTES)
            ),
        }
    )


_DPD_LOGIN_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_DPD_USERNAME): str,
        vol.Required(CONF_DPD_PASSWORD): selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
        ),
    }
)


def _password_schema(key: str) -> vol.Schema:
    """Signing in again: the account is fixed, only the password is asked."""
    return vol.Schema(
        {
            vol.Required(key): selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
            )
        }
    )


_HERMES_LOGIN_SCHEMA = vol.Schema(
    {
        # myhermes.de logs in with a "Benutzername" that is not necessarily the
        # e-mail address, so this must be free text, not an e-mail field.
        vol.Required(CONF_HERMES_USERNAME): selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.TEXT)
        ),
        vol.Required(CONF_HERMES_PASSWORD): selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
        ),
    }
)

_AMAZON_LOGIN_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_AMAZON_USERNAME): selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.EMAIL)
        ),
        vol.Required(CONF_AMAZON_PASSWORD): selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
        ),
    }
)

_PICNIC_COUNTRY_SELECTOR = selector.SelectSelector(
    selector.SelectSelectorConfig(
        options=list(PICNIC_COUNTRIES),
        mode=selector.SelectSelectorMode.DROPDOWN,
    )
)


def _picnic_login_schema(
    username: str = "", country: str = PICNIC_DEFAULT_COUNTRY
) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_PICNIC_USERNAME, default=username): selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.EMAIL)
            ),
            vol.Required(CONF_PICNIC_PASSWORD): selector.TextSelector(
                selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
            ),
            vol.Required(CONF_PICNIC_COUNTRY, default=country): _PICNIC_COUNTRY_SELECTOR,
        }
    )


_PICNIC_CODE_SCHEMA = vol.Schema(
    {vol.Required(CONF_PICNIC_CODE): selector.TextSelector(selector.TextSelectorConfig())}
)

_AMAZON_OTP_SCHEMA = vol.Schema(
    {vol.Required(CONF_AMAZON_OTP): selector.TextSelector(selector.TextSelectorConfig())}
)


def _dhl_error_key(err: DhlAuthError) -> str:
    return "dhl_connect" if isinstance(err, DhlConnectionError) else "dhl_auth"


class PaketverfolgungConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Paketverfolgung."""

    VERSION = 1

    _verifier: str | None = None
    _reauth_entry: ConfigEntry | None = None
    _picnic_client: PicnicAccountClient | None = None
    _picnic_login: dict[str, str] | None = None

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        if user_input is not None:
            if user_input[CONF_PROVIDER] == PROVIDER_DPD:
                return await self.async_step_dpd()
            if user_input[CONF_PROVIDER] == PROVIDER_AMAZON:
                return await self.async_step_amazon()
            if user_input[CONF_PROVIDER] == PROVIDER_HERMES:
                return await self.async_step_hermes()
            if user_input[CONF_PROVIDER] == PROVIDER_DHL_ACCOUNT:
                return await self.async_step_dhl_account()
            if user_input[CONF_PROVIDER] == PROVIDER_PICNIC:
                return await self.async_step_picnic()
            return await self.async_step_dhl()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_PROVIDER, default=PROVIDER_NUMBERS
                    ): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=[
                                PROVIDER_NUMBERS,
                                PROVIDER_DHL_ACCOUNT,
                                PROVIDER_DPD,
                                PROVIDER_AMAZON,
                                PROVIDER_HERMES,
                                PROVIDER_PICNIC,
                            ],
                            translation_key="provider",
                        )
                    ),
                }
            ),
        )

    async def async_step_import(self, import_data: dict[str, Any]) -> Any:
        """Create the tracking-number entry from the add_tracking_number action.

        Lets a number be added from the panel although only account entries
        (DHL, DPD, Amazon …) were set up so far.
        """
        await self.async_set_unique_id(PROVIDER_NUMBERS)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title="Sendungsnummern",
            data={
                CONF_PROVIDER: PROVIDER_NUMBERS,
                CONF_TRACKING_NUMBERS: _clean_tracking_numbers(
                    import_data.get(CONF_TRACKING_NUMBERS)
                ),
                CONF_DEFAULT_POSTCODE: "",
            },
        )

    # step_id stays "dhl" for config-entry / translation stability; it's
    # really the carrier-neutral tracking-number list now.
    async def async_step_dhl(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        if user_input is not None:
            await self.async_set_unique_id(PROVIDER_NUMBERS)
            self._abort_if_unique_id_configured()
            numbers = _clean_tracking_numbers(user_input.get(CONF_TRACKING_NUMBERS))
            return self.async_create_entry(
                title="Sendungsnummern",
                data={
                    CONF_PROVIDER: PROVIDER_NUMBERS,
                    CONF_TRACKING_NUMBERS: numbers,
                    CONF_DEFAULT_POSTCODE: (
                        user_input.get(CONF_DEFAULT_POSTCODE) or ""
                    ).strip(),
                },
            )

        return self.async_show_form(
            step_id="dhl",
            data_schema=_tracking_numbers_schema([]),
        )

    async def async_step_dpd(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        errors: dict[str, str] = {}
        if user_input is not None:
            username = user_input[CONF_DPD_USERNAME].strip()
            password = user_input[CONF_DPD_PASSWORD]
            if error := await self._dpd_login_error(username, password):
                errors["base"] = error
            else:
                await self.async_set_unique_id(f"{PROVIDER_DPD}_{username.lower()}")
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"DPD ({username})",
                    data={
                        CONF_PROVIDER: PROVIDER_DPD,
                        CONF_DPD_USERNAME: username,
                        CONF_DPD_PASSWORD: password,
                    },
                )

        return self.async_show_form(
            step_id="dpd", data_schema=_DPD_LOGIN_SCHEMA, errors=errors
        )

    async def _dpd_login_error(self, username: str, password: str) -> str | None:
        """Try the login; returns the error key to show, None if it worked."""
        # Own session = own cookie jar: the account spans three hosts.
        client = DpdApiClient(
            async_create_clientsession(self.hass), username, password
        )
        try:
            await client.login()
        except DpdAuthError as err:
            _LOGGER.debug("DPD login failed: %s", err)
            return "invalid_auth"
        except DpdCaptchaError as err:
            _LOGGER.debug("DPD login needs a CAPTCHA: %s", err)
            return "dpd_captcha"
        except DpdApiError as err:
            _LOGGER.debug("DPD login error: %s", err)
            return "cannot_connect"
        return None

    async def async_step_dpd_reauth(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        """DPD rejected the stored password - ask for the current one."""
        return await self._password_reauth_step(
            "dpd_reauth",
            CONF_DPD_USERNAME,
            CONF_DPD_PASSWORD,
            self._dpd_login_error,
            user_input,
        )

    async def async_step_hermes(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        """Sign in to a myhermes.de account (incoming parcels)."""
        errors: dict[str, str] = {}
        if user_input is not None:
            username = user_input[CONF_HERMES_USERNAME].strip()
            password = user_input[CONF_HERMES_PASSWORD]
            if error := await self._hermes_login_error(username, password):
                errors["base"] = error
            else:
                await self.async_set_unique_id(f"{PROVIDER_HERMES}_{username.lower()}")
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"Hermes ({username})",
                    data={
                        CONF_PROVIDER: PROVIDER_HERMES,
                        CONF_HERMES_USERNAME: username,
                        CONF_HERMES_PASSWORD: password,
                    },
                )

        return self.async_show_form(
            step_id="hermes", data_schema=_HERMES_LOGIN_SCHEMA, errors=errors
        )

    async def _hermes_login_error(self, username: str, password: str) -> str | None:
        """Try the login; returns the error key to show, None if it worked."""
        # Own session = own cookie jar, never the shared one.
        client = HermesAccountClient(async_create_clientsession(self.hass))
        try:
            await client.login(username, password)
            await client.fetch_shipments()
        except HermesAuthError as err:
            _LOGGER.debug("Hermes login failed: %s", err)
            return "hermes_auth"
        except HermesAccountError as err:
            _LOGGER.debug("Hermes login error: %s", err)
            return "hermes_connect"
        return None

    async def async_step_hermes_reauth(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        """Hermes rejected the stored password - ask for the current one."""
        return await self._password_reauth_step(
            "hermes_reauth",
            CONF_HERMES_USERNAME,
            CONF_HERMES_PASSWORD,
            self._hermes_login_error,
            user_input,
        )

    async def _password_reauth_step(
        self,
        step_id: str,
        username_key: str,
        password_key: str,
        login_error: Callable[[str, str], Awaitable[str | None]],
        user_input: dict[str, Any] | None,
    ) -> Any:
        entry = self._reauth_entry
        if entry is None:
            return self.async_abort(reason="reauth_unsupported")
        username = entry.data.get(username_key, "")
        errors: dict[str, str] = {}
        if user_input is not None:
            password = user_input[password_key]
            error = await login_error(username, password)
            if error is None:
                return await self._finish_reauth(entry, {password_key: password})
            errors["base"] = error
        return self.async_show_form(
            step_id=step_id,
            data_schema=_password_schema(password_key),
            errors=errors,
            description_placeholders={"username": username},
        )

    async def _finish_reauth(self, entry: ConfigEntry, updates: dict[str, Any]) -> Any:
        """Store the new sign-in and start the entry again with it.

        What is stored here must be left out of ``_reload_relevant``, or the
        update listener reloads (and signs in) a second time.
        """
        self.hass.config_entries.async_update_entry(
            entry, data={**entry.data, **updates}
        )
        await self.hass.config_entries.async_reload(entry.entry_id)
        return self.async_abort(reason="reauth_successful")

    async def async_step_picnic(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        """Sign in to a Picnic account (grocery deliveries).

        Only the session token is stored, never the password. Accounts with
        two-factor authentication get an SMS code in the next step.
        """
        return await self._picnic_login_step("picnic", user_input)

    async def _picnic_login_step(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> Any:
        errors: dict[str, str] = {}
        entry = self._reauth_entry
        username_default = (
            entry.data.get(CONF_PICNIC_USERNAME, "") if entry is not None else ""
        )
        country_default = (
            entry.data.get(CONF_PICNIC_COUNTRY, PICNIC_DEFAULT_COUNTRY)
            if entry is not None
            else PICNIC_DEFAULT_COUNTRY
        )
        if user_input is not None:
            username = user_input[CONF_PICNIC_USERNAME].strip()
            country = user_input[CONF_PICNIC_COUNTRY]
            client = PicnicAccountClient(
                async_create_clientsession(self.hass, **PICNIC_SESSION_KWARGS),
                country=country,
            )
            self._picnic_login = {"username": username, "country": country}
            try:
                await client.login(username, user_input[CONF_PICNIC_PASSWORD])
            except PicnicTwoFactorRequired:
                try:
                    await client.generate_2fa_code()
                except PicnicTwoFactorError as err:
                    _LOGGER.debug("Picnic 2FA code not sent: %s", err)
                    errors["base"] = "picnic_code_send"
                except PicnicAccountError as err:
                    _LOGGER.debug("Picnic 2FA error: %s", err)
                    errors["base"] = "picnic_connect"
                else:
                    self._picnic_client = client
                    return await self._picnic_code_form(None)
            except PicnicAuthError as err:
                _LOGGER.debug("Picnic login failed: %s", err)
                errors["base"] = "picnic_auth"
            except PicnicAccountError as err:
                _LOGGER.debug("Picnic login error: %s", err)
                errors["base"] = "picnic_connect"
            else:
                return await self._picnic_finish(client)

        return self.async_show_form(
            step_id=step_id,
            data_schema=_picnic_login_schema(username_default, country_default),
            errors=errors,
        )

    async def _picnic_code_form(self, errors: dict[str, str] | None) -> Any:
        return self.async_show_form(
            step_id="picnic_code",
            data_schema=_PICNIC_CODE_SCHEMA,
            errors=errors or {},
        )

    async def async_step_picnic_code(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        """Second factor: the code Picnic sent by SMS."""
        client = self._picnic_client
        if client is None or self._picnic_login is None:
            return await self.async_step_picnic()
        if user_input is None:
            return await self._picnic_code_form(None)
        try:
            await client.verify_2fa_code(user_input[CONF_PICNIC_CODE])
        except PicnicTwoFactorError as err:
            _LOGGER.debug("Picnic 2FA rejected: %s", err)
            return await self._picnic_code_form({"base": "picnic_code"})
        except PicnicAccountError as err:
            _LOGGER.debug("Picnic 2FA error: %s", err)
            return await self._picnic_code_form({"base": "picnic_connect"})
        return await self._picnic_finish(client)

    async def _picnic_finish(self, client: PicnicAccountClient) -> Any:
        """The session works - create the entry (or update it on reauth)."""
        login = self._picnic_login or {}
        username = login.get("username", "")
        country = login.get("country", PICNIC_DEFAULT_COUNTRY)
        try:
            # Make sure the token can actually list deliveries.
            await client.fetch_deliveries()
        except PicnicAuthError:
            return self.async_show_form(
                step_id="picnic",
                data_schema=_picnic_login_schema(username, country),
                errors={"base": "picnic_auth"},
            )
        except PicnicAccountError:
            return self.async_show_form(
                step_id="picnic",
                data_schema=_picnic_login_schema(username, country),
                errors={"base": "picnic_connect"},
            )
        data = {
            CONF_PROVIDER: PROVIDER_PICNIC,
            CONF_PICNIC_USERNAME: username,
            CONF_PICNIC_COUNTRY: country,
            CONF_PICNIC_TOKEN: client.token,
        }
        self._picnic_client = None
        entry = self._reauth_entry
        if entry is not None:
            return await self._finish_reauth(entry, data)
        await self.async_set_unique_id(f"{PROVIDER_PICNIC}_{username.lower()}")
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title=f"Picnic ({username})", data=data)

    async def async_step_picnic_reauth(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        """The Picnic session was rejected - sign in again."""
        return await self._picnic_login_step("picnic_reauth", user_input)

    async def async_step_dhl_account(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        """Sign in to a DHL account (OAuth) - all its shipments are tracked.

        Shows the DHL login URL; after signing in the user copies the
        ``dhllogin://`` address that shows up in the browser console (F12)
        and pastes it back. Its ``code`` is exchanged for a token pair that
        is stored in the entry (no password).
        """
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                session = await self._dhl_sign_in(user_input)
            except DhlAuthError as err:
                _LOGGER.debug("DHL account login failed: %s", err)
                errors["base"] = _dhl_error_key(err)
            else:
                label = account_label(session.get("id_token"))
                await self.async_set_unique_id(
                    f"{PROVIDER_DHL_ACCOUNT}_{label.lower()}"
                    if label
                    else PROVIDER_DHL_ACCOUNT
                )
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=f"DHL ({label})" if label else "DHL-Konto",
                    data={
                        CONF_PROVIDER: PROVIDER_DHL_ACCOUNT,
                        CONF_DHL_SESSION: session,
                    },
                )

        return self._dhl_login_form("dhl_account", errors)

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> Any:
        """The provider rejected the stored sign-in - ask for a new one."""
        entry = self.hass.config_entries.async_get_entry(self.context["entry_id"])
        step = {
            PROVIDER_AMAZON: self.async_step_amazon_reauth,
            PROVIDER_DHL_ACCOUNT: self.async_step_reauth_confirm,
            PROVIDER_DPD: self.async_step_dpd_reauth,
            PROVIDER_HERMES: self.async_step_hermes_reauth,
            PROVIDER_PICNIC: self.async_step_picnic_reauth,
        }.get(entry.data.get(CONF_PROVIDER) if entry is not None else None)
        if step is None:
            return self.async_abort(reason="reauth_unsupported")
        self._reauth_entry = entry
        return await step()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        errors: dict[str, str] = {}
        entry = self._reauth_entry
        if entry is None:
            return self.async_abort(reason="reauth_unsupported")
        if user_input is not None:
            try:
                session = await self._dhl_sign_in(user_input)
            except DhlAuthError as err:
                _LOGGER.debug("DHL re-login failed: %s", err)
                errors["base"] = _dhl_error_key(err)
            else:
                return await self._finish_reauth(entry, {CONF_DHL_SESSION: session})

        return self._dhl_login_form("reauth_confirm", errors)

    async def _dhl_sign_in(self, user_input: dict[str, Any]) -> dict[str, Any]:
        """Redeem the pasted ``dhllogin://`` address for a verified session."""
        code = extract_code(user_input.get(CONF_DHL_REDIRECT) or "")
        client = DhlAccountClient(async_get_clientsession(self.hass))
        session = await client.exchange_code(code, self._verifier or "")
        # Make sure the new session can actually list shipments.
        await client.fetch_shipment_ids(session)
        return session

    def _dhl_login_form(self, step_id: str, errors: dict[str, str]) -> Any:
        self._verifier, login_url = build_login()
        return self.async_show_form(
            step_id=step_id,
            data_schema=vol.Schema(
                {vol.Required(CONF_DHL_REDIRECT): selector.TextSelector()}
            ),
            errors=errors,
            description_placeholders={"login_url": login_url},
        )

    async def async_step_amazon(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        """Authenticate an Amazon.de account. Only the session is persisted."""
        return await self._amazon_login_step("amazon", user_input)

    async def async_step_amazon_reauth(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        """The Amazon session expired - sign in again."""
        return await self._amazon_login_step("amazon_reauth", user_input)

    async def _amazon_login_step(
        self, step_id: str, user_input: dict[str, Any] | None
    ) -> Any:
        errors: dict[str, str] = {}
        if user_input is not None:
            client = AmazonApiClient()
            try:
                result = await client.login(
                    user_input[CONF_AMAZON_USERNAME].strip(),
                    user_input[CONF_AMAZON_PASSWORD],
                )
            except AmazonCaptchaError as err:
                _LOGGER.debug("Amazon captcha/manual login required: %s", err)
                errors["base"] = "amazon_captcha"
            except AmazonAuthError as err:
                _LOGGER.debug("Amazon login failed: %s", err)
                errors["base"] = "amazon_auth"
            else:
                if result.otp is not None:
                    self._amazon_challenge = result.otp
                    return await self.async_step_amazon_otp()
                return await self._amazon_finish(client)
            finally:
                await client.close()

        return self.async_show_form(
            step_id=step_id, data_schema=_AMAZON_LOGIN_SCHEMA, errors=errors
        )

    async def _amazon_finish(self, client: AmazonApiClient) -> Any:
        """Signed in - create the entry (or renew its session on reauth)."""
        cookies = export_cookie_store(client)
        if self._reauth_entry is not None:
            return await self._finish_reauth(
                self._reauth_entry, {CONF_AMAZON_COOKIES: cookies}
            )
        await self.async_set_unique_id(PROVIDER_AMAZON)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(
            title="Amazon",
            data={CONF_PROVIDER: PROVIDER_AMAZON, CONF_AMAZON_COOKIES: cookies},
        )

    async def async_step_amazon_otp(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        """Complete an Amazon MFA / SMS verification challenge."""
        challenge: AmazonOtpChallenge | None = getattr(
            self, "_amazon_challenge", None
        )
        if challenge is None:
            return await self.async_step_amazon()

        errors: dict[str, str] = {}
        if user_input is not None:
            client = AmazonApiClient(challenge.cookies)
            try:
                await client.submit_otp(
                    challenge, user_input[CONF_AMAZON_OTP].strip()
                )
            except AmazonCaptchaError as err:
                _LOGGER.debug("Amazon captcha during OTP: %s", err)
                errors["base"] = "amazon_captcha"
            except AmazonAuthError as err:
                _LOGGER.debug("Amazon OTP failed: %s", err)
                errors["base"] = "amazon_otp"
            else:
                return await self._amazon_finish(client)
            finally:
                await client.close()

        return self.async_show_form(
            step_id="amazon_otp", data_schema=_AMAZON_OTP_SCHEMA, errors=errors
        )

    @staticmethod
    @callback
    def async_get_options_flow(entry: ConfigEntry) -> OptionsFlow:
        return PaketverfolgungOptionsFlow(entry)


class PaketverfolgungOptionsFlow(OptionsFlow):
    """Manage per-provider options (tracking numbers / update interval)."""

    def __init__(self, entry: ConfigEntry) -> None:
        self._entry = entry
        self._pending: dict[str, Any] = {}

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        provider = self._entry.data.get(CONF_PROVIDER, PROVIDER_NUMBERS)
        if provider == PROVIDER_DPD:
            return await self.async_step_dpd_options(user_input)
        if provider == PROVIDER_AMAZON:
            return await self.async_step_amazon_options(user_input)
        if provider == PROVIDER_HERMES:
            return await self.async_step_hermes_options(user_input)
        if provider == PROVIDER_DHL_ACCOUNT:
            return await self.async_step_dhl_account_options(user_input)
        if provider == PROVIDER_PICNIC:
            return await self.async_step_picnic_options(user_input)
        return await self.async_step_dhl_options(user_input)

    def _current(self, key, default=None):
        return self._entry.options.get(key, self._entry.data.get(key, default))

    async def async_step_dhl_options(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        if user_input is not None:
            numbers = _clean_tracking_numbers(user_input.get(CONF_TRACKING_NUMBERS))

            # Preserve per-number overrides/labels, dropping any for numbers
            # that were just removed here.
            def _kept(key: str) -> dict:
                return {
                    k: v
                    for k, v in dict(self._entry.options.get(key, {})).items()
                    if k in numbers
                }

            self._pending = {
                # keep what is set elsewhere (notifications, archive switch)
                **self._entry.options,
                CONF_TRACKING_NUMBERS: numbers,
                CONF_CARRIER_OVERRIDES: _kept(CONF_CARRIER_OVERRIDES),
                CONF_NAMES: _kept(CONF_NAMES),
                CONF_DIRECTION_OVERRIDES: _kept(CONF_DIRECTION_OVERRIDES),
                CONF_MANUAL_ARCHIVE: _kept(CONF_MANUAL_ARCHIVE),
                CONF_DEFAULT_POSTCODE: (
                    user_input.get(CONF_DEFAULT_POSTCODE) or ""
                ).strip(),
                CONF_UPDATE_INTERVAL: user_input[CONF_UPDATE_INTERVAL],
                # The DHL connection lives in its own "DHL-Konto" entry now;
                # the old switch is gone, so saving here switches it off.
                CONF_DHL_AUTO_DISCOVERY: False,
            }
            if CONF_DHL_SESSION in self._entry.data:
                # Do not keep an old DHL sign-in from the former switch.
                self.hass.config_entries.async_update_entry(
                    self._entry,
                    data={
                        k: v
                        for k, v in self._entry.data.items()
                        if k != CONF_DHL_SESSION
                    },
                )
            return self.async_create_entry(title="", data=self._pending)

        schema = (
            _tracking_numbers_schema(
                self._current(CONF_TRACKING_NUMBERS, []),
                self._current(CONF_DEFAULT_POSTCODE),
            )
            .extend(
                _update_interval_schema(
                    self._current(
                        CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL_MINUTES
                    )
                ).schema
            )
        )
        return self.async_show_form(step_id="dhl_options", data_schema=schema)

    async def async_step_dpd_options(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        if user_input is not None:
            return self.async_create_entry(
                title="",
                data={
                    # keep per-parcel labels and anything else already set
                    **self._entry.options,
                    CONF_UPDATE_INTERVAL: user_input[CONF_UPDATE_INTERVAL],
                    CONF_DEFAULT_POSTCODE: (
                        user_input.get(CONF_DEFAULT_POSTCODE) or ""
                    ).strip(),
                },
            )

        schema = (
            _update_interval_schema(
                self._current(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL_MINUTES)
            )
            .extend(
                {
                    vol.Optional(
                        CONF_DEFAULT_POSTCODE,
                        default=self._current(CONF_DEFAULT_POSTCODE) or "",
                    ): selector.TextSelector(),
                }
            )
        )
        return self.async_show_form(step_id="dpd_options", data_schema=schema)

    async def async_step_amazon_options(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        """Amazon exposes the refresh interval and the notification toggle."""
        if user_input is not None:
            return self.async_create_entry(
                title="",
                data={
                    **self._entry.options,
                    CONF_UPDATE_INTERVAL: user_input[CONF_UPDATE_INTERVAL],
                },
            )
        return self.async_show_form(
            step_id="amazon_options",
            data_schema=_update_interval_schema(
                self._current(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL_MINUTES)
            ),
        )

    async def async_step_hermes_options(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        """The Hermes account only exposes the refresh interval."""
        if user_input is not None:
            return self.async_create_entry(
                title="",
                data={
                    **self._entry.options,
                    CONF_UPDATE_INTERVAL: user_input[CONF_UPDATE_INTERVAL],
                },
            )
        return self.async_show_form(
            step_id="hermes_options",
            data_schema=_update_interval_schema(
                self._current(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL_MINUTES)
            ),
        )

    async def async_step_dhl_account_options(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        """The DHL account only exposes the refresh interval."""
        if user_input is not None:
            return self.async_create_entry(
                title="",
                data={
                    **self._entry.options,
                    CONF_UPDATE_INTERVAL: user_input[CONF_UPDATE_INTERVAL],
                },
            )
        return self.async_show_form(
            step_id="dhl_account_options",
            data_schema=_update_interval_schema(
                self._current(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL_MINUTES)
            ),
        )

    async def async_step_picnic_options(
        self, user_input: dict[str, Any] | None = None
    ) -> Any:
        """Picnic: refresh interval and how many days of delivered orders to
        keep listed (they are archived 24 h after delivery, as for any parcel)."""
        if user_input is not None:
            return self.async_create_entry(
                title="",
                data={
                    **self._entry.options,
                    CONF_UPDATE_INTERVAL: user_input[CONF_UPDATE_INTERVAL],
                    CONF_PICNIC_HISTORY_DAYS: user_input[CONF_PICNIC_HISTORY_DAYS],
                },
            )
        schema = _update_interval_schema(
            self._current(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL_MINUTES)
        ).extend(
            {
                vol.Required(
                    CONF_PICNIC_HISTORY_DAYS,
                    default=self._current(
                        CONF_PICNIC_HISTORY_DAYS, DEFAULT_PICNIC_HISTORY_DAYS
                    ),
                ): vol.All(
                    vol.Coerce(int), vol.Range(min=0, max=MAX_PICNIC_HISTORY_DAYS)
                ),
            }
        )
        return self.async_show_form(step_id="picnic_options", data_schema=schema)
