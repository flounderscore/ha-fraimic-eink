"""Constants for the Fraimic E-Ink Canvas integration."""

from __future__ import annotations

from typing import Any, Final

DOMAIN: Final = "fraimic"

MANUFACTURER: Final = "Fraimic"
MODEL: Final = "E-Ink Canvas"

# Config / options keys
CONF_HOST: Final = "host"
CONF_SCAN_INTERVAL: Final = "scan_interval"
CONF_WIDTH: Final = "width"
CONF_HEIGHT: Final = "height"
CONF_FRAME_MODEL: Final = "frame_model"
CONF_ROTATION: Final = "rotation"
CONF_POWER_MODE: Final = "power_mode"
CONF_AUTO_SLEEP: Final = "auto_sleep_after_upload"
CONF_ARTWORK_CACHE: Final = "artwork_cache"
CONF_ARTWORK_CACHE_MAX_MB: Final = "artwork_cache_max_mb"
CONF_PLAYLIST_PREFETCH: Final = "playlist_prefetch_items"
# Periodic LAN sweep for new frames (discovery.py). Global, so any frame
# turning it off stops it for all.
CONF_NETWORK_SCAN: Final = "network_scan"
DEFAULT_NETWORK_SCAN: Final = True

ARTWORK_CACHE_OFF: Final = "off"
ARTWORK_CACHE_30_DAYS: Final = "30_days"
ARTWORK_CACHE_FOREVER: Final = "forever"
ARTWORK_CACHE_MODES: Final = (
    ARTWORK_CACHE_OFF,
    ARTWORK_CACHE_30_DAYS,
    ARTWORK_CACHE_FOREVER,
)
DEFAULT_ARTWORK_CACHE: Final = ARTWORK_CACHE_30_DAYS
# The size limit applies to the bounded 30-day mode. ``forever`` is explicitly
# unlimited: users selecting it are opting into keeping every source/render.
DEFAULT_ARTWORK_CACHE_MAX_MB: Final = 2048
MIN_ARTWORK_CACHE_MAX_MB: Final = 128
MAX_ARTWORK_CACHE_MAX_MB: Final = 1_000_000
DEFAULT_PLAYLIST_PREFETCH: Final = 3
MAX_PLAYLIST_PREFETCH: Final = 12

POWER_MODE_MINIMUM: Final = "minimum"
POWER_MODE_BALANCED: Final = "balanced"
POWER_MODE_RESPONSIVE: Final = "responsive"
POWER_MODES: Final = (
    POWER_MODE_MINIMUM,
    POWER_MODE_BALANCED,
    POWER_MODE_RESPONSIVE,
)
DEFAULT_POWER_MODE: Final = POWER_MODE_MINIMUM

# How rendered images reach the frame. ``local`` pushes the packed buffer over
# the LAN (the frame must be awake). ``cloud`` uploads a palette PNG to the
# Fraimic account and keeps a per-frame album whose schedule wakes the frame
# from deep sleep for every slot, so keep-awake can stay off.
CONF_DELIVERY_MODE: Final = "delivery_mode"
DELIVERY_LOCAL: Final = "local"
DELIVERY_CLOUD: Final = "cloud"
DELIVERY_HYBRID: Final = "hybrid"
DELIVERY_BACKEND: Final = "backend"
DELIVERY_MODES: Final = (DELIVERY_LOCAL, DELIVERY_CLOUD, DELIVERY_HYBRID, DELIVERY_BACKEND)
DEFAULT_DELIVERY_MODE: Final = DELIVERY_LOCAL
CONF_CLOUD_EMAIL: Final = "cloud_email"
CONF_CLOUD_PASSWORD: Final = "cloud_password"
CONF_CLOUD_DEVICE_ID: Final = "cloud_device_id"
# The frame's wake for an album slot happens at ``anchor + interval`` where
# the anchor is the album's last edit. Home Assistant edits the album once per
# playlist rotation, so the album interval is the playlist interval plus this
# lead: the frame then wakes shortly *after* the next image was uploaded and
# never re-fetches a stale one. Minutes, because the cloud schedule is.
CLOUD_SLOT_LEAD_MINUTES: Final = 3
CLOUD_API_BASE: Final = "https://origin.fraimic.com"
# Supabase project behind app.fraimic.com. The anon key is the public one
# shipped in the web app bundle; it only authorizes the login endpoints.
CLOUD_AUTH_BASE: Final = "https://sclpedxwezoiwzesfdps.supabase.co/auth/v1"
CLOUD_AUTH_ANON_KEY: Final = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9."
    "eyJpc3MiOiJzdXBhYmFzZSIsInJlZiI6InNjbHBlZHh3ZXpvaXd6ZXNmZHBzIiwicm9sZSI6"
    "ImFub24iLCJpYXQiOjE3NTQzMzkzMjYsImV4cCI6MjA2OTkxNTMyNn0."
    "CugvGydkxRhPCM0jMtJea_hdVXA3XOy41PbCAMr4Bjg"
)
DEFAULT_AUTO_SLEEP: Final = False

