Cropping screenshots to the picture

Phone screenshots of posts, stories and photos include the app around the picture: status bar, header, buttons, caption, navigation bar. This feature finds those screenshots, proposes a crop to just the picture, lets you check every proposal, and then writes the crops as new files. Your originals are never changed.

The safe flow
Scan the folder (once): photos-toolkit-client scan ~/Pictures/phone
Find: photos-toolkit-client find-screenshots ~/Pictures/phone makes proposals. Nothing is written.
Review: look at them, approve, reject or adjust.
Crop: dry run first, then --yes to write.

Each step is separate on purpose. Nothing is cropped until you approve it AND confirm the write.

Terminal
bash
uv run photos-toolkit-client scan ~/Pictures/phone
uv run photos-toolkit-client find-screenshots ~/Pictures/phone
uv run photos-toolkit-client review                 # one by one, with a before/after picture (recommended)
uv run photos-toolkit-client crop --output-dir ~/Pictures/phone-cropped            # dry run: shows the plan
uv run photos-toolkit-client crop --output-dir ~/Pictures/phone-cropped --yes      # writes the new files

Quick commands without the walk-through:

Command	What it does
proposals	List proposals (--confidence check shows only the unsure ones)
crop-preview ID	Before/after for one proposal (nothing written)
approve --all-sure	Approve every proposal with clear edges
approve ID / approve ID --candidate 2	Approve one, or use alternative number 2
approve ID --box LEFT TOP RIGHT BOTTOM	Approve your own crop box
reject ID, undo ID	Reject, or put back to "proposed"

The number after id changes with every find-screenshots, so always read it from the latest list.

review answers: a approve, r reject, s skip, 2... use alternative N, b type your own box, p open the picture again, q finish, ? help. It ends with a plan and a yes/no question before anything is written.

Browser

uv run photos-toolkit-web, scan the folder, then use the card 4. Crop screenshots: Find, check each before/after (red box = the proposed crop), Approve/Reject/choose an alternative, then tick Dry run, read the plan, press Confirm and answer the pop-up.

Claude

After docs/CLAUDE_SETUP.md, pick the prompt edit_crop_screenshots (folder and output folder), or say: "Find screenshots in ~/Pictures/phone and show me the proposed crops." Claude proposes and shows pictures; it only writes after you approve and confirm.

What it will and will not do
Originals are never modified, moved or deleted. Crops go to a separate folder (--output-dir, or PHOTOS_TOOLKIT_CROPS_DIR, default <data>/crops). Folders inside a scanned folder are refused.
Files are named name-cropped.jpg (then name-cropped (2).jpg). Existing files are never overwritten.
Only sure proposals are approved by approve --all-sure. Check proposals need your eyes.
JPEG is saved at quality 95; PNG and WEBP are lossless; HEIC becomes JPEG.
A crop must remove at least 8% of the screenshot. Portrait phone screenshots only.
If an original changed after the search (size or time differs), it is skipped. Search again.
A photo from a camera (it has camera data) is never treated as a screenshot.
Known limits
A near-white card in a light-mode app is marked check.
Two similar pictures on one screen are marked check; pick the right alternative.
Black side bars are not trimmed.
One very heavy line of text could split a card in two.
The detector was tuned on a few real screenshots plus made-up ones. Always look at "check" items.
Try it safely first

See docs/DEMO.md, part 2: made-up screenshots, no real photos involved.