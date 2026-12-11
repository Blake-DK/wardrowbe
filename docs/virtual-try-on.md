# Virtual try-on

Try-on draws a garment onto a full-body photo of the owner with
[CatVTON](https://huggingface.co/zhengchong/CatVTON) running in ComfyUI on your own GPU. It is
off until `TRYON_COMFYUI_URL` is set; while it is empty the Try on page, its menu entry, the
Settings card and the item window's Try on button are hidden, and the API answers
`503 TRY_ON_DISABLED` (except the two DELETEs, so photos and results can always be removed).

## What people see

- **Settings → Try-on photo**: one full-body photo per person, with tips (whole body in frame,
  even light, plain background, standing upright). Changing it replaces the old files; removing
  it deletes them.
- **Try on** page: the saved photo, a garment from the wardrobe (its photo) or an uploaded
  garment photo, and Generate. The item's type sets where it goes and the arms setting; both
  can be changed before generating:

  | Item type | Where it goes | Arms |
  |---|---|---|
  | Tops, sweaters, jackets, coats, blazers, cardigans | upper | repaint (sleeves) |
  | Tank tops, camisoles, vests, sweater vests | upper | keep |
  | Trousers, jeans, shorts, skirts, leggings | lower | repaint |
  | Dresses, jumpsuits, overalls | overall | keep |
  | Suits | overall | repaint |
  | Shoes, socks, bags, accessories, underwear | not offered | |

- **Several items at once**: pick a look of up to one item per layer (one top, one bottom, one
  sweater or other mid layer, one jacket or coat; a dress takes the top and bottom, a suit the
  top, bottom and jacket) and Generate tries them on together, like a saved look: the top and
  bottom first, then the sweater, then the jacket. Picking a second item for a layer swaps out
  the first; shoes, bags and accessories cannot be added to a look. The API refuses two items on
  one layer with `TRY_ON_SAME_LAYER`. The where-it-goes and arms
  settings are hidden while more than one item is picked. The result card counts the garments
  ("2 of 3") and a notification says when it is ready. These are `outfit_try_ons` rows with no
  outfit and the picked `item_ids` (`POST /try-on-picks`, listed by `GET /try-on-picks`, deleted
  by `DELETE /try-on-picks/{id}`).
- **History** tab: each try-on with its status, where it goes, date and render time; filter by
  where it goes (items tried on together show under All, named by their items); delete.
- **Item window**: a Try on button that opens the page with that item chosen.

## Privacy

Photos and results live under `{user_id}/try-on/` in the image store. Only their owner can open
them: family members are refused by the image route, and the try-on routes are refused while a
family member is acting as someone else. They are sent only to the ComfyUI server in
`TRYON_COMFYUI_URL`, never to Claude or another outside service.

## How it runs

`POST /try-on` stores a `garment_try_ons` row (pending) and queues `generate_try_on` on the image
worker (`arq:images`). The job takes a Redis lock so only one render runs at a time, uploads the
two photos (the person photo at 2048 px, the garment at 1024 px, as JPEG) to ComfyUI, posts the workflow, polls `/history`, fetches the result
from `/view` and stores it with the render time. A person can have one try-on running at a time.
After `TRYON_TIMEOUT` seconds (default 300; a warm render takes about 30 s, a cold start about
55 s) the job cancels the render and records `TRY_ON_TIMED_OUT`.

The workflow is vendored in `backend/app/data/catvton_workflow.json` (API format), and its
custom nodes in `comfyui/` (see below). Each render:

1. `6` cuts the person out of the photo at 3:4, so they fill CatVTON's 768x1024 frame.
2. `3` draws the mask (`cloth_type` upper/lower/overall, `arms` keep/repaint). Body parts come
   from MediaPipe pose, so the mask covers the whole torso, arms or legs, not only the clothes in
   the photo: trousers replace shorts, sleeves cover bare arms.
3. `7` prepares the garment photo. A shop photo of a model wearing it is cut down to the garment
   on the app's photo backdrop, with a top showing under an open jacket painted over. A very dark
   garment is brightened, because CatVTON cannot see its detail and makes up another garment.
4. `4` is CatVTON (50 steps, cfg 2.5, seed 42, `mask_grow` 5).
5. `8` puts a brightened garment's real colour back (Lab mean and spread).
6. `9` pastes only the dressed area back onto the original photo, so the face, hands, feet and
   room are never redrawn. For jackets and coats (outer layers) it pastes the jacket alone, so
   the top under it stays in sight.
7. `5` is the saved result.

`TRYON_WORKFLOW_PATH` can point at another workflow with nodes `1`, `2`, `3` and `5`; nodes `7`,
`8` and `9` are set when present.

A whole-outfit try-on (`generate_outfit_try_on`) runs one such render per garment, each onto the
last result: tops, bottoms and dresses first, then mid layers, then jackets and coats. A
three-piece outfit takes about two minutes on an Intel Arc B580.

## Turning it on

1. Run ComfyUI with the CatVTON wrapper
   ([ComfyUI_CatVTON_Wrapper](https://github.com/chflame163/ComfyUI_CatVTON_Wrapper)) and copy
   `comfyui/wardrowbe_nodes.py` and `comfyui/xpu_automask.py` into its `py/` folder (they need
   `mediapipe` and the `pose_landmarker_heavy.task` model in `models/CatVTON/mediapipe/`). Put it on a Docker network
   that the `backend` and `image-worker` containers also join. It needs about 6 GiB of GPU
   memory and 4 to 5 GiB of RAM while loaded.
2. Set `TRYON_COMFYUI_URL` (for example `http://comfyui:8188`) for `backend` and
   `image-worker`, and restart them.

## Cleaning up pictures

- A look shows only its newest outfit try-on: when one finishes, the look's older try-ons and
  their files are deleted.
- The outfit try-on card has a Delete button (`DELETE /try-on/outfits/{outfit_id}`), refused while
  a try-on is running.
- Every night at 03:50 the worker deletes files under `{user}/try-on/` that no try-on or try-on
  photo names any more and that are over a day old (`services/try_on_files.py`). Deleting a look
  removes its try-on rows in the database, and this sweep removes their files.