# Per-frame base rotation (degrees clockwise) applied to every upload, on top of
# any per-call rotate. Lets you correct how the frame is physically mounted.
DEFAULT_ROTATION: Final = 0
ROTATION_OPTIONS: Final = (0, 90, 180, 270)


def rotation_choices(width: int, height: int) -> dict[str, str]:
    """Options-form rotation choices, labelled with the wall orientation.

    Keys are strings because some Home Assistant frontends submit integer
    select values as strings, which an int ``vol.In`` then rejects. Labels name
    the resulting shape since native orientation differs per model (the Large
    is portrait at 0°, the Standard landscape).
    """
    return {
        str(degrees): f"{degrees}° "
        + ("portrait" if (height > width) != (degrees in (90, 270)) else "landscape")
        for degrees in ROTATION_OPTIONS
    }


def viewed_size(entry: Any) -> tuple[int, int]:
    """A config entry's panel width and height as mounted on the wall."""
    width = int(entry.data.get(CONF_WIDTH, DEFAULT_WIDTH))
    height = int(entry.data.get(CONF_HEIGHT, DEFAULT_HEIGHT))
    if entry.options.get(CONF_ROTATION, DEFAULT_ROTATION) in (90, 270):
        return height, width
    return width, height


DEFAULT_HOST: Final = "fraimic.local"
# Balanced/responsive modes use this requested interval as a floor; Minimum
# mode disables periodic polling completely.
DEFAULT_SCAN_INTERVAL: Final = 3600
MIN_SCAN_INTERVAL: Final = 30

# Liveliness check: how the integration notices that a sleeping frame woke up.
# ``icmp`` (default) and ``tcp`` avoid the frame's HTTP handlers; ``http`` is
# the original behaviour (a small request to the frame's API). See
# ``liveliness.py``.
CONF_LIVELINESS_CHECK: Final = "liveliness_check"
CONF_LIVELINESS_INTERVAL: Final = "liveliness_interval"
CONF_LIVELINESS_ONLINE_INTERVAL: Final = "liveliness_online_interval"
LIVELINESS_HTTP: Final = "http"
LIVELINESS_TCP: Final = "tcp"
LIVELINESS_ICMP: Final = "icmp"
LIVELINESS_CHECKS: Final = (LIVELINESS_HTTP, LIVELINESS_TCP, LIVELINESS_ICMP)
DEFAULT_LIVELINESS_CHECK: Final = LIVELINESS_ICMP
# Seconds between background tcp/icmp checks while the frame is offline (fast
# discovery of a wake; not used for ``http``).
DEFAULT_LIVELINESS_INTERVAL: Final = 60
# Seconds between checks while the frame is online (only to notice it went to
# sleep again).
DEFAULT_LIVELINESS_ONLINE_INTERVAL: Final = 300
MIN_LIVELINESS_INTERVAL: Final = 30
LIVELINESS_PROBE_TIMEOUT: Final = 3.0
LIVELINESS_TCP_PORT: Final = 80
# A tcp/icmp check can miss a reply on a busy Wi-Fi link; only mark the frame
# offline after this many misses in a row.
LIVELINESS_MISSES_TO_OFFLINE: Final = 2

