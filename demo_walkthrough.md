# Track 03: Pack Artwork Checker, explained

Notes for studying the project, recording the video and preparing for the interview.

- **Part 1**: what the project is and how it works
- **Part 2**: how to run it
- **Part 3**: the A02 demo, step by step

---

# Part 1: The project

## 1. The problem (use case)

Before a product label is printed, five teams check it: design, brand, regulatory, quality and the print vendor.
Today that happens over WhatsApp and email, which causes three problems:

- **Mistakes reach print.** People check by eye, so a missing MRP or a misspelt ingredient slips through, and a
  whole printed batch has to be thrown away.
- **Nobody knows whose turn it is**, so each round of changes takes days.
- **There's no trusted record** of who approved which version, and nobody knows which file is final.

**Who it's for:**

- **The reviewer**, who wants to know in minutes whether the label is safe to print, and if not, what's wrong and
  where.
- **The designer**, who wants one clear list of fixes.

The brief is in [brief.md](03-pack-artwork-checker/brief.md) and the label rules are in
[data/rules.md](03-pack-artwork-checker/data/rules.md).

## 2. What the app does, in one paragraph

A designer uploads a label image. In the background the app reads every word on it, compares the label with the
correct product details and the rule sheet, and lists each problem with its rule number and a numbered box on the
image. Then the label goes through five human approvals in a fixed order. Every action is written to a history that
can't be quietly changed.

## 3. Architecture

```
 Browser (plain HTML forms, no JavaScript)
        │
        ▼
 FastAPI web app ── pages.py (the pages)  ── views.py (shared actions)
        │                                  ── main.py  (/api JSON + setup)
        │
        ├── workflow.py   whose turn it is, who may do what
        ├── audit.py      tamper-evident history
        ├── auth.py       login, passwords, session cookie
        │
        ▼
 Database (SQLite locally, Postgres when deployed)
   users · products · artworks · versions · checks · findings · decisions · audit_events
        ▲
        │  picks up "queued" checks one at a time
 Background worker (worker.py, a thread inside the same app)
        │
        ▼
 checker/
   ocr.py    → reads the text exactly as printed, with positions (RapidOCR)
   parse.py  → sorts the text into fields: name, MRP, ingredients, claims…
   rules.py  → fixed rules, each tied to a rule number in rules.md
   vision.py → Gemini "second reader" (optional)
```

**Why it's built this way:**

| Decision | Why |
|---|---|
| OCR rather than AI reads the text | AI models tend to quietly fix typos, and typos are one of the things we have to catch |
| Fixed rules make the decisions | They give the same answer every time, can be explained, and each finding cites its rule. The brief requires that |
| Gemini only as a second opinion | It's good at judging meaning ("is this claim the same as an approved one?") but can't be trusted on its own |
| The check runs in the background | OCR takes a few seconds, so the page doesn't freeze. The queue is a database table, so a restart loses nothing |
| Plain HTML forms | Simple enough to explain and change live in the interview |
| Approval rules live on the server | Hiding a button isn't security. The server refuses wrong actions even if someone crafts a request by hand |

## 4. How the check works

All in [worker.py](03-pack-artwork-checker/backend/app/worker.py) and the
[checker/](03-pack-artwork-checker/backend/app/checker/) folder.

1. **Read** ([ocr.py](03-pack-artwork-checker/backend/app/checker/ocr.py)):
   - It finds the blank gap between the front and back panels and reads each side separately.
   - Any line it is less than 95% sure of gets zoomed in and read again.
   - Each line keeps its position on the image, which is how the numbered boxes are drawn later.
2. **Sort** ([parse.py](03-pack-artwork-checker/backend/app/checker/parse.py)):
   - It recognises headings like "INGREDIENTS" and "DIRECTIONS", and fields like "Batch No." and "MRP".
   - It allows small spelling slips, so a misspelt heading is still found and then reported.
   - Whatever is left on the front counts as the product name and claims.
3. **Compare** ([text.py](03-pack-artwork-checker/backend/app/checker/text.py)): letters that OCR often mixes up
   (l/1/i, 0/o) are treated as the same. That way a misread by the OCR isn't reported as a typo on the label.
4. **Apply the rules** ([rules.py](03-pack-artwork-checker/backend/app/checker/rules.py)), checking the label against
   [product_master.csv](03-pack-artwork-checker/data/product_master.csv):

