"""Virtual try-on with CatVTON in ComfyUI.

The flow ComfyUI's API needs: upload the two photos, POST /prompt with the workflow, poll
/history until the result is there, then fetch it from /view. Photos go only to the ComfyUI
server named in TRYON_COMFYUI_URL.
"""

import asyncio
import json
import time
import uuid
from functools import cache
from pathlib import Path

import httpx

from app.config import get_settings
from app.utils.garment_vocabulary import ITEM_ROLE

CATEGORIES = ("upper", "lower", "overall")
ARMS = ("keep", "repaint")
DEFAULT_WORKFLOW = Path(__file__).parent.parent / "data" / "catvton_workflow.json"
# Nodes in the workflow: the person photo, the garment photo, the mask settings, the result,
# the garment cut-out, the colour match and the paste-back (the last three are optional, for
# workflows set with TRYON_WORKFLOW_PATH).
PERSON_NODE, GARMENT_NODE, MASK_NODE, RESULT_NODE = "1", "2", "3", "5"
PREP_NODE, MATCH_NODE, PASTE_NODE = "7", "8", "9"
POLL_SECONDS = 1.0
# The longer side of the garment photos sent; CatVTON renders at 768x1024.
MODEL_PX = 1024
# The person photo is sent larger: only the dressed area is redrawn and pasted back, so the
# rest of the photo (the face above all) keeps this resolution.
PERSON_PX = 2048

# Tops without sleeves leave the arms bare, so they keep the arms in the photo; anything with
# sleeves repaints them.
SLEEVELESS = {"tank-top", "camisole", "vest"}
OVERALL_TYPES = {"overalls", "suit"}


class TryOnError(Exception):
    def __init__(self, code: str, message: str = ""):
        super().__init__(message or code)
        self.code = code


def try_on_defaults(item_type: str | None, subtype: str | None = None) -> tuple[str, str] | None:
    """(category, arms) for an item type, or None when it cannot be tried on (shoes, bags...)."""
    item_type = (item_type or "").lower()
    role = ITEM_ROLE.get(item_type)
    if role == "full_body" or item_type in OVERALL_TYPES:
        # Dresses and jumpsuits leave the arms as they are; a suit has sleeves.
        return ("overall", "repaint" if item_type == "suit" else "keep")
    if role == "bottom":
        return ("lower", "repaint")
    if role in ("base_top", "mid_layer", "outer_layer"):
        sleeveless = item_type in SLEEVELESS or (subtype or "").lower() == "sweater-vest"
        return ("upper", "keep" if sleeveless else "repaint")
    return None


# The order garments go on in a whole-outfit try-on: base layers (top and bottom, or a dress),
# then mid layers, then the outer layer. Within a rank, the outfit's own order.
LAYER_RANK = {"base_top": 0, "bottom": 0, "full_body": 0, "mid_layer": 1, "outer_layer": 2}


# The layers each kind of garment takes when items are tried on together: one top, one bottom,
# one jumper and one jacket. A dress or jumpsuit takes the top and the bottom; a suit takes them
# and the jacket too, since it is drawn as one whole-body garment.
LAYERS_BY_ROLE = {
    "base_top": ("top",),
    "bottom": ("bottom",),
    "full_body": ("top", "bottom"),
    "suit": ("top", "bottom", "outer"),
    "mid_layer": ("mid",),
    "outer_layer": ("outer",),
}


def try_on_layers(item_type: str | None) -> tuple[str, ...]:
    """The layers an item takes in a try-on of several items; empty for shoes, bags and the
    like, which are left out."""
    return LAYERS_BY_ROLE.get(ITEM_ROLE.get((item_type or "").lower(), ""), ())


def is_outer(item_type: str | None) -> bool:
    """Jackets and coats: only the garment itself is pasted onto the photo, so the top worn
    under it stays in sight."""
    return ITEM_ROLE.get((item_type or "").lower()) == "outer_layer"