# Delivery-time allowances for a panel redraw after image bytes are accepted.
LOCAL_REDRAW_SECONDS: Final = 30
CLOUD_WAKE_WINDOW: Final = 180

# How often a camera "playing" on the frame re-snapshots (seconds). Every
# update is a full ~30 s E-Ink refresh cycle and costs battery, so this is
# opt-in. 0 = snapshot once, no auto-refresh.
CONF_CAMERA_INTERVAL: Final = "camera_refresh_interval"
DEFAULT_CAMERA_INTERVAL: Final = 0
MIN_CAMERA_INTERVAL: Final = 60
DEFAULT_TIMEOUT: Final = 10
# The ESP32 web server is slow on large uploads; give it generous time.
UPLOAD_TIMEOUT: Final = 90

# Display / image format.
#
# Fraimic frames are E Ink Spectra 6 COLOUR panels (not grayscale). Resolution is
# stored per config entry so the different models can be configured:
#   - Standard Canvas (13.3"): 1200x1600 native (3:4). dsackr's working converter
#     used 1600x1200 (same byte count, landscape layout); both frames auto-orient,
#     so the exact layout is confirmed per frame via the real-frame test pattern.
#   - Large Canvas (31.5"): 1440x2560 portrait-native (9:16). Its EL315
#     controller format includes padding, so the wire payload is 2,304,000
#     bytes rather than width*height/2.
# Known model presets, surfaced in the config flow for easy setup.
FRAME_MODELS: Final = {
    "standard": (1600, 1200),  # 13.3" — 960,000-byte buffer
    "large": (1440, 2560),     # 31.5" — 2,304,000-byte padded buffer
}
MODEL_CUSTOM: Final = "custom"

# Marketing material and some firmware report the physical panel dimensions in
# the opposite orientation to this integration's verified render layout.
# Normalize those aliases before storing a config entry.
FRAME_RESOLUTION_ALIASES: Final[dict[tuple[int, int], tuple[int, int]]] = {
    (1200, 1600): FRAME_MODELS["standard"],
    (2560, 1440): FRAME_MODELS["large"],
}


def canonical_frame_resolution(width: int, height: int) -> tuple[int, int]:
    """Return the verified render resolution for a known Fraimic panel."""
    resolution = (width, height)
    return FRAME_RESOLUTION_ALIASES.get(resolution, resolution)


def canonical_frame_settings(
    width: int, height: int, rotation: int
) -> tuple[int, int, int]:
    """Canonicalize panel axes without changing its wall-visible orientation."""
    canonical_width, canonical_height = canonical_frame_resolution(width, height)
    if (canonical_width, canonical_height) == (height, width) and width != height:
        rotation = (rotation + 90) % 360
    return canonical_width, canonical_height, rotation


# Friendly model name by resolution (both Standard orientations map to Standard).
MODEL_NAMES: Final = {
    (1600, 1200): 'Standard Canvas (13.3")',
    (1200, 1600): 'Standard Canvas (13.3")',
    # Keep the old marketing-orientation tuple recognizable while existing
    # entries migrate to the panel's native dimensions.
    (2560, 1440): 'Large Canvas (31.5")',
    (1440, 2560): 'Large Canvas (31.5")',
}

