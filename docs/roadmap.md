# Roadmap (Blake-DK fork)

Ideas planned for this fork, not yet built. Newest first.

## Add a new item from a photo of its label

**Why:** most items that photo matching cannot find have no link and little detail. A new item
usually still has its tag on, and the tag carries what the search needs: brand, product name,
style or article number, colour, size, and often a barcode.

**How it would work for the owner:**

1. Add item → **Scan the label**. Take a photo of the tag (and optionally one of the item).
2. The app reads the tag and fills in brand, name, colour, size and the article number. The owner
   checks the fields and fixes anything wrong.
3. The item is saved straight away. If there is no photo of the item, the label photo stands in
   until one is found.
4. A photo search starts at once with the label's details (article number first, which is the
   surest search there is), and the found product photos land in Waiting, or as options to
   choose between, as for any other search.

**What already exists to build on:** the label photo upload and its storage in the Help find it
form (`PhotoSearchHint` label paths), the search that takes brand, shop and product name, the
worker that runs it, and options in Waiting.

**Open questions:**

- Read the barcode (EAN/UPC) as well? A barcode lookup service would be exact, but most need a
  key or are paid; check one before adding it.
- Should the label photo be kept on the item afterwards (as a detail photo) or deleted once read?
- Several labels at once (a shopping bag unpacked) or one item at a time?

**Done when:** a new item with its tag on can be added from one label photo in under a minute
on a phone, and its search runs without the owner typing anything.