| Rule | What's checked | Example error labels |
|---|---|---|
| 1.1 | Product name and variant | `PRODUCT_NAME_MISMATCH`, `MISSING_PRODUCT_NAME` |
| 1.2 | Net quantity: number and unit | `MISSING_NET_QUANTITY`, `NET_QUANTITY_WRONG_UNIT` |
| 1.3 / 1.4 | MRP matches the master, plus "Inclusive of all taxes" | `MRP_MISMATCH`, `MISSING_TAX_INCLUSIVE_TEXT` |
| 1.5–1.7 | Batch number, manufacturing date, expiry (must be after manufacturing) | `MISSING_BATCH_NUMBER`, `EXPIRY_BEFORE_MFG_DATE` |
| 1.8–1.10 | Manufacturer address with PIN code, licence number, customer care | `MISSING_MANUFACTURER`, `CUSTOMER_CARE_PARTIAL` |
| 1.11 | Every ingredient present, none extra, in the right order | `INGREDIENT_MISSING`, `INGREDIENT_ORDER_WRONG` |
| 2.1 | MRP and net quantity printed at least as large as the ingredients (measured from the height of the ink) | `MRP_TOO_SMALL` |
| 2.2 | Spelling of the name, ingredients and headings | `SPELLING_ERROR` |
| 3.2 / 3.3 | Banned words: cure, treat, 100%, guaranteed, miracle… | `PROHIBITED_MEDICAL_CLAIM`, `PROHIBITED_ABSOLUTE_CLAIM` |
| 3.1 | Claims not on the approved list | `UNAPPROVED_CLAIM`, `CLAIM_REWORDED` |

5. **Second reader, Gemini** ([vision.py](03-pack-artwork-checker/backend/app/checker/vision.py)). This only runs if
   a Gemini key is set. It does two jobs:
   - It reads the name, net quantity and MRP on its own. If its reading differs from what the rules concluded, it
     adds a **"check by eye" warning** (`READERS_DISAGREE`).
   - It judges whether a claim that isn't on the approved list **means the same** as an approved one. If it does,
     the claim drops from an error to a warning, which a person still sees.
   - Banned words are checked first and the AI can't override them. It also can't remove any other rule's error.
   - If Gemini is down, the check still finishes, with the note "AI second reader unavailable".

6. **Severity:**
   - An **error** blocks approval.
   - A **warning** asks a person to look but doesn't block.
   - The CSV report lists errors only.

## 5. Approval workflow

In [workflow.py](03-pack-artwork-checker/backend/app/workflow.py). Each version of an artwork moves through these
states:

```
upload → checking → in_review ─step 1 Design lead
                        │      ─step 2 Brand manager
                        │      ─step 3 Regulatory
                        │      ─step 4 Quality
                        │      ─step 5 Print vendor ──→ ready_to_print
                        │
                        └─ reject (comment required) ──→ rejected → designer uploads v2 → starts again at step 1

 check failed 3 times → check_failed (a "Try again" button)
 a newer version uploaded → older unfinished ones become superseded
```

**The rules the server enforces:**

- Only a designer or the design lead can upload.
- Only the role whose turn it is can approve.
- **Nobody can review their own upload.**
- You can't reject without a comment.
- You can't approve while errors are open, unless the reviewer dismisses each one with a reason. The dismissal is
  recorded.
- Uploading the same file twice is refused.
- **Only one version can be "ready to print".** The database itself enforces this, not just the code.
- If two people click at once, only the first click counts.

## 6. Trustworthy history

In [audit.py](03-pack-artwork-checker/backend/app/audit.py). It has three layers of protection:

1. **The database refuses edits and deletes** on the history and decision tables. Triggers inside the database do
   this.
2. **Each history entry includes a fingerprint (hash) of the entry before it.** If any entry is changed or deleted,
   the chain breaks.
3. **The fingerprint uses a secret key** (`AUDIT_SECRET`) that is kept outside the database. Someone with only
   database access can't rebuild a fake chain.

The **"Verify the approval history"** button rechecks the whole chain. It also checks three more things:

- the decisions table matches the history,
- each stored image is the one that was uploaded,
- nothing is marked ready to print without its approvals.

## 7. Business workflow (the story the demo tells)

1. **Designer** uploads A02 v1 for "Rosemary Hair Growth Oil".
2. A few seconds later the check finds: *MRP on the pack is Rs 499, but the master says Rs 449 (rule 1.3).* There's
   a numbered box on the image.