def outfit_garments(items: list) -> list[tuple[object, str, str]]:
    """(item, category, arms) for each clothing garment of an outfit, in the order they go on.
    Shoes, bags and accessories (anything try_on_defaults cannot place) are left out."""
    ranked = []
    for position, item in enumerate(items):
        found = try_on_defaults(item.type, item.subtype)
        if found is None:
            continue
        rank = LAYER_RANK.get(ITEM_ROLE.get((item.type or "").lower(), ""), 0)
        ranked.append((rank, position, item, *found))
    ranked.sort(key=lambda r: (r[0], r[1]))
    return [(item, category, arms) for _, _, item, category, arms in ranked]


@cache
def _workflow_text(path: str) -> str:
    return Path(path).read_text()


def build_workflow(
    person: str, garment: str, category: str, arms: str, outer: bool = False
) -> dict:
    path = get_settings().tryon_workflow_path or str(DEFAULT_WORKFLOW)
    workflow = json.loads(_workflow_text(path))
    workflow[PERSON_NODE]["inputs"]["image"] = person
    workflow[GARMENT_NODE]["inputs"]["image"] = garment
    workflow[MASK_NODE]["inputs"]["cloth_type"] = category
    workflow[MASK_NODE]["inputs"]["arms"] = arms
    for node in (PREP_NODE, MATCH_NODE):
        if node in workflow:
            workflow[node]["inputs"]["cloth_type"] = category
    if outer and PASTE_NODE in workflow and MATCH_NODE in workflow:
        # The colour match's second output is the rendered garment alone.
        workflow[PASTE_NODE]["inputs"].update(mask=[MATCH_NODE, 1], grow=2, feather=5)
    workflow[RESULT_NODE]["inputs"]["filename_prefix"] = "wardrowbe_tryon"
    return workflow


async def _upload(client: httpx.AsyncClient, name: str, data: bytes) -> str:
    response = await client.post(
        "/upload/image",
        files={"image": (name, data, "image/jpeg")},
        data={"overwrite": "true"},
    )
    response.raise_for_status()
    return response.json()["name"]


async def render(
    person: bytes, garment: bytes, category: str, arms: str, outer: bool = False
) -> tuple[bytes, float]:
    """The rendered photo and how long ComfyUI took, from queueing to the result.

    Raises TryOnError: TRY_ON_TIMED_OUT past TRYON_TIMEOUT, TRY_ON_FAILED for anything else.
    """
    settings = get_settings()
    deadline = time.monotonic() + settings.tryon_timeout
    tag = uuid.uuid4().hex
    try:
        async with httpx.AsyncClient(
            base_url=settings.tryon_comfyui_url.rstrip("/"), timeout=30
        ) as client:
            person_name = await _upload(client, f"wardrowbe_{tag}_person.jpg", person)
            garment_name = await _upload(client, f"wardrowbe_{tag}_garment.jpg", garment)
            started = time.monotonic()
            queued = await client.post(
                "/prompt",
                json={
                    "prompt": build_workflow(person_name, garment_name, category, arms, outer),
                    "client_id": "wardrowbe",
                },
            )
            queued.raise_for_status()
            prompt_id = queued.json()["prompt_id"]
            while True:
                if time.monotonic() > deadline:
                    # Frees the GPU for the next render; the job is failed either way.
                    try:
                        await client.post("/queue", json={"delete": [prompt_id]})
                        await client.post("/interrupt")
                    except httpx.HTTPError:
                        pass
                    raise TryOnError("TRY_ON_TIMED_OUT")
                history = (await client.get(f"/history/{prompt_id}")).json()
                entry = history.get(prompt_id)
                if entry:
                    if entry.get("status", {}).get("status_str") == "error":
                        raise TryOnError("TRY_ON_FAILED", "ComfyUI reported an error")
                    images = entry.get("outputs", {}).get(RESULT_NODE, {}).get("images")
                    if images:
                        break
                await asyncio.sleep(POLL_SECONDS)
            image = images[0]
            result = await client.get(
                "/view",
                params={
                    "filename": image["filename"],
                    "subfolder": image.get("subfolder", ""),
                    "type": image.get("type", "output"),
                },
            )
            result.raise_for_status()
            return result.content, time.monotonic() - started
    except TryOnError:
        raise
    except (httpx.HTTPError, KeyError, ValueError, TypeError) as e:
        raise TryOnError("TRY_ON_FAILED", type(e).__name__) from e
