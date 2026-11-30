# Long content and small screens

Real data is longer than fixture data: exam titles like *"The Living World &
Biological Classification (Taxonomy, Binomial Nomenclature and the Five Kingdom
System)"*, student names, category names, e-mails. None of them may push a
button out of its card or widen the page on a phone.

## Rules

1. **Grid columns can shrink.** `static/css/style.css` sets `.row > * {
   min-width: 0; }`. Without it a wide child keeps its column wider than the
   viewport and the whole page scrolls sideways.
2. **Use `.list-row` for "text + action" rows** (dashboards, classroom session
   lists, any card list):

   ```html
   <div class="list-row">
     <div class="list-row__main">
       <strong class="d-block list-row__title clamp-2">{{ title }}</strong>
       <span class="small text-muted">meta</span>
     </div>
     <div class="list-row__action"><a class="btn btn-sm …">Open</a></div>
   </div>
   ```

   `.list-row__main` is `flex: 1 1 auto; min-width: 0`, so the text truncates
   instead of shoving the action. Under 576px the action drops to its own row
   and becomes full width.
3. **`.clamp-2`** shows at most two lines of a title and breaks long unbroken
   words (`overflow-wrap: anywhere`).
4. **Never give a flex child a fixed pixel width that exceeds a phone screen**
   (except form controls with `max-width`).
5. **Use `.kv-row` for "label: value" panels** (exam checklist, question
   properties). The value column wraps, and under 576px the label sits above
   the value. Long section names use `.badge-wrap` so a badge can span lines
   instead of running out of the card.

6. **Tables go inside `.table-responsive`** (or `.table-scroll` / `.wide-table`
   in the founder area) so they scroll inside the card.
7. Headers that pair a long title with buttons/badges get `flex-wrap`.

## Guarded by tests

`apps/core/test_long_content_layout.py` renders the student and teacher
dashboards with a 120-character exam title and asserts:

- the row uses `list-row__main` / `list-row__action` / `clamp-2`,
- the returned HTML is tag-balanced (catches a hand-edited template),
- the safety rules are still in `style.css`.

It also renders the main student pages and the public pages and checks that the
markup stays balanced.