3. **Design lead** rejects it with the comment "fix the MRP". The designer gets a nudge (in Slack or Discord, if a
   webhook is set up).
4. **Designer** uploads v2, the corrected label. The check is clean.
5. Design lead → brand manager → regulatory → quality → print vendor each approve. The version becomes
   **ready to print**.
6. The history shows who did what, when, and how long each step took. "Verify" says the history is intact.
7. Logging in as the designer and trying to approve is refused, which shows the permissions work.

## 8. What's relevant and what isn't

**Matters for the submission:**

- [backend/app/](03-pack-artwork-checker/backend/app/): all the app code.
- [data/](03-pack-artwork-checker/data/): the rules, the product master and the 13 sample images (given by Pilgrim).
- [output/check_results.csv](03-pack-artwork-checker/output/check_results.csv): **required by the brief.**
  - 9 of the 12 artworks have problems.
  - A01, A08 and A12 are clean.
- [BUILD_LOG.md](03-pack-artwork-checker/BUILD_LOG.md): **required.** Still needs rewriting in my own words.
- [Dockerfile](03-pack-artwork-checker/Dockerfile), [.env.example](03-pack-artwork-checker/.env.example),
  [README.md](03-pack-artwork-checker/README.md)
- [backend/tests/](03-pack-artwork-checker/backend/tests/): shows the work is tested (65 tests pass).
- [backend/eval/](03-pack-artwork-checker/backend/eval/): makes 60 fake labels with planted errors and measures
  accuracy. That's where "52 of 52 caught" comes from.

**Background only, or not part of 03:**

- The JSON API under `/api` in [main.py](03-pack-artwork-checker/backend/app/main.py). Other tools could use it. The
  pages only use it for image and CSV downloads.
- Everything else in the `PILGRIM_TEST` folder: tracks 01, 02, 04 and 05, the `deploy/` scripts, `TRACKS.png`.
- `local.db`, `.venv`, `.pytest_cache`, `__pycache__`: created on this machine and kept out of git.
- `.env`: the secrets. It's set up and ignored by git. Never commit it.

**Small things worth knowing:**

- The README's deploy section links to `../deploy/aws/README.md`. That folder isn't in the `Pilgrim_Test_Pack_03`
  repo, so the link is broken on GitHub.
- The 12 sample artworks in `local.db` were checked before the Gemini key was added, so they say "AI second reader
  off". Upload one artwork to see the AI working. It has never been tested against the real Gemini service yet.

---

# Part 2: How to run it

In PowerShell:

```powershell
# 1. Go to the backend folder
cd "C:\Users\Concept Kart\SANSKRITI\PILGRIM_TEST\Pilgrim_Test\03-pack-artwork-checker\backend"

# 2. Start the app (Ctrl+C stops it)
.\.venv\Scripts\python.exe -m uvicorn app.main:app --port 8003
```

1. Open **http://localhost:8003** in the browser.
2. Log in with one of these. The password for all of them is `DEMO_PASSWORD` in `.env`.

| Email | Role |
|---|---|
| designer@example.com | Uploads artwork |
| design.lead@example.com | Approval step 1 (can also upload) |
| brand.manager@example.com | Approval step 2 |
| regulatory@example.com | Approval step 3 |
| quality@example.com | Approval step 4 |
| print.vendor@example.com | Approval step 5 |

**Other useful commands** (run from the same `backend` folder):

| Command | What it does |
|---|---|
| `.\.venv\Scripts\python.exe -m pytest -q` | Runs the 65 tests (about 1 minute) |
| `.\.venv\Scripts\python.exe -m app.export` | Rechecks A01 to A12 and rewrites `output/check_results.csv`. With the key set, this also uses Gemini |
| `.\.venv\Scripts\python.exe -m eval.run_eval --seed 7` | Measures accuracy on 60 generated labels |

**To start from a clean database:** stop the app, delete `backend\local.db` and the two `local.db-*` files next to
it, then start again. The 12 samples are loaded fresh and checked with Gemini this time. This deletes everything done
in the app so far.

**With Docker** (the same way it runs when deployed): `docker build -t packcheck .` then
`docker run --env-file .env -p 8000:7860 packcheck`. It needs about 1 GB of memory.

---

# Part 3: The A02 demo, step by step

A02 itself was already taken through the full review in the local database: v1 is rejected and v2 is ready to
print. The app also refuses the same file twice. So run the same story on a **new artwork called `A02-DEMO`**, using
the same two images. The existing data stays as it is.

