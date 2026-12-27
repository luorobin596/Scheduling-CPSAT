from typing import Protocol
import httpx


class TurnstileVerifier(Protocol):
    def verify(self, token: str) -> bool: ...


class FakeTurnstileVerifier:
    def __init__(self, success=True):
        self.success = success

    def verify(self, token):
        return self.success


class HttpTurnstileVerifier:
    def __init__(self, secret):
        self.secret = secret

    def verify(self, token):
        try:
            response = httpx.post("https://challenges.cloudflare.com/turnstile/v0/siteverify",
                                  data={"secret": self.secret, "response": token}, timeout=5)
            return response.is_success and response.json().get("success") is True
        except (httpx.HTTPError, ValueError):
            return False
