"""Exceptions raised by the Global Omnium virtual office client."""

from __future__ import annotations


class AguasGoError(Exception):
    """Base class for every error raised by this library."""


class AguasGoConnectionError(AguasGoError):
    """The virtual office could not be reached (network error or timeout)."""


class AguasGoServiceUnavailableError(AguasGoError):
    """The virtual office answered with a server error; retry later."""


class AguasGoBlockedError(AguasGoError):
    """The request was rejected by the site firewall or rate limiting."""


class AguasGoApiError(AguasGoError):
    """The virtual office returned an unexpected or unsuccessful response."""


class AguasGoRequestError(AguasGoApiError):
    """The virtual office rejected a request and returned error messages."""

    def __init__(self, messages: list[str]) -> None:
        """Store the messages returned by the virtual office."""
        self.messages = messages
        super().__init__("; ".join(messages) or "Request rejected by the virtual office")


class AguasGoAuthError(AguasGoError):
    """Base class for authentication problems that need user action."""


class AguasGoInvalidCredentialsError(AguasGoAuthError):
    """The e-mail or password is not valid for the selected site."""


class AguasGoPasswordResetRequiredError(AguasGoAuthError):
    """The site requires the password to be changed (for example, it expired)."""


class AguasGoTermsAcceptanceRequiredError(AguasGoAuthError):
    """The site requires accepting new terms and conditions on the website."""


class AguasGoInvalidOtpError(AguasGoAuthError):
    """The one-time verification code is malformed, wrong or expired."""


class AguasGoVerificationRequiredError(AguasGoAuthError):
    """The app API asked for an e-mailed verification code (not supported yet)."""


class AguasGoContractNotFoundError(AguasGoError):
    """The contract reference does not belong to the account (or does not exist)."""


class AguasGoSessionExpiredError(AguasGoAuthError):
    """The session is missing or expired; a new login (with OTP) is required."""