## Before you start

- Open **http://localhost:8003**. Every login uses the `DEMO_PASSWORD` from `.env`.
- You'll switch user a lot. Use **Log out** at the top right, then log in as the next person.
- The two images are in
  `C:\Users\Concept Kart\SANSKRITI\PILGRIM_TEST\Pilgrim_Test\03-pack-artwork-checker\data\artworks\`:
  - `A02_Rosemary_Hair_Growth_Oil.png` (v1, with a mistake)
  - `A02_v2_Rosemary_Hair_Growth_Oil.png` (v2, fixed)

## Step 1: Designer uploads v1

Log in as **designer@example.com**, then click **New artwork**:

- Artwork code: `A02-DEMO`
- Product: **Rosemary Hair Growth Oil**
- Image: `A02_Rosemary_Hair_Growth_Oil.png`
- What changed: `First draft`
- Click **Upload and check**

The page reloads itself while the check runs, which takes a few seconds.

**What you should see:**

- An error, **MRP_MISMATCH**: "MRP on the pack is Rs 499, but the product master says Rs 449. (rule 1.3)".
- A numbered box around the MRP on the image.
- In **Automated check**, the AI status should say **ok: gemini-…**. If it says "unavailable", note what it says.
- There may also be "check by eye" warnings from the AI. Warnings don't block anything.

There's no Approve button. Instead it says *"You uploaded this version, so someone else has to review it."*

> 🎙 What to say: "The tool found the wrong price in seconds and shows exactly where. The designer can't approve their
> own work."

## Step 2: Design lead rejects it

Log out, then log in as **design.lead@example.com** and open **A02-DEMO**.

- **Approve is greyed out**, with the hint "first dismiss each error with a reason". You can't approve while an error
  is open.
- In the comment box, type `MRP must be Rs 449, not Rs 499.`, then click **Reject**.
- Clicking Reject with an empty comment is refused. Try it if you like.

The status is now **rejected**, waiting on the designer. The comment shows in Approvals and in History.

> 🎙 What to say: "A reviewer can't wave an error through. They either reject with a reason, or dismiss the error
> with a reason that goes into the history."

## Step 3: Designer uploads v2

Log out, then log in as **designer@example.com** and open **A02-DEMO**.

- Click **Upload new version** and choose `A02_v2_Rosemary_Hair_Growth_Oil.png`.
- What changed: `Fixed MRP to Rs 449`
- Click **Upload and check**

**What you should see:** v1 and v2 buttons at the top, so you can switch between versions. v2 should show
**no errors**. Approvals start again at step 1.

*Optional:* upload the same v2 file again. It's refused with "This is the same file as v2".

> 🎙 What to say: "Every version is kept. Anyone can see which one is current and what changed."

## Step 4: Five approvals, in order

Log in as each of these in turn, open **A02-DEMO**, and click **Approve**. A comment is optional.

1. **design.lead@example.com**
2. **brand.manager@example.com**
3. **regulatory@example.com**
4. **quality@example.com**
5. **print.vendor@example.com**

*Worth showing:* when it's the brand manager's turn, log in as **quality@** instead. No approve form appears, because
it's not their turn. The server would refuse the request even if someone sent it by hand.

> 🎙 What to say: "The order is fixed. Each person only acts on their turn, and the list shows who it's waiting on."

## Step 5: Ready to print, and the proof

After the print vendor approves:

- The status is **ready to print**.
- **Approvals** shows who approved each step and how long each one took.
- **History** lists every event: upload, check, reject, new version, each approval. Each entry has a short seal code
  on the right.
- **Export check report** downloads the CSV for this version.

Now go back to the **Artworks** list and click **Verify the approval history**. It should say the history is intact
and show the number of events.

> 🎙 What to say: "Nothing is ready to print without five human approvals, in order. The history can't be edited,
> and Verify proves it."

## Demo checklist

- [ ] v1 shows MRP_MISMATCH with a box on the image
- [ ] AI status says "ok" (first live test of the Gemini second reader)
- [ ] The designer can't approve their own upload
- [ ] Approve is blocked while an error is open
- [ ] Reject needs a comment
- [ ] v2 is clean and approvals restart at step 1
- [ ] The same file can't be uploaded twice
- [ ] The wrong role can't approve out of turn
- [ ] All five approvals → ready to print
- [ ] History shows each step and its timing
- [ ] Verify the approval history says it's intact
