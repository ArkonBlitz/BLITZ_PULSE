from __future__ import annotations

import threading
import time

from server.config import AppConfig
from server.logging_setup import get_logger

log = get_logger("match.youtube_api")

_SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"
_VIDEOS_URL = "https://www.googleapis.com/youtube/v3/videos"


class YoutubeApiError(Exception):
    """Raised for any YouTube Data API failure (network, HTTP error, missing key)."""


class YoutubeQuotaExceeded(YoutubeApiError):
    pass


class YoutubeSearchDeferred(YoutubeApiError):
    """The API is in a measured cool-off period after rate limiting."""

    def __init__(self, retry_after_seconds: float):
        self.retry_after_seconds = max(1, int(retry_after_seconds))
        super().__init__(
            f"YouTube API制限中です。約{self.retry_after_seconds}秒後に再試行できます"
        )


class YoutubeApiClient:
    """Thin wrapper around YouTube Data API v3 `search.list` / `videos.list`.

    - Never logs the API key (only query text / status codes).
    - Enforces `youtube.minimum_search_interval_seconds` as a cooldown between the *start* of
      one track's search session and the next (req: quota対策) — call `wait_for_cooldown()`
      once per track before the staged query loop (see matching/youtube_search.py). This does
      NOT delay individual stages within a single track's search: those already run back-to-back
      and are naturally bounded by `youtube.max_search_stages`, so throttling them too would just
      stall the DJ waiting for the right video with no quota benefit.
    - `search.list` is the expensive call; `search()` should be used in stages by the caller
      and stopped as soon as a good-enough candidate is found.
    """

    def __init__(self, config: AppConfig):
        self._config = config
        self._api_key = config.youtube_api_key()
        self._last_search_ts = 0.0
        self._blocked_until = 0.0
        self._rate_limit_failures = 0
        # Searches run on worker threads, one per track being resolved.
        self._cooldown = threading.Lock()
        self._output_errors: dict[str, float] = {}

    def report_output_error(self, video_id: str, code: int) -> None:
        # 5 and 153 can be player/environment problems, not a ban on the film.
        if code in (100, 101, 150) or (code == 0 and video_id.startswith('nico:')):
            now = time.monotonic()
            self._output_errors = {k: v for k, v in self._output_errors.items() if v > now}
            self._output_errors[video_id] = now + 600

    def output_rejected(self, video_id: str) -> bool:
        return self._output_errors.get(video_id, 0) > time.monotonic()

    @property
    def available(self) -> bool:
        return bool(self._api_key)

    @property
    def retry_after_seconds(self) -> int:
        return max(0, int(self._blocked_until - time.monotonic() + 0.999))

    def _register_rate_limit(self, *, quota_exceeded: bool = False) -> int:
        """Stop a 429 from becoming a retry storm.

        The old fixed 30 second spacing still made two loaded decks alternate
        requests forever while Google was refusing them.  Back off the network
        itself: retries may continue to wake up, but they fail locally until the
        window expires and therefore cannot prolong the server-side limit.
        """
        with self._cooldown:
            self._rate_limit_failures += 1
            delay = min(1800, 120 * (2 ** (self._rate_limit_failures - 1)))
            if quota_exceeded:
                delay = 1800
            self._blocked_until = max(self._blocked_until, time.monotonic() + delay)
            return delay

    def _clear_rate_limit(self) -> None:
        with self._cooldown:
            self._blocked_until = 0.0
            self._rate_limit_failures = 0

    def wait_for_cooldown(self) -> None:
        """Hold the caller until this client may search again.

        Serialised, and the slot is claimed before the wait is released. Two
        tracks can be resolved at once — both decks preload, and a History row
        can arrive alongside — and without the lock both read the same "wait
        30s", slept the same 30 seconds, and then fired in the same
        millisecond. Measured: two search.list calls at the same timestamp,
        both answered with 429 rateLimitExceeded, so the cooldown that exists
        to prevent exactly that was achieving nothing under concurrency.
        """
        interval = self._config.youtube.minimum_search_interval_seconds
        with self._cooldown:
            now = time.monotonic()
            if self._blocked_until > now:
                raise YoutubeSearchDeferred(self._blocked_until - now)
            wait = max(0.0, interval - (now - self._last_search_ts))
            if wait > 0:
                log.info("youtube search rate-limited, waiting %.1fs", wait)
                time.sleep(wait)
            # Claimed here, not after the request: the next caller must queue
            # behind this one whether or not the search itself succeeds.
            self._last_search_ts = time.monotonic()

    def search(self, query: str, max_results: int) -> list[dict]:
        if not self._api_key:
            raise YoutubeApiError("YOUTUBE_API_KEY is not set (see README for setup)")

        import requests

        params = {
            "part": "snippet",
            "q": query,
            "type": "video",
            "videoEmbeddable": "true",
            "videoSyndicated": "true",
            "regionCode": self._config.youtube.region_code.upper(),
            "maxResults": max_results,
            "key": self._api_key,
        }
        # The cooldown claims the slot; a caller reaching here without going
        # through it still marks the request so the next one queues behind.
        self._last_search_ts = time.monotonic()
        log.info("search.list query=%r", query)
        try:
            resp = requests.get(_SEARCH_URL, params=params, timeout=10)
        except requests.RequestException as exc:
            raise YoutubeApiError("YouTube 検索の通信に失敗しました") from None

        if resp.status_code == 403:
            reason = _extract_reason(resp)
            if reason in ("quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded"):
                delay = self._register_rate_limit(
                    quota_exceeded=reason in ("quotaExceeded", "dailyLimitExceeded")
                )
                log.warning("YouTube API cool-off started for %ds (%s)", delay, reason)
                raise YoutubeQuotaExceeded(f"YouTube API quota exceeded ({reason})")
            raise YoutubeApiError(f"YouTube API 403: {reason}")
        if resp.status_code == 429:
            # Throttling, not the daily allowance: 429/rateLimitExceeded means
            # too many requests too close together and clears in minutes, while
            # running out of quota comes back as 403/quotaExceeded and lasts
            # until the quota resets. They need different reactions, and a
            # single "error 429" in the log made them look alike.
            delay = self._register_rate_limit()
            log.warning("YouTube API cool-off started for %ds (HTTP 429)", delay)
            raise YoutubeApiError(
                "YouTube API 429: 短時間に投げすぎです（日次上限ではありません）。"
                f"約{delay}秒は通信せず待機します"
            )
        if resp.status_code >= 400:
            raise YoutubeApiError(f"YouTube API error {resp.status_code}: {_extract_reason(resp)}")

        self._clear_rate_limit()
        return resp.json().get("items", [])

    def verify(self, video_ids: list[str]) -> dict[str, dict]:
        """Calls `videos.list` once for up to 50 ids. Returns {video_id: status_info}."""
        if not video_ids or not self._api_key:
            return {}

        import requests

        params = {
            "part": "status,snippet,contentDetails",
            "id": ",".join(video_ids[:50]),
            "key": self._api_key,
        }
        try:
            resp = requests.get(_VIDEOS_URL, params=params, timeout=10)
            resp.raise_for_status()
        except requests.RequestException as exc:
            raise YoutubeApiError("YouTube 再生可否の確認に失敗しました") from None

        result: dict[str, dict] = {}
        for item in resp.json().get("items", []):
            status = item.get("status", {})
            snippet = item.get("snippet", {})
            content_details = item.get("contentDetails", {})
            region = content_details.get("regionRestriction", {})
            result[item["id"]] = {
                "embeddable": status.get("embeddable", False),
                "privacy_status": status.get("privacyStatus"),
                "upload_status": status.get("uploadStatus"),
                "region_code": self._config.youtube.region_code.upper(),
                "blocked_regions": region.get("blocked", []),
                "allowed_regions": region.get("allowed"),
                "age_restricted": content_details.get("contentRating", {}).get("ytRating") == "ytAgeRestricted",
                "channel_id": snippet.get("channelId"),
                "channel_title": snippet.get("channelTitle"),
                "title": snippet.get("title"),
            }
        return result


def _extract_reason(resp) -> str:
    try:
        data = resp.json()
        errors = data.get("error", {}).get("errors", [])
        if errors:
            return errors[0].get("reason", "unknown")
        return data.get("error", {}).get("message", "unknown")
    except Exception:  # noqa: BLE001
        return f"http_{resp.status_code}"


def is_playable(status: dict) -> bool:
    region = status.get("region_code", "JP")
    allowed = status.get("allowed_regions")
    if region in status.get("blocked_regions", []) or (allowed is not None and region not in allowed):
        return False
    if status.get("age_restricted"):
        return False
    if not status.get("embeddable", False):
        return False
    if status.get("privacy_status") not in ("public", "unlisted"):
        return False
    if status.get("upload_status") not in (None, "processed"):
        return False
    return True