DEFAULT_WIDTH: Final = 1600
DEFAULT_HEIGHT: Final = 1200
# Generous client-side ceiling — the Large Canvas buffer alone is ~2.30 MB, well
# over the small frame's documented 1 MB limit. The frame still validates size.
MAX_BIN_SIZE: Final = 4 * 1024 * 1024
LARGE_FRAME_BIN_SIZE: Final = 2_304_000
LARGE_FRAME_UPLOAD_TIMEOUT: Final = 600
# How long the panel keeps drawing after a LAN upload or refresh is accepted.
# The reply comes once the render task starts; the redraw, ~13 s of panel
# discharge and a ~10 s worker tail follow, plus clear cycles after a long
# sleep. A second upload in that window overwrites the buffer still being
# drawn. Conservative until measured: Standard logged "Render OK" ~35 s after
# download (docs/firmware/standard-model-comparison.md, rendering-and-
# concurrency.md); Large moves 2.4x the data. A faulty render has no firm end.
RENDER_SETTLE_STANDARD: Final = 60
RENDER_SETTLE_LARGE: Final = 90
# /api/image normally replies in ~10 s; much longer means the firmware held
# the reply waiting on a previous render (likely overlap).
SLOW_UPLOAD_REPLY: Final = 25


def frame_bin_size(width: int, height: int) -> int:
    """Return the wire payload size for a canonical frame resolution."""
    if (width, height) == FRAME_MODELS["large"]:
        return LARGE_FRAME_BIN_SIZE
    return width * height // 2


# Source images are always scaled to the frame resolution, so this is just an
# out-of-memory guard, not a resolution limit — generous enough for any photo.
MAX_SOURCE_BYTES: Final = 64 * 1024 * 1024
# Reject absurd source dimensions (decompression bombs) before fully decoding.
MAX_SOURCE_PIXELS: Final = 100_000_000  # 100 MP — far above any real photo

# Spectra 6 palette. The RGB tuples are *calibrated approximations* of what each
# colour actually looks like on the panel (used for quantization matching and
# previews). Spectra 6 colours are far more muted than monitor primaries, so
# matching against pure primaries (255,0,0 etc.) renders badly. Calibrated
# values corroborated by Toon-nooT's converter and the Pimoroni Inky community
# (red #a02020, yellow #f0e050, green #608050, blue #5080b8).
#
# NOTE: tuple position here is the *internal* palette position used throughout
# the dither pipeline and previews — NOT the nibble sent to the frame. Real
# frames (verified on firmware 0.2.21 hardware) use the E Ink standard Spectra 6
# codes, which skip 0x4: 0x0 black, 0x1 white, 0x2 yellow, 0x3 red, 0x5 blue,
# 0x6 green. SPECTRA6_PANEL_INDEX maps position -> panel nibble at pack time.
SPECTRA6_RGB: Final = (
    (0, 0, 0),        # Black
    (255, 255, 255),  # White
    (240, 224, 80),   # Yellow #f0e050
    (160, 32, 32),    # Red    #a02020
    (80, 128, 184),   # Blue   #5080b8
    (96, 128, 80),    # Green  #608050
)
# Panel nibble for each SPECTRA6_RGB position (E Ink standard; 0x4 is unused —
# the panel renders it as white).
SPECTRA6_PANEL_INDEX: Final = (0x0, 0x1, 0x2, 0x3, 0x5, 0x6)
SPECTRA6_LEVELS: Final = len(SPECTRA6_RGB)

# Dither / processing modes.
MODE_AUTO: Final = "auto"  # the integration's best general default
MODE_NONE: Final = "none"  # nearest colour, no dithering
MODE_BAYER: Final = "bayer"  # ordered dithering (fast, good for graphics)
MODE_FLOYD_STEINBERG: Final = "floyd_steinberg"
MODE_ATKINSON: Final = "atkinson"
MODE_OFFICIAL: Final = "official"  # Fraimic's published converter recipe
DITHER_MODES: Final = (
    MODE_AUTO,
    MODE_OFFICIAL,
    MODE_NONE,
    MODE_BAYER,
    MODE_FLOYD_STEINBERG,
    MODE_ATKINSON,
)
# What MODE_AUTO resolves to — the empirically-best general result for photos.
DEFAULT_MODE_RESOLVED: Final = MODE_FLOYD_STEINBERG

