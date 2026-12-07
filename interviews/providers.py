from datetime import datetime, timezone as dt_timezone
import secrets

import requests
from django.conf import settings


class VideoProviderError(Exception):
    """Raised when the external video provider API fails or returns an unexpected response."""


class VideoProviderConfigError(VideoProviderError):
    """Raised when required video provider credentials are missing or invalid."""


class DailyVideoProvider:
    """
    Daily.co REST API provider for private human-led interview rooms and
    per-participant short-lived meeting tokens.
    """

    provider_name = "daily"

    def __init__(self, session: requests.Session | None = None):
        self.api_key = getattr(settings, "DAILY_API_KEY", "").strip()
        self.domain = getattr(settings, "DAILY_DOMAIN", "").strip()
        self.base_url = getattr(settings, "DAILY_API_BASE_URL", "https://api.daily.co/v1").rstrip("/")
        self.timeout = 10
        self.session = session or requests.Session()

    def _require_credentials(self):
        if not self.api_key:
            raise VideoProviderConfigError(
                "DAILY_API_KEY is not configured. Configure Daily.co credentials or use a manual HTTPS meeting link."
            )

    def _headers(self) -> dict:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

    def generate_room_name(self, prefix: str = "hl") -> str:
        return f"{prefix}-{secrets.token_hex(8)}"

    def create_private_room(self, *, room_name: str, exp_timestamp: int) -> dict:
        self._require_credentials()
        payload = {
            "name": room_name,
            "privacy": "private",
            "properties": {
                "exp": int(exp_timestamp),
                "enable_screenshare": True,
                "enable_chat": True,
                "enable_knocking": False,
                "eject_at_room_exp": True,
            },
        }
        try:
            resp = self.session.post(
                f"{self.base_url}/rooms",
                json=payload,
                headers=self._headers(),
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise VideoProviderError("Unable to reach Daily.co API.") from exc

        if resp.status_code >= 400:
            raise VideoProviderError(f"Daily.co room creation failed (HTTP {resp.status_code}).")

        data = resp.json()
        url = data.get("url")
        name = data.get("name", room_name)
        if not url and self.domain:
            domain_host = self.domain if "." in self.domain else f"{self.domain}.daily.co"
            url = f"https://{domain_host}/{name}"
        if not url:
            raise VideoProviderError("Daily.co did not return a room URL.")

        return {
            "room_name": name,
            "room_url": url,
            "is_private": data.get("privacy", "private") == "private",
            "expires_at": datetime.fromtimestamp(int(exp_timestamp), tz=dt_timezone.utc),
        }

    def create_participant_token(
        self,
        *,
        room_name: str,
        user_name: str,
        is_owner: bool,
        exp_timestamp: int,
    ) -> str:
        self._require_credentials()
        payload = {
            "properties": {
                "room_name": room_name,
                "exp": int(exp_timestamp),
                "user_name": user_name[:100],
                "is_owner": bool(is_owner),
                "eject_at_token_exp": True,
            }
        }
        try:
            resp = self.session.post(
                f"{self.base_url}/meeting-tokens",
                json=payload,
                headers=self._headers(),
                timeout=self.timeout,
            )
        except requests.RequestException as exc:
            raise VideoProviderError("Unable to reach Daily.co token endpoint.") from exc

        if resp.status_code >= 400:
            raise VideoProviderError(
                f"Daily.co participant token generation failed (HTTP {resp.status_code})."
            )

        token = resp.json().get("token")
        if not token:
            raise VideoProviderError("Daily.co returned an empty meeting token.")
        return token

    def delete_room(self, room_name: str) -> bool:
        if not self.api_key or not room_name:
            return False
        try:
            resp = self.session.delete(
                f"{self.base_url}/rooms/{room_name}",
                headers=self._headers(),
                timeout=self.timeout,
            )
            return resp.status_code in {200, 204, 404}
        except requests.RequestException:
            return False


def get_video_provider():
    """Factory returning the configured video provider."""
    provider_key = getattr(settings, "VIDEO_PROVIDER", "daily").strip().lower()
    if provider_key == "daily":
        return DailyVideoProvider()
    raise VideoProviderConfigError(f"Unsupported VIDEO_PROVIDER: {provider_key}")
