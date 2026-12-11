import logging
from functools import lru_cache
from typing import Literal

from pydantic import Field, PostgresDsn, field_validator
from pydantic_core import PydanticUseDefault
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.utils.redis_url import parse_redis_url

logger = logging.getLogger(__name__)

DEFAULT_SECRET_KEY = "change-me-in-production"
FORWARD_AUTH_SECRET_MIN_LENGTH = 32
NO_AUTH_CONFIGURED_MESSAGE = (
    "No authentication method configured. "
    "Set OIDC_ISSUER_URL + OIDC_CLIENT_ID, set FORWARD_AUTH_SECRET, or enable DEBUG mode."
)


# The off-white every photo sits on: behind a removed background, a flattened transparent
# image, and the stand-in photo of an item with none yet.
PHOTO_BACKGROUND = "#E5E2DD"
PHOTO_BACKGROUND_RGB = (0xE5, 0xE2, 0xDD)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        env_ignore_empty=True,
        hide_input_in_errors=True,
    )

    # Application
    app_name: str = "Wardrowbe"
    debug: bool = False
    secret_key: str = Field(default=DEFAULT_SECRET_KEY)
    studio_disabled: bool = False
    mcp_enabled: bool = False
    app_url: str = Field(default="http://localhost:3000")

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"

    @field_validator("log_level", mode="before")
    @classmethod
    def uppercase_log_level(cls, v: object) -> object:
        return v.upper() if isinstance(v, str) else v

    @field_validator("app_url")
    @classmethod
    def strip_app_url_trailing_slash(cls, v: str) -> str:
        return v.rstrip("/")

    # How many reverse proxies in front of the API append to X-Forwarded-For. The client IP that
    # rate limits key on is that many entries from the right, because everything further left is
    # whatever the client sent. 0 ignores the header and uses the socket peer. Counting too few
    # only merges clients into one bucket; counting too many lets a client pick its own key.
    trusted_proxy_count: int = Field(default=0, ge=0)

    # CORS
    cors_origins: list[str] = Field(default=["http://localhost:3000", "http://localhost:8081"])

    # Database
    database_url: PostgresDsn = Field(
        default="postgresql+asyncpg://wardrobe:wardrobe@localhost:5432/wardrobe"
    )
    database_echo: bool = False

    # Redis
    redis_url: str = Field(default="redis://localhost:6379/0")

    @field_validator("redis_url")
    @classmethod
    def validate_redis_url(cls, value: str) -> str:
        value = value.strip()
        parse_redis_url(value)
        return value

    # Authentication - OIDC
    oidc_issuer_url: str | None = Field(default=None)
    oidc_client_id: str | None = Field(default=None)
    oidc_client_secret: str | None = None
    oidc_mobile_client_id: str | None = None
    oidc_ca_bundle: str | None = Field(default=None)

    # Shared secret the authenticating reverse proxy adds as X-Forward-Auth-Secret,
    # so that Remote-* identity headers are only trusted when the proxy sent them.
    forward_auth_secret: str | None = Field(default=None)

    # AI capability switches.
    # ai_internal_enabled is the master switch; ai_vision_enabled / ai_text_enabled
    # inherit it when left unset (None). Defaults preserve current behavior
    # (internal AI on). When a capability is disabled, no AI client is constructed
    # for it and the corresponding work is deferred to an external agent.
    ai_internal_enabled: bool = Field(default=True)
    ai_vision_enabled: bool | None = Field(default=None)
    ai_text_enabled: bool | None = Field(default=None)
    # Unset follows internal AI; true keeps the AI UI for an external agent that
    # authors suggestions and pairings while internal AI is off.
    ai_ui_enabled: bool | None = Field(default=None)

    # AI Service (OpenAI-compatible API - supports Ollama, OpenAI, etc.)
    ai_base_url: str = Field(default="")
    ai_api_key: str | None = Field(default=None)
    ai_vision_model: str = Field(default="gpt-4o")  # comma-separated for model rotation
    ai_text_model: str = Field(default="gpt-4o")  # comma-separated for model rotation
    ai_timeout: int = Field(default=120)
    ai_max_retries: int = Field(default=3)
    ai_max_tokens: int = Field(default=8000)
    ai_reasoning_effort: str | None = Field(default="none")
    # Sampling temperature for text generation (suggestions, pairings). Some
    # providers reject any value but their default (OpenAI reasoning models and
    # some hosted OpenAI-compatible endpoints), so "none" leaves it out. An empty
    # value means unset (env_ignore_empty), so it keeps the default. 0-2 is the
    # widest range OpenAI-compatible APIs accept; anything else fails at startup
    # rather than on every request.
    ai_text_temperature: float | None = Field(default=0.4, ge=0, le=2)
    # Turn an item's photos upright when the vision model says they are sideways
    # or upside down: the main photo after tagging, each extra photo when added.
    # Off by default: local models often guess orientation badly.
    ai_auto_rotate: bool = Field(default=False)
    # Remove the background of every newly analysed photo (after any auto-rotation),
    # with the configured BG_REMOVAL provider. The original is kept for "restore".
    auto_remove_background: bool = Field(default=False)
    auto_remove_background_color: str = Field(
        default=PHOTO_BACKGROUND, pattern=r"^#[0-9A-Fa-f]{6}$"
    )

    # When tagging rates an item's main photo as poor, ask Claude (Anthropic API, with
    # its web search and web fetch tools) to find the same product's photos online and
    # offer the best match to the owner. Inert unless enabled AND a key is set.
    photo_search_enabled: bool = Field(default=False)
    anthropic_api_key: str | None = Field(default=None)
    photo_search_model: str = Field(default="claude-opus-5-5")
    photo_search_max_searches: int = Field(default=3, ge=1, le=10)
    photo_search_max_fetches: int = Field(default=3, ge=1, le=10)
    # True searches only photos tagging rated poor; false searches every analysed main photo
    # (still once per photo).
    photo_search_only_poor: bool = Field(default=True)
    # True applies found photos straight away (the owner's photo is kept as an extra one);
    # false leaves them for the owner to accept or decline in the item dialog.
    photo_search_auto_apply: bool = Field(default=False)
    # Auto-apply only when the best found photo was matched at least this sure; anything less
    # waits on the Photo matching page for the owner.
    photo_search_auto_apply_min_confidence: float = Field(default=0.9, ge=0.0, le=1.0)
    # The model that checks found photos against the owner's (empty: photo_search_model).
    photo_search_verify_model: str = Field(default="")
    # A cheaper model that looks at each found photo first; only photos it calls a match are
    # checked by the verify model (empty: no screening).
    photo_search_screen_model: str = Field(default="")
    # Effort per step (empty: the model's default).
    photo_search_effort: str = Field(default="", pattern=r"^(|low|medium|high|xhigh|max)$")
    photo_search_verify_effort: str = Field(default="", pattern=r"^(|low|medium|high|xhigh|max)$")
    # Largest page a web fetch returns to the search model, in tokens; product pages are long.
    photo_search_fetch_max_tokens: int = Field(default=10000, ge=1000, le=100000)
    # "cli" runs the search step through the claude-search service (Claude Code on a Claude plan)
    # and falls back to the API when it fails; "api" always uses the API. The checks of found
    # photos stay on the API either way.
    photo_search_backend: str = Field(default="api", pattern=r"^(api|cli)$")
    claude_search_url: str = Field(default="http://claude-search:8100")
    # Model alias or id for the CLI search, e.g. sonnet or opus.
    claude_search_model: str = Field(default="sonnet", pattern=r"^[a-z0-9.\-]{1,40}$")
    # Seconds the CLI search may take before the API takes over; the job allows 540 in all.
    claude_search_timeout: int = Field(default=240, ge=30, le=400)
    # Reads the tag photo in "Scan the label" (one vision call, photo search key).
    label_read_model: str = Field(default="claude-haiku-5-5")
    # Writes the style insights on the AI Learning page from rated and worn outfits (photo
    # search key; without a key the rule insights show).
    style_insights_model: str = Field(default="claude-haiku-5-5")
    # Virtual try-on: a ComfyUI server running the CatVTON workflow on our own GPU. Empty
    # hides try-on everywhere. Photos and results go only to this server, never to Claude.
    tryon_comfyui_url: str = Field(default="")
    # The ComfyUI API workflow; empty uses the one in app/data/catvton_workflow.json.
    tryon_workflow_path: str = Field(default="")
    # One render: about 30 s warm, about 55 s when ComfyUI first loads the models.
    tryon_timeout: int = Field(default=300, ge=30, le=1800)
    # A whole-outfit try-on renders each garment in turn (tryon_timeout each); this caps the
    # whole chain. Four garments take about 2 to 4 minutes once the models are loaded.
    tryon_outfit_timeout: int = Field(default=1800, ge=60, le=7200)
    # The browser-fetch service (headless Chromium), used for a product page the shop refuses
    # to plain requests; empty leaves it off.
    browser_fetch_url: str = Field(default="")

    # "Find me one" on the shopping list searches only these shops (comma-separated domains,
    # e.g. "next.co.uk, uniqlo.com"); empty searches the whole web. Uses the photo search key,
    # model and search limits.
    shop_search_sites: str = Field(default="")
    # Where the owner lives, e.g. "United Arab Emirates": the search prefers that country's
    # store (its own site or country path), its currency and delivery there. Empty: no country.
    shop_search_country: str = Field(default="", max_length=100)

    @property
    def try_on_enabled(self) -> bool:
        return bool(self.tryon_comfyui_url.strip())

    @property
    def photo_search_active(self) -> bool:
        return self.photo_search_enabled and bool(self.anthropic_api_key)

    @property
    def shop_search_domains(self) -> tuple[str, ...]:
        domains = (d.strip().lower() for d in self.shop_search_sites.split(","))
        cleaned = (d.split("://")[-1].removeprefix("www.").rstrip("/") for d in domains)
        return tuple(dict.fromkeys(d for d in cleaned if d))

    @field_validator("ai_text_temperature", mode="before")
    @classmethod
    def normalize_text_temperature(cls, v: str | float | None) -> str | float | None:
        if isinstance(v, str):
            cleaned = v.strip().lower()
            if not cleaned:
                raise PydanticUseDefault()
            if cleaned in ("none", "off", "omit"):
                return None
        return v

    @field_validator("ai_reasoning_effort", mode="before")
    @classmethod
    def normalize_reasoning_effort(cls, v: str | None) -> str | None:
        if v is None:
            return None
        if isinstance(v, str):
            v_clean = v.strip().lower()
            if not v_clean:
                return None
            if v_clean in ("false", "off", "disabled", "0"):
                return "none"
            return v_clean
        return v

    # arq max_jobs for the tagging worker, and deliberately the only AI
    # concurrency bound: excess jobs wait in Redis, where no clock runs. An
    # in-process gate (a semaphore in ai_service.py) must not be reintroduced,
    # because a job parked on it keeps burning _tagging_call_budget and arq's
    # job_timeout, so a slow local model still cascades into timeouts. Default 1
    # because a single local Ollama serves requests serially and N in flight
    # multiplies each request's observed latency by N against AI_TIMEOUT.
    ai_tagging_concurrency: int = Field(default=1, ge=1)
    # Floor matches arq's own max retry_delay_seconds (tagging.py), so a manual
    # retry is never permitted inside a spacing window arq already exhausted.
    ai_retry_cooldown_seconds: int = Field(default=120, ge=0)

    # Weather
    openmeteo_url: str = Field(default="https://api.open-meteo.com/v1")
    # Past weather, for what counts as cold and hot where each person lives.
    openmeteo_archive_url: str = Field(default="https://archive-api.open-meteo.com/v1")
    geocoding_user_agent: str | None = Field(default=None)

    # Notifications - default ntfy channel (used when user has none configured)
    ntfy_server: str | None = None
    ntfy_token: str | None = None
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    smtp_use_tls: bool = True
    smtp_from_name: str = "Wardrowbe"
    smtp_from_email: str | None = None
    # Storage
    storage_path: str = Field(default="/data/wardrobe")
    max_upload_size_mb: int = Field(default=50, ge=1)
    max_bulk_upload_count: int = Field(default=20)
    # Byte size is a poor proxy for decode cost: a 3.8MB JPEG can be 108MP,
    # which needs ~324MB per full-resolution RGB buffer and several exist at
    # once while variants are generated. JPEGs are drafted down before this
    # ceiling is applied, so in practice it only rejects formats Pillow cannot
    # scale during decode (PNG, WebP) and JPEGs still absurd after an 8x draft.
    max_image_megapixels: float = Field(default=50.0, gt=0)

    # Concurrency for the arq:images worker (rotation, background removal).
    # Kept at 1 by default for the same reason as ai_tagging_concurrency: the
    # smallest supported deployment is a Pi, and rembg inference holds a model
    # plus its working buffers per concurrent job.
    image_worker_concurrency: int = Field(default=1, ge=1)
    image_job_timeout: int = Field(default=300, ge=1)

    # How many items one bulk action touches per request. Uploads have always
    # been capped; select_all was not, so a bulk action over a whole wardrobe
    # ran unbounded work in a single request. A select_all larger than this is
    # walked in batches via the response cursor rather than rejected.
    max_bulk_action_count: int = Field(default=200, ge=1)

    # How long a deleted item stays in Recently deleted before the daily purge deletes it for good.
    deleted_item_retention_days: int = Field(default=30, ge=1)

    # Background removal
    bg_removal_provider: str = Field(default="rembg")  # "rembg" or "http"
    bg_removal_model: str = Field(default="u2net")  # rembg model name
    bg_removal_url: str | None = Field(default=None)  # URL for http provider (e.g. withoutbg)
    bg_removal_api_key: str | None = Field(default=None)  # API key for http provider

    @property
    def effective_ai_vision_enabled(self) -> bool:
        """Whether internal vision (auto-tagging) is active.

        vision = ai_internal_enabled AND ai_vision_enabled, where ai_vision_enabled
        inherits the master switch when unset (None).
        """
        if not self.ai_internal_enabled:
            return False
        return True if self.ai_vision_enabled is None else self.ai_vision_enabled

    @property
    def effective_ai_text_enabled(self) -> bool:
        """Whether internal text (suggestions/pairings) is active.

        text = ai_internal_enabled AND ai_text_enabled, where ai_text_enabled
        inherits the master switch when unset (None).
        """
        if not self.ai_internal_enabled:
            return False
        return True if self.ai_text_enabled is None else self.ai_text_enabled

    @property
    def ai_enabled(self) -> bool:
        """True if any internal AI capability is active."""
        return self.effective_ai_vision_enabled or self.effective_ai_text_enabled

    @property
    def effective_ai_ui_enabled(self) -> bool:
        return self.ai_enabled if self.ai_ui_enabled is None else self.ai_ui_enabled

    @property
    def oidc_configured(self) -> bool:
        return bool(self.oidc_issuer_url and self.oidc_client_id)

    @property
    def forward_auth_configured(self) -> bool:
        return bool(self.forward_auth_secret)

    @property
    def dev_mode(self) -> bool:
        return self.debug and not self.oidc_configured and not self.forward_auth_configured

    def validate_security(self) -> str | None:
        if self.secret_key == DEFAULT_SECRET_KEY and not self.dev_mode:
            raise RuntimeError(
                "SECRET_KEY is still the default value. Set a secure SECRET_KEY; the default "
                "is accepted only in DEBUG mode with neither OIDC nor forward-auth configured."
            )

        if bool(self.oidc_issuer_url) != bool(self.oidc_client_id):
            raise RuntimeError(
                "OIDC is partially configured: both OIDC_ISSUER_URL and OIDC_CLIENT_ID must be set together."
            )

        if (
            self.forward_auth_configured
            and len(self.forward_auth_secret) < FORWARD_AUTH_SECRET_MIN_LENGTH
        ):
            raise RuntimeError(
                f"FORWARD_AUTH_SECRET must be at least {FORWARD_AUTH_SECRET_MIN_LENGTH} characters."
            )
        # Proxies trim header whitespace and the frontend can only relay Latin-1 header values,
        # so any other character would make every forward-auth sign-in fail the comparison.
        if self.forward_auth_configured and not all(
            "!" <= char <= "~" for char in self.forward_auth_secret
        ):
            raise RuntimeError(
                "FORWARD_AUTH_SECRET must contain only visible ASCII characters and no spaces."
            )

        if not (self.oidc_configured or self.forward_auth_configured or self.dev_mode):
            return NO_AUTH_CONFIGURED_MESSAGE

        return None

    def get_auth_mode(self) -> str:
        if self.forward_auth_configured:
            return "forward-auth+oidc" if self.oidc_configured else "forward-auth"
        if self.oidc_configured:
            return "oidc"
        if self.dev_mode:
            return "dev"
        return "unknown"

    def app_link(self, path: str = "") -> str:
        return f"{self.app_url}/{path.lstrip('/')}"

    def get_geocoding_user_agent(self) -> str:
        return self.geocoding_user_agent or "Wardrowbe/1.0"


@lru_cache
def get_settings() -> Settings:
    return Settings()