# Default pre-processing parameters. Aligned with what real Spectra 6 owners use
# (e.g. Toon-nooT's converter defaults to contrast 1.5 / saturation 1.1): push
# contrast hard and saturation modestly, because the panel has no backlight and a
# small gamut. Images intentionally look over-contrasty/saturated on a monitor.
# 1.0 is a no-op for the enhance factors; sharpen is a 0-100 strength.
DEFAULT_SATURATION: Final = 1.15
DEFAULT_CONTRAST: Final = 1.4
DEFAULT_SHARPEN: Final = 80.0
# Filmic tone-curve (S-curve) strength 0-100: lifts midtone contrast while rolling
# off shadows/highlights so detail survives the panel's limited dynamic range
# (rather than clipping). 0 disables.
DEFAULT_TONE: Final = 25.0
PLAYLIST_TONE_VALUES: Final = {
    "vivid": 50.0,
    "balanced": DEFAULT_TONE,
    "soft": 0.0,
}
# Clip this fraction off each end of the histogram for black/white-point autolevels.
AUTOCONTRAST_CUTOFF: Final = 0.5

# Neutral preservation: the calibrated palette's muted colours sit close to mid
# grey, so without this, near-neutral pixels speckle with red/yellow. We add a
# distance penalty to *chromatic* palette entries proportional to how achromatic
# the source pixel is (OKLab chroma below NEUTRAL_CHROMA_T), so greys dither
# between black/white while saturated regions keep their colour.
NEUTRAL_WEIGHT: Final = 4.0
NEUTRAL_CHROMA_T: Final = 0.06

# Auto mode classification: pick Bayer (ordered) only for clearly flat graphics,
# else Floyd-Steinberg. A graphic has lots of exactly-equal neighbouring pixels
# AND a few colours covering most of the image; photos (even low-colour/foggy
# ones) stay well under both thresholds. Biased toward FS — picking Bayer for a
# photo is the worse mistake. Calibrated on a sample of photos vs a UI mock.
AUTO_FLAT_THRESHOLD: Final = 0.6
AUTO_DOMINANCE_THRESHOLD: Final = 0.7

# Media library. Originals + manifest live under <config>/fraimic_library/;
# rendered .bin/.png pairs are cached per (resolution + conversion params) so a
# playlist/scene can re-send an image without paying the dither cost again.
LIBRARY_DIR: Final = "fraimic_library"
ARTWORK_CACHE_DIR: Final = "fraimic_cache"
LIBRARY_ALBUM_DEFAULT: Final = "Images"
# Longest edge of the JPEG thumbnails served to the panel grid.
LIBRARY_THUMB_SIZE: Final = 480

# Named palette positions for dashboard screens (position in SPECTRA6_RGB).
# Screens render with these exact calibrated RGB values so every flat region
# quantises losslessly to its palette index (mode "none", no dithering noise).
PALETTE_NAMES: Final = {
    "black": 0,
    "white": 1,
    "yellow": 2,
    "red": 3,
    "blue": 4,
    "green": 5,
}

# Dashboard screens: rotation interval bounds (each upload is a full ~30 s
# E-Ink refresh and costs battery, so the floor is deliberately high).
# Stored screens from older releases may legitimately use the old five-minute
# floor. Keep the parser backwards-compatible while the UI applies the safer
# floor to newly created/edited screens.
MIN_SCREEN_INTERVAL: Final = 300
MIN_NEW_SCREEN_INTERVAL: Final = 1800
DEFAULT_SCREEN_INTERVAL: Final = 6 * 3600

