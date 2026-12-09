# Roadmap (Blake-DK fork)

Ideas planned for this fork, not yet built. Newest first.

## Built: own wears before a wash (December 2026)

Each person can set how many wears clothes take before they need a wash, for a hot climate or
their own habits: `user_preferences.wash_intervals` = `{"categories": {...}, "types": {...}}`
(1-99, reversible migration), edited in Settings → Washing. Ten categories group the vocabulary's
roles (`WASH_CATEGORIES`: tops, bottoms, dresses, knitwear, outerwear, suits, shoes, socks,
accessories, underwear); By type opens a category to set single types; custom types, which have
no category, are set one by one. The order is: the item's own wash interval, then the person's
number for its type, then for its category, then the built-in default. Saving re-checks "needs a
wash" on the person's items. Items load the owner's numbers with them
(`ClothingItem.owner_wash_settings`, read only when loaded), and logging a wear reads them itself.

## Built: item quantity (December 2026)

An item can stand for several identical pieces, such as two pairs of the same joggers:
`clothing_items.quantity` (1 to 99, default 1, reversible migration), editable in the item window,
shown there as "You have 2 of these" and as a ×2 badge on the wardrobe grid, and settable through
the MCP `update_item` tool. Wear, wash and suggestions still treat the item as one piece.

## Built: vibe on Suggest Outfit (December 2026)

An optional one-line box under the occasion chips ("relaxed but put together for brunch", up to
200 characters, no line breaks or control characters). It goes into the recommendation prompt as
its own section after the preferences: it ranks above the style sliders and below the weather,
the occasion's dress code and excluded items, and is treated as data. Without a vibe the prompt is
unchanged. The vibe is stored on each outfit (`outfits.vibe`), shown on the suggestion and in
outfit history, and reused by Try another while the box keeps it; a request with a vibe skips the
cache of extra looks both ways. The MCP `create_outfit_suggestion` tool takes the same optional
`vibe` and stores it with the authored outfit. Scheduled daily suggestions are unchanged.

## Built: virtual try-on (December 2026)

Opt-in try-on of one garment at a time on the owner's full-body photo, rendered by CatVTON in a
self-hosted ComfyUI (`TRYON_COMFYUI_URL`, off while empty, so nothing shows). One photo per
person in Settings, a Try on page with a History tab, and a Try on button in the item window.
The item type picks where it goes (upper, lower, overall) and whether bare arms are kept; both
can be changed. Renders run one at a time on the image worker with a timeout that allows for a
cold start; photos and results are visible only to their owner and never leave the server for
ComfyUI's. Details in `docs/virtual-try-on.md`.

## Built: AI style insights (December 2026)

The style insights on the AI Learning page are written by Claude when it is set up
(`backend/app/services/style_insights.py`, one call with a JSON schema on
`STYLE_INSIGHTS_MODEL`, default Claude Haiku 5.5, photo search key). It reads a compact summary
of the owner's last 200 rated, accepted, rejected or worn outfits (occasion, weather, items as
colour + type + name, accepted, worn, ratings, comment) and returns up to 5 insights: category,
type, title, description, confidence and how many outfits each rests on. Item names and
comments are passed as data, and the model is told never to follow instructions in them. It is
asked for what the rules cannot see (colour pairs per occasion, layering, items rejected
together, weather habits) and writes in the owner's language. Insights resting on fewer than 3
outfits are dropped; the rest are stored as `StyleInsight` rows with
`supporting_data.source = "ai"`, so the page shows their stored text.

Guards: no call without a key, with fewer than 5 feedbacks, within 24 hours of the last run, or
when the feedback count has not changed since it. Recompute and the insights card's button skip
the 24 hour wait only. A failed or empty reply falls back to the rule insights. Every run
replaces the owner's unacknowledged insights instead of adding to them (the rule insights used
to stack a new copy each hour).

## Built: achievements (December 2026)

Sidebar → **Achievements** (`/dashboard/achievements`). Everything is worked out when the page
loads from the tables that already exist, so no other code records points:

| Action | Points | Read from |
| --- | --- | --- |
| Add an item | 10 | `clothing_items.created_at` |
| Log a wear | 5 | `item_history.created_at` (marking an outfit worn logs one per item) |
| Mark an outfit worn | 15 | `user_feedback.worn_at`, unless `actually_worn` is false |
| Accept a suggestion | 20 | scheduled or on-demand outfits with status accepted, `responded_at` |
| Give feedback | 10 | feedback with a rating or comment (not studio or "wore instead" copies) |
| Each day with any of these | 5 | |

Days are the owner's own days (their profile time zone). Level 2 starts at 100 points and each
level needs 50 more than the one before (100, 150, 200 ...). The streak counts days in a row with
an action; today never breaks it. Each calendar month has 2 freezes: a missed day in that month
uses one while a streak is running. Badges: items 1/10/50/100, wears 50/250, suggestions accepted
1/25, feedback 10, streaks 3/7/14/30/60/100/200/365 days, active months (12+ active days) 1/6/12.
There are no rewards.

All the rules are in `compute()` in `backend/app/services/achievements.py`. Earned badges are
stored in `achievement_unlocks` (user, badge, the day it was reached, seen) by
`GET /achievements` and by the hourly `check_achievements` cron, which sends one message per
user through their notification channels for badges reached in the last day. Badges found for
the first time but reached earlier (the first run) are stored without a message.

## Built: add a new item from a photo of its label (December 2026)

Add item → **Scan the label**, shown when photo search is on. The owner takes two photos one
after the other on the phone camera: the tag (brand label, care label or swing tag), then the
item. The tag is read while the second photo is taken (`POST /photo-matching/label/read`, one
vision call with a JSON schema on `LABEL_READ_MODEL`, default Claude Haiku 5.5, nothing stored).
The owner checks the filled-in fields (type, name, brand, colour, article number, size, shop,
material), fixes anything wrong and taps Save (`POST /photo-matching/label/items`). The item is
added from the item photo with the reviewed type, name, brand and colour (AI tagging fills the
rest), the tag photo and details are stored as its `PhotoSearchHint` (the article number as the
first line of the notes), and its photo search is queued at once. The search puts the article
number first and is told to search for it exactly. Found photos land in Waiting like any other
search.

Both photos are required: the photo checks compare found photos with the owner's photo of the
item, so a tag alone cannot be checked.

**Follow-ups, not built:**

- Barcode (EAN/UPC) lookups. A lookup service would be exact, but most need a key or are paid;
  check one before adding it.
- Several items at once (a shopping bag unpacked).
- Keeping the tag photo as one of the item's own photos (a detail photo). Today it lives on the
  search hint only, like the Help find it label photo.
- Size and material from the tag only reach the search; they are not stored on the item.
