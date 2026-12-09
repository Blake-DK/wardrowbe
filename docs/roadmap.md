# Roadmap (Blake-DK fork)

Ideas planned for this fork, not yet built. Newest first.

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
