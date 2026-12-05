# Roadmap (Blake-DK fork)

Ideas planned for this fork, not yet built. Newest first.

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
