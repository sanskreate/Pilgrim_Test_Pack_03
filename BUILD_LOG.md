# Build log

## The problem

Label artwork goes to print after five teams check it by eye over WhatsApp. Two things go wrong. Someone misses a
detail, such as a missing net quantity, and a printed batch can't be sold. And nobody knows which version is final or
whose turn it is, so each round takes days.

I designed for two people. The **reviewer** needs to know in under a minute what is wrong and where. The **designer**
needs one clear list of what to fix. The tool helps them decide. It never approves anything itself.

## How it works

```
 Browser: plain HTML pages and forms
    |  upload, approve, reject
    v
 FastAPI ---- pages.py fills in the pages
    |         workflow.py: whose turn, who may act
    |                |
    |                v
    |           Postgres: versions and images, decisions, findings,
    |                ^    history chain, and the queue of checks
    |                |
    +--> worker thread (one check at a time)
              1. ocr.py     RapidOCR reads the text exactly as printed, with positions
              2. parse.py   text -> sections, labelled fields, claims
              3. rules.py   fixed rules, each tied to a number in rules.md
              4. vision.py  Gemini, over HTTP: second opinion
              5. opens the review, then notify.py posts to Slack or Discord
```

## Key decisions

**Fixed rules decide. AI gives an opinion.** "Does the MRP match?" has one right answer, so code should give it, the
same way every time, with a rule number. AI is used for the one question code can't answer: does an unlisted claim mean
the same as an approved one? It also reads the name, net quantity and MRP separately, and a disagreement becomes a
"check by eye" warning. AI can't clear an error found by a rule. A banned word such as "cures" is flagged whatever the
AI says. If the AI is down, the check still finishes and unlisted claims are flagged for a person.

**OCR reads the text, not a vision model.** Language models tend to correct typos as they read, and typos are one of the
things we need to find. I compared two OCR engines on the 13 samples:

| | RapidOCR | Tesseract |
|---|---|---|
| Typos on A07 | All three read as printed | All three read as printed |
| Tiny MRP on A11 | Found | Missed completely |
| "(Inclusive of all taxes)" | Read correctly, or one letter off | Often garbled ("incisive ot all taxes") |

**Print size is measured from the ink.** OCR boxes include padding, so the 5px MRP on A11 looked 10px tall. I measure
the height of the letters themselves.

**Plain HTML pages, no JavaScript.** I first built the screens in React. I replaced them with HTML templates that
the server fills in, and ordinary forms for every button, so the whole app is one Python program with no build step. The
cost: a box on the artwork no longer lights up when you hover over its finding. Each box carries a number instead, and the
page reloads itself while a check runs.

**Errors block approval, but a reviewer can overrule one** with a written reason, which goes into the history. Without
that, one false alarm would stop a launch. Warnings never block.

**The history has three protections.** Database triggers refuse edits and deletes. Each entry's hash covers the one
before it, so a changed entry breaks the chain. The hash key is kept outside the database, so someone with only database
access can't rebuild the chain. "Verify the approval history" recomputes all of it, and also compares it with the live
decisions, statuses and stored images.

**A ready version stays ready until its replacement is fully approved.** The brief allows only one at a time but doesn't
say when to switch. Withdrawing it on upload would let a rough draft pull a live pack. A database index enforces the
"only one" rule.

**The queue is a database table, and images are in the database.** Free hosts wipe their disks on restart. This needs no
extra service, and a restart loses nothing. It would need to change at thousands of artworks.

## Cases it handles

From the brief: every rule in `rules.md` sections 1 to 3, reviewers acting out of turn, designers approving their own
work, rejecting without a comment, and a new version restarting approvals.

Ones I added:

- "Marketed by" doesn't count as the manufacturer (A10).
- "Glycerin" is inside "Ethylhexylglycerin", so a simple text search would hide a missing Glycerin.
- The right number with the wrong unit: 200 g for an oil sold in ml (A09).
- "72-hour hydration" looks like an unapproved claim but is the product's listed variant (A08).
- Expiry on or before the manufacturing date, a label with no value after it, and an address with no PIN code.
- Ingredients that aren't in the product master, or are in the wrong order.
- The same file uploaded again as a "new" version.
- Two people acting on one version at once: the second is asked to refresh.
- A version replaced while its check is still running.
- A check that crashes: it retries three times, then shows a retry button.

## Test results

- **12 sample artworks:** match my own check of each image by eye. 9 artworks have problems, 3 are clean.
- **Generated labels:** `eval/` draws labels with one planted error each, plus clean ones. Two runs of 60 labels
  (seeds 7 and 2026, the second never used for tuning) each caught 52 of 52 errors with no false alarms.
- **65 automated tests.** Five of them use the pages the way a browser does: log in, reject, upload v2, five approvals,
  dismiss an error. The workflow tests also pass on Postgres.
- **Checked by eye in Edge** on a desktop and a phone-sized screen.
- **Speed:** about 5 seconds a label on 2 CPUs.

The generated labels copy the sample layout, and the same rules were written with that layout in mind. They show the
rules work. They don't show how it would do on a very different design.

## AI tools I used

- Claude Code (Claude Opus): helped me design the checking approach, and turning a simple OCR pipeline into a web-app,
  tests and documentation. I ran the app and tests myself, and corrected it where it was wrong (see the next section).

## What didn't work, and where I corrected the AI

I built this with Claude Code. These came up along the way:

- **OCR failed on the second image.** RapidOCR remembers its settings between calls, so a "read only" call broke the next
  full one. Every call now passes all its settings.
- **A false alarm on A03.** OCR dropped a space ("MRPRs 549") and the pattern didn't allow for it. "100%guaranteed"
  had the same problem.
- **It ran out of memory at 512 MB and took 31 seconds a check in Docker.** The OCR engine was starting a thread for
  every core on the host. Matching the container's limit cut a check to about 5 seconds, and turning off a memory cache
  halved memory use. It still needs 1 GB.

## What's missing or fragile

- **The AI reader has only been tested against simulated replies so far**, not the live Gemini service.
- **Letters that look alike.** OCR confuses i, l and 1, so the rules treat them as the same. A typo that only swaps those
  letters would be missed.
- **Layout.** It expects front and back side by side, English text, and headings above their sections.
- **PNG, JPG and WebP only.** Real print files are usually PDFs, so that is what I'd add next.
- **Sizes are compared, not measured in mm.** The images carry no physical scale.
- **Wording it doesn't check.** Every sample says "Apply 2-3 drops", even the shampoo. No rule covers it, so it isn't
  flagged, but a real reviewer should ask.
- **Logins are demo accounts.** There is no password reset or user management.
- **Everyone logged in can see every artwork**, including the print vendor.

Next I would add PDF upload, a side-by-side view of two versions, reminders for steps that wait too long, and a test set
of real past artworks.

## Running cost

- **OCR and rules:** no cost per check.
- **Hosting and database:** built to fit free tiers with at least 1 GB of memory.
- **AI:** one request per check, made only when a key is set. Intended for Gemini's free tier.
