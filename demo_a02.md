You can't replay A02 itself, because it was already done in this database: v1 is rejected and v2 is ready to print. The app would also refuse to take the same v2 file again. So you'll run the same story on a new artwork called **A02-DEMO**, using the same two images. Your existing data stays as it is.

This will also be the **first time the Gemini second reader runs for real**, because your key is now set.

**Before you start**

- Open **http://localhost:8003**. Every login uses the `DEMO_PASSWORD` from your `.env`.
- You'll switch user a lot. Use **Log out** at the top right, then log in as the next person.
- The two images are in `C:\Users\Concept Kart\SANSKRITI\PILGRIM_TEST\Pilgrim_Test\03-pack-artwork-checker\data\artworks\`:
  - `A02_Rosemary_Hair_Growth_Oil.png` (v1, with a mistake)
  - `A02_v2_Rosemary_Hair_Growth_Oil.png` (v2, fixed)

---

### Step 1: Designer uploads v1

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
- In **Automated check**, the AI status should say **ok: gemini-…**. If it says "unavailable", tell me what it says.
- There may also be "check by eye" warnings from the AI. Warnings don't block anything.

There's no Approve button. Instead it says _"You uploaded this version, so someone else has to review it."_

> 🎙 What to say: "The tool found the wrong price in seconds and shows exactly where. The designer can't approve their own work."

### Step 2: Design lead rejects it

Log out, then log in as **design.lead@example.com** and open **A02-DEMO**.

- **Approve is greyed out**, with the hint "first dismiss each error with a reason". You can't approve while an error is open.
- In the comment box, type `MRP must be Rs 449, not Rs 499.`, then click **Reject**.
- Clicking Reject with an empty comment is refused. Try it if you like.

The status is now **rejected**, waiting on the designer. Your comment shows in Approvals and in History.

### Step 3: Designer uploads v2

Log out, then log in as **designer@example.com** and open **A02-DEMO**.

- Click **Upload new version** and choose `A02_v2_Rosemary_Hair_Growth_Oil.png`.
- What changed: `Fixed MRP to Rs 449`
- Click **Upload and check**

**What you should see:** v1 and v2 buttons at the top, so you can switch between versions. v2 should show **no errors**. Approvals start again at step 1.

_Optional:_ upload the same v2 file again. It's refused with "This is the same file as v2".

### Step 4: Five approvals, in order

Log in as each of these in turn, open **A02-DEMO**, and click **Approve**. A comment is optional.

1. **design.lead@example.com**
2. **brand.manager@example.com**
3. **regulatory@example.com**
4. **quality@example.com**
5. **print.vendor@example.com**

_Worth showing:_ when it's the brand manager's turn, log in as **quality@** instead. No approve form appears, because it's not their turn. The server would refuse the request even if someone sent it by hand.

### Step 5: Ready to print, and the proof

After the print vendor approves:

- The status is **ready to print**.
- **Approvals** shows who approved each step and how long each one took.
- **History** lists every event: upload, check, reject, new version, each approval. Each entry has a short seal code on the right.
- **Export check report** downloads the CSV for this version.

Now go back to the **Artworks** list and click **Verify the approval history**. It should say the history is intact and show the number of events.

> 🎙 What to say: "Nothing is ready to print without five human approvals, in order. The history can't be edited, and Verify proves it."

---

When you finish Step 1, tell me what the AI status line says. I'll look up what Gemini actually returned, which settles the "never tested live" item on your to-do list. I can also drive the whole demo in Chrome while you watch, if you'd rather see it once first.