# Online image providers ("art frame" mode).
# Keyless: four museums (CC0/public-domain masterpieces), Reframed Gallery,
# Wallhaven's SFW wallpaper catalogue, Wellcome Collection
# (illustration/archive), Wikimedia picture of the day, Bing image of the day
# (unofficial; personal use), NASA APOD and the NASA Image Library
# (DEMO_KEY/keyless tiers suffice for daily use), Lorem Picsum (random demo
# photos). Smithsonian works on DEMO_KEY; a free api.data.gov key raises its
# limit.
PROVIDER_KEYS: Final = (
    "met",
    "aic",
    "cleveland",
    "smk",
    "reframed",
    "wallhaven",
    "smithsonian",  # optional free api.data.gov key (frame options)
    "wellcome",
    "wikimedia",
    "bing",
    "apod",
    "nasa",
    "picsum",
    "unsplash",  # requires a free API key (frame options)
    "pexels",  # requires a free API key (frame options)
)
PROVIDER_SHUFFLE: Final = "shuffle"  # random pick across available providers
MEDIA_SCHEME: Final = "fraimic-online"

# Aggressive e-ink curation: anything with a short edge below this upscales
# visibly soft on the ~150 PPI panel, and a cover fit may trim at most this
# share of the art's width or height (a 4:3 painting on a 16:9 frame loses 25%).
MIN_ART_SHORT_EDGE: Final = 1000
MAX_COVER_CROP: Final = 0.2

# Optional provider API keys (entry options).
CONF_NASA_API_KEY: Final = "nasa_api_key"
CONF_SMITHSONIAN_KEY: Final = "smithsonian_api_key"
CONF_UNSPLASH_KEY: Final = "unsplash_access_key"
CONF_PEXELS_KEY: Final = "pexels_api_key"
CONF_DEFAULT_PROVIDER: Final = "default_provider"

# Services
SERVICE_UPLOAD_IMAGE: Final = "upload_image"
SERVICE_SCHEDULE_SEND: Final = "schedule_send"
SERVICE_CANCEL_SCHEDULED_SEND: Final = "cancel_scheduled_send"
SERVICE_LIST_SCHEDULED_SENDS: Final = "list_scheduled_sends"
SERVICE_UPDATE_ALBUM: Final = "update_album"
SERVICE_SET_AUTO_MODE: Final = "set_auto_mode"
SERVICE_IMPORT_CREATIONS: Final = "import_creations"
SERVICE_CREATE_ART: Final = "create_art"
SERVICE_SEND_SCENE: Final = "send_scene"
ATTR_SCENE_NAME: Final = "name"
SERVICE_RENDER_SCREEN: Final = "render_screen"
SERVICE_SHOW_ONLINE_IMAGE: Final = "show_online_image"

ATTR_SCREEN: Final = "screen"
ATTR_SCREEN_ID: Final = "screen_id"
ATTR_PREVIEW_ONLY: Final = "preview_only"
ATTR_PROVIDER: Final = "provider"
ATTR_QUERY: Final = "query"
ATTR_CAPTION: Final = "caption"

ATTR_CONFIG_ENTRY: Final = "config_entry_id"
ATTR_PATH: Final = "path"
ATTR_URL: Final = "url"
ATTR_IMAGE_ENTITY: Final = "image_entity_id"
ATTR_LIBRARY_IMAGE: Final = "library_image_id"
ATTR_FIT: Final = "fit"
ATTR_ROTATE: Final = "rotate"
ATTR_DITHER: Final = "dither"
ATTR_MODE: Final = "mode"
ATTR_SATURATION: Final = "saturation"
ATTR_CONTRAST: Final = "contrast"
ATTR_SHARPEN: Final = "sharpen"
ATTR_TONE: Final = "tone"

FIT_COVER: Final = "cover"
FIT_CONTAIN: Final = "contain"  # keep aspect, white bars
FIT_CONTAIN_BLACK: Final = "contain_black"  # keep aspect, black bars
FIT_STRETCH: Final = "stretch"
FIT_MODES: Final = (FIT_COVER, FIT_CONTAIN, FIT_CONTAIN_BLACK, FIT_STRETCH)
