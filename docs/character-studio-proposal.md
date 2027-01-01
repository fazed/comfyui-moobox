# Character Studio: proposal

Design a character inside MooBox LM, without touching a node: describe it, look at drafts, pick one, and get a character sheet that works as a
reference in every workflow. The result is an ordinary character of the [character library](character-library-proposal.md).

Status: built, 2027-01-01, except the guide by the figure of slice 4. Section 11 lists where the Studio differs from this text. The method was tried first with a script; section 2 holds the results.

## 1. In short

- The Characters page gets a button **Design a character**. It opens the Studio: one page with three steps, **Look**, **Drafts** and **Sheet**.
- ComfyUI does the drawing. MooBox LM fills in a built-in workflow and puts it in the queue; the user never sees it. **Open in ComfyUI** shows it to who wants to.
- Drafts are cheap and fast, to try ideas. The sheet is made from the one draft the user picked, so it shows that character and not a new one.
- The sheet is not drawn in one go. Each view is a picture of its own, which can be drawn again alone; MooBox LM puts them together.
- The sheet also documents the build of the body, with a neutral figure seen from the front, the side and the back, and the colours of hair, eyes, skin and clothes.
- **Save** makes a character with its tags, outfit, LoRAs, proportions, colours, sheet, face and full body.
  The nodes Character and Character Image use it; only proportions, colours and the words of the base are new to them.
- Every character gets a **base sheet**: the body without an outfit, **nude** or in a grey base layer, as the user picks per character. "No outfit" in a
  workflow gives the base, with the nudity words when the base is nude, and every outfit sheet starts from the same body. A character without an outfit is
  dressed by the prompt of each workflow.

## 2. What was tried

One clothed fantasy character, on a card with 32 GB, with ComfyUI's own nodes only and no custom node loaded. Drafts came from an Illustrious model, views from
the image edit model Qwen Image Edit 2511 in its int8 version.

| | Drafts | Views, changes, clothes, scenes |
| --- | --- | --- |
| Model | Illustrious-Prefect v8 | Qwen Image Edit 2511, int8 |
| Text encoder and VAE | Those of the checkpoint | Qwen 2.5 VL 7B fp8 scaled, Qwen Image VAE |
| Steps and cfg | 26, 5 | 10 or 20, 3 |
| Sampler and scheduler | euler_ancestral, normal | euler, simple |
| Size | 832 x 1216 | 832 x 1216, scenes 1216 x 832 |

| Step | Result | Time |
| --- | --- | ---: |
| Four drafts, 832 x 1216 | Four usable designs, each with another coat | 18 s with loading |
| A whole sheet in one picture, from tags only (two tries) | Good looking, but another design than the picked draft, its own choice of views, and a wrong or repeated view in both | 8 s for two |
| Side, three-quarter, face, smile, each from the picked draft | Same face, braid, coat, belt and boots; freckles became weaker | 23 s each |
| Back view from the picked draft | The red scarf was gone | 23 s, 59 s with loading |
| Back view again, with the tags of the character in the instruction | The scarf is back; the hem of the coat got a border the draft does not have | 23 s |
| The same with 10 steps instead of 20 | About as good | 12 s |
| Another outfit on the same person | Face and braid kept, clothes as asked | 23 s |
| A new scene with only the finished sheet as reference | The same person, sitting in a tavern | 23 s |

What follows from it:

- **Views need an edit model with the picked draft as reference.** Tags alone give a nice sheet of somebody else.
- **The tags must go along in every instruction.** The front view cannot tell what the back looks like.
- **The user must be able to draw one view again.** Something small is wrong in one view out of a few.
- **A sheet of four views and two faces takes one to two minutes** here, as the front view is the draft itself.

### Proportions and colours

Tried afterwards, with a woman and a man as test characters.

| Step | Result |
| --- | --- |
| The edit model turns the character into a drawing mannequin | Neat and neutral, but a muscular man became a slim mannequin: the proportions are not those of the character |
| A mannequin as second reference, to change the build of a finished draft | Ignored, the draft stayed as it was |
| A figure drawn by a script from measures, front and side | Follows every measure, at once and without the video card. The figure of the trial is rough |
| That figure as depth guide (ControlNet) for a new draft | Shoulder width follows for the man, muscles do not; little effect under the loose sweater of the woman, and it changed the sweater |
| Words for the build in the tags of a new draft | The strongest effect for both |
| Colours counted from the draft by a script | Too dark because of the shadows, a red scarf called brown, eyes not found |
| Colours read from the lighter half of a small spot per item, places chosen by hand | Usable for most; eyes too pale and the gold trim grey |
| "Change only the coat to burgundy and the scarf to mustard yellow" on the draft | Exactly that, everything else kept |
| The extended sheet instead of the clean one as reference, two scenes each | The same person in all four; no mannequin, swatch or text in the pictures. 12 s each at 10 steps, for both sheets |
| The coat replaced by a plain grey t-shirt and leggings, as a character without an outfit | Same face and hair as the draft, and the build is easy to see |
| That picture dressed by a prompt: sweater and jeans, plate armour, a summer dress | The same person three times and nothing left of the grey clothes; the sleeveless dress got long sleeves. 16 to 21 s each |

What follows from it:

- **A character can be made without an outfit and dressed later**, from a picture in plain clothes.
- **MooBox LM draws the figure itself, from numbers.** A model does not keep to measures.
- **The build is chosen before the drafts.** It goes along as tags; afterwards it can hardly be changed.
- **Colours may change afterwards**, and are suggested by the Studio but confirmed by the user.
- **The extended sheet can be used as reference**, as far as four pictures with one edit model show. Slice 0 repeats this.

Not tried:

- how many steps of a measure, such as a cup size, a model can tell apart
- finding a colour in the picture by its colour word, and the back view of the figure
- a complete base sheet of a character without an outfit, and dressing a man
- nude pictures: undressing a draft, a nude turnaround that keeps face, hair and build, full anatomy in every view, and dressing over the nude base;
  which edit models hold nudity without putting the clothes back
- less video memory, photographic styles, other than human bodies, and a full sheet of more than one design
- Anima for the drafts, and Krea 2 as edit model

Slice 0 in section 8 covers these before anything is built on them.

## 3. The Studio

### Step 1: Look

- **Face and hair**, **Body** and **Outfit** as tag chips, the same fields as in the character. Each suggests tags of the whole tag catalog while typing,
  and **Browse tags** starts at the group of the field: hair, appearance, clothing.
- **Proportions**, with a figure beside it that follows every change: see below.
- **Colours**: a swatch for hair, eyes and skin, and for each part of the outfit. Optional here; filled in from the picked draft: see below.
- **Base**: how the body shows without an outfit, **nude** or in a grey base layer. A choice per character: see below.
- A **lock** and a **dice** per field. The dice fills the fields that are not locked with a random choice, for ideas.
- **Description** in sentences, for models that read those.
- **Figure words**, the words that name the figure in the prompt, for example "a girl" or "a tall muscular man"; empty, the words of the chosen figure apply.
- **Style**: the model, its LoRAs, the quality words and the sampler settings, under a name. Made once, **From recipe** or by hand, and used again for every
  character, so all characters of one project look alike. The Studio fills in sensible values for the model family.
- **Start from**: empty, a prompt, an image, a recipe, a LoRA or an existing character. These exist already, apart from the last one.

#### Proportions

Two base figures, **female** and **male**. All measures exist for both; the ones that matter most for the chosen figure stand first, the others under **More**.

| | Female | Male |
| --- | --- | --- |
| First | Bust (cup size), waistline, glutes | Shoulders, chest, arms |
| Then | Hips, shoulders, legs, height in heads | Waist, glutes, legs, height in heads |
| More | Arms, muscle, body fat | Muscle, body fat, hips |

- Each measure is a slider with named steps, such as "narrow, average, wide" or a cup size. **Presets** set all of them: slim, athletic, curvy, heavy, broad.
- The figure is a drawing mannequin in grey: a smooth body with joints, without clothes and without anatomical detail. It shows front, side and back, with a line
  per head length. Bust and glutes show best from the side, shoulders, waist and arms from the front.
- The height in heads starts at 6, and smaller stylised bodies are not part of this plan.
- Every step has words per model family: tags such as `narrow waist`, `wide hips` or `broad shoulders` for models that read tags, a phrase for the others. An average
  measure adds nothing. Where a model knows fewer steps than the slider, as it will with cup sizes, the figure and the sheet still show the exact value, and the page
  says that the drafts only follow it roughly.
- **Follow the figure more closely** uses the figure as depth guide for the drafts. Off by default, for shoulders and height; it needs a ControlNet model.

#### Colours

- There are two groups. **Body** belongs to the character: hair, eyes, skin, and markings, fur or scales when its tags name them. **Outfit** belongs to each outfit,
  one swatch per part. A character without an outfit has only the first group, and no empty swatches for clothes.
- The tags decide which swatches there are, not the picture: `silver hair` gives hair, `red scarf` gives a scarf.
- The colour word says what to look for and the picked draft gives the exact shade, with eyes and skin taken from the face. Without a picture the swatch shows a
  standard shade of the word. Without a colour word the Studio suggests one from the picture.
- A click in the picture takes another colour. What the user set is never replaced.
- **Recolour**, after changing a swatch, lets the edit model change that part and changes the colour word in the tags.

#### The base sheet

Every character has a **base sheet**: the body without an outfit. It is what "No outfit" in a workflow shows, and every outfit that is added later starts
from it, so the face and the build stay the same.

- **Base** is a choice per character: **Nude**, or a **grey base layer**: plain grey, close-fitting and covering, without pattern or accessories, as
  t-shirt and leggings, t-shirt and shorts, or a bodysuit. The layer shows the build, and an edit model replaces it easily. The Studio asks for the choice
  in step 1, and the editor of a character shows and changes it.
- **Nude means nude.** The views show the whole body as the model draws it, nipples and genitals included, for every body. Nothing is covered, smoothed,
  blurred or faded out; the blur settings of the library decide what the page shows, not the pictures. The neutral figure of the proportions stays smooth:
  it is the build diagram, not a picture of the body.
- A character without an outfit is dressed by the prompt of each workflow. Its **Outfit** is set to **None, dress later**, and it holds only what belongs
  to the person: face, hair, body, proportions and body colours. No clothes go into its tags or its palette.
- The base is never stored as an outfit: neither the grey layer nor the nudity is an outfit. The grey layer also stays out of the prompt, and the workflow's
  own prompt says what it needs.
- **The words follow the base setting.** A character whose base is **nude** carries nudity words, `nude` for models that read tags and a phrase for the
  others, made like the words of the proportions when the prompt is made. They go in when the outfit is **No outfit**, the same choice that gives the base
  sheet, so picture and tags stay in step. A character with outfits carries them under "No outfit" only, never beside an outfit.
- The base sheet is drawn from the picked draft or from a picture of the character. When the base is nude, the instruction undresses it, and the tags of
  the character go along, as for every view. A character that has no base sheet yet gets one with **Draw a sheet**.
- **Dress…** takes one sentence or an outfit from the character, and draws the base dressed in it, over the nude body or over the grey clothes. The result
  can be tried only, or saved as an outfit with its tags, colours and sheet.
- In a workflow: the node Character with "No outfit" and Character Image give the base sheet, nude or grey as the character says. With an edit model, the
  instruction says what to put on and that the base is gone, and the Studio shows that sentence to copy. Without a picture, the clothes in the prompt of
  the workflow work already.

### Step 2: Drafts

- **Draw 4** adds four drafts to a board. Nothing disappears: older drafts stay until the user removes them or closes the design.
- On a draft:
  - **More like this**: small variations of this draft.
  - **Change…**: one sentence, such as "shorter hair, no scarf", carried out by the edit model on this draft. The user confirms which tags change with it.
  - **Use its tags**: back to the look this draft was made with.
  - **Pick**: this is the character.
- A draft is always one person, full body, from the front, standing, on a plain background. The Studio adds that itself, because the sheet needs it.

### Step 3: Sheet

- Layouts: **Turnaround** (front, three-quarter, side, back and two faces), **Faces** (six expressions), **Outfit** (front and back of another outfit). Each can
  have two more blocks: **Proportions** (the figure from front, side and back, with the measures) and **Colours** (the swatches with name and hex value).
- The **base sheet** follows the same rules, its views nude or in the grey base layer as the character's **Base** says. An **Outfit** sheet is drawn from
  the base, so it keeps the face and the build.
- Each view is a tile with its state, **Draw again** and a field for what is wrong, such as "the scarf is missing". The sheet follows at once.
- MooBox LM cuts out the figures, brings them to one height and one ground line, and places them on white.
- Two sheets come from the same pictures, without extra drawing time: the **reference sheet** with only the views, and the **design sheet** with proportions and
  colours below them. Character Image gives the reference sheet, as the views are larger in it and nothing else can be copied; the design sheet can be chosen too.
- **Try it**: a scene in one sentence, drawn with the sheet as reference. This shows whether the character holds before it goes into a workflow.
- **Save character** (also without an outfit), or **Save as outfit** of an existing character. Each picture gets its role: sheet, face, full body, other.

### After that

An outfit added later can get its own sheet from the same picked draft: **Draw a sheet** in the editor of a character. A character that has no base sheet
yet gets one the same way, nude or in the grey base layer as its **Base** says. A character that has a picture already can start at step 3, so the library
of today is usable at once.

## 4. How a picture is made

```text
Studio page ── fills in a built-in workflow ──→ POST /api/prompt ──→ the queue of ComfyUI
     ↑                                                                       │
     └──── fetches the picture, uploads it to the design ←── /api/jobs/<id> ─┘
```

- The page talks to ComfyUI's public routes itself, as the canvas does. The pictures come in the temporary folder of ComfyUI, and the page uploads them to the
  design. The manager therefore needs no access to the queue or to the output folder.
- Jobs stand in the normal queue, behind what is already there, and show in the Jobs tab. The Studio cancels only its own jobs.
- When the page is closed, the jobs go on. The design remembers their ids and fetches the pictures when it is opened again, as long as ComfyUI was not restarted.
- The page asks for the state of its own jobs only while it has any and is visible.
- The built-in workflows are JSON files in the pack, in the API format, with core nodes and our own loaders. One per task and family:

| Task | First | Later |
| --- | --- | --- |
| Draft | Illustrious and other SDXL models, Anima | Krea 2 |
| View, change, outfit, undress, try it | Qwen Image Edit 2511 | Krea 2, other edit models |

- The Studio reads the family from the model file, as our loaders do, and offers only what fits. A missing edit model is named, with a button to the download
  dialog. It is about 30 GB with its text encoder, so the download never starts by itself.
- Without an edit model the Studio still works up to the picked draft, and offers **Quick sheet**: the whole sheet in one picture from the tags, with a note
  that it can differ from the draft.

## 5. Storage

- A design is a folder in `<user folder>/moobox/studio/`: one JSON file with the look, the style, the drafts and the sheet, and its pictures beside it. It
  survives a restart, so the user can go on another day.
- A saved character keeps the id of its design, for **Continue in the Studio**. Deleting the design does not touch the character.
- Drafts that were not picked take space: about 1 MB each. A design shows its size and has **Remove unused drafts**.
- The character gets three optional fields: `proportions` (base figure and measures), `palette` (hair, eyes, skin) and `base` (nude, or the grey base
  layer and its choice), and each outfit a `palette` of its own. Characters without them stay valid. The editor of a character shows and changes them,
  also for a character that was not made in the Studio.
- The pictures of the base sheet are character images like any other, stored without an outfit. Character Image already gives those for "No outfit", so
  the pictures need no new role.
- The nudity words are made from the `base` field when the prompt is made, so they are not stored twice, and they go in only with the outfit "No outfit".
  The node Character gives them like the words of the proportions.
- The words for the proportions are made from the measures when the prompt is made, so they are not stored twice. A word the user typed in **Body** wins.
- The node Character adds them to the prompt like the other body tags. The figure is drawn from the measures and not stored, except as part of the design sheet.
- Styles are stored beside the designs. Designs and styles go into the backups, without unused drafts.

## 6. Rules to change in `AGENTS.md`

- MooBox LM may put a job in the queue of the ComfyUI it runs in, only when the user presses a button that says so, and may cancel only those jobs.
- MooBox LM may fetch the pictures of those jobs from ComfyUI and keep them with the design.
- The list of files the manager writes gets "designs and styles of the Studio with their pictures".
- The base sheet needs no new rule: its pictures are character images, and the nodes already give them for "No outfit".
- No new Internet request. Downloads of an edit model go through the download dialog that exists.

## 7. Risks

| Risk | Answer |
| --- | --- |
| Small details differ per view | Tags in every instruction, draw one view again, a field for what is wrong |
| The edit model changes the style, more so for unusual styles | Test in slice 0; if needed a light pass with the model of the draft over each view |
| Too little video memory for the edit model | ComfyUI moves parts to normal memory, which is slower; measure in slice 0 and say in the page what to expect |
| Changing between the draft model and the edit model costs loading time | Draw all views in one series; do not mix drafts in between |
| A ComfyUI update changes a node | Few nodes, a test that checks every built-in workflow against the node list of ComfyUI, and a clear message when one is missing |
| The base shows through after dressing, or the clothes differ from the prompt | The instruction names the grey clothes or the nude body as gone; **Draw again** with what is wrong |
| The edit model puts the clothes back on a nude view, or covers or smooths the body | The instruction names the nudity and the tags of the character go along; **Draw again**; slice 0 measures which edit models hold it |
| Nude views differ in build or anatomy detail from view to view | The tags of the base go along in every instruction; **Draw again**; the picked draft stays the reference for the next view |
| A model does not follow the chosen proportions | Words first, the figure as extra guide, and the figure on the sheet shows what was meant; slice 0 measures which steps work |
| Loose clothes hide the build, so views and figure seem to differ | The page says so; the figure is the truth for the next outfit |
| The sheet works badly as reference in some workflows | The single pictures are saved with their roles too, so a workflow can take the face or the full body instead |

## 8. Slices

| Slice | Contents | Done when |
| --- | --- | --- |
| 0. Test | The script of section 2 with ten different characters, three styles, Anima drafts, Krea 2 as edit model and less video memory; steps per measure; design sheet against reference sheet; a nude base: undressing a draft, a nude turnaround with face and build kept, full anatomy in every view, dressing over it, and which edit models hold nudity | The table of section 4 is settled, with settings and words per family |
| 1. Proportions and colours | The figure, the measures and the palette in the editor of a character, their words in the prompt, the base choice and its nudity words, the two blocks as picture. No drawing by ComfyUI | A character without any picture shows its build and colours, and Character uses them; a character whose base is nude carries the nudity words under "No outfit" |
| 2. Sheet | Step 3 from a picture that is already in a character: views, draw again, recolour, layouts, both sheets, the base sheet in nude or a grey base layer, **Dress…**, try it, save | An existing character gets a sheet that Character Image gives to a workflow, and its "No outfit" gives the base sheet, nude when the character chose nude |
| 3. Drafts | Steps 1 and 2 with the base choice, styles, designs that are kept | A new character goes from an empty page to a sheet, nude or dressed as the user picked, without opening the canvas |
| 4. More | Change in a sentence, More like this, dice, guide by the figure, Quick sheet, backups of designs | |

Proportions and colours come first because they need no model and no new rule, and the sheet and the drafts both use them. The sheet comes before the
drafts: it is the part that gives something new to the characters that exist today, and the part with the most risk.

## 9. Not included

- Training a LoRA from the sheet. The pictures would be a good start for it, and that is a plan of its own.
- Anatomical detail on the neutral figure. The figure stays smooth; the body is shown by the base sheet.
- Several characters in one picture.
- An editor for the built-in workflows, and workflows of the user as engine. **Open in ComfyUI** gives a copy to change there.
- Online image services.

## 10. Decisions for the owner

| Question | Recommendation |
| --- | --- |
| Views from an edit model, or the whole sheet in one picture? | Edit model, with Quick sheet for who has none |
| Which edit model first? | Qwen Image Edit 2511; decide on Krea 2 after slice 0 |
| What first? | Proportions and colours, then the sheet, then the drafts |
| The figure drawn by a model, or by MooBox LM? | By MooBox LM, from the measures |
| How is the body shown without an outfit? | A base sheet per character: nude or a grey base layer, the user picks; every character can have one, and "No outfit" in a workflow gives it |
| Nude in the tags, or in the prompt only? | It follows the base setting: a character whose base is nude carries the nudity words under "No outfit", with the same choice that gives the base sheet |
| Which sheet does a workflow get? | The reference sheet; the design sheet by choice |
| Studio as a part of Characters, or a page of its own in the rail? | A part of Characters |
| May MooBox LM put jobs in the queue of ComfyUI? | Yes, only after a click |
| Keep unpicked drafts? | Yes, until the user removes them |

## 11. As built

The Studio follows the sections above, with these differences.

- **The picked draft reaches ComfyUI through a node.** `MooBoxStudioImage` reads one picture of a design by the design id and the hash of the picture. Nothing is copied to ComfyUI's input folder.
- **The page listens instead of asking.** It follows its jobs over ComfyUI's socket, only while its own jobs wait and the page is on screen. A page that was closed or hidden asks once for the state of its jobs when it is shown again.
- **The sheet is put together in the browser**, from the views of the design. The reference sheet and the design sheet are pictures of the design like the views.
- **The cut-out is a plain background.** Every view is drawn on one flat colour; no background is removed afterwards.
- **A colour is the standard shade of its colour word**, or the colour the user sets. A click in a picture takes the colour under the pointer.
- **A style holds the model and its settings**, for drafts and for the edit model alike, and is kept with the Studio, not with one design.
- **The files of a style are searched, not scrolled.** The fields for a model file and a LoRA filter on the name and the folder while you type and show the preview the library has, in the list and for the chosen file; a link beside it opens the file in the library in a new tab. Text encoders and VAE have both while the library **Other models** is switched on. Without a library the fields work the same, with empty tiles and no link. A file that is gone stays named in its field.
- **The samplers and schedulers are those of the running ComfyUI**, with the ones other packs added. The manager reads them for every request and sends them with the model families, so the page needs no other route of ComfyUI; the built-in lists of `manager/core/studioflow.py` stand in without ComfyUI.
- **The weight of a tag is for a draft only.** `(blue eyes:1.2)` goes to the text encoder as written; an instruction for the edit model names the tag without brackets and weight.
- **A design has one name**, at the top of the page. The prompts and the character it is saved as use it; the Look step has no name of its own.
- **A click on a tag opens its weight**, in every tag field of the Look step. Ctrl+Up and Ctrl+Down change it from the keyboard. The weight is kept in the text as `(blue eyes:1.2)`, so the character gets it too.
- **Other tags** holds what is not face, hair or body, such as an accessory or the trigger words of a LoRA. They follow the body tags in a prompt and join the Body of the character.
- **A character has LoRAs of its own**, next to those of the style, 16 together at most. Drafts and the quick sheet load them; the edit model does not. Starting from a character takes its LoRAs, and saving adds the new ones to the character.
- **Without ComfyUI the page says so.** Opened from the development server alone, the Studio shows that it needs the ComfyUI it is served from, and draws nothing.
- **Krea 2 draws drafts too**, next to the SDXL models and Anima. Its prompt is written in sentences, because a Turbo model does not read the negative text. The style form names the numbers of a Turbo and of a RAW model. The views still come from the edit model.
- **`figure_words`**, a free text field of the character, names the figure in the draft prompt, for example "a girl", "a young woman" or "a tall muscular man". Set, it takes the place of the words of the family, Krea 2's "a woman" and "a man" and the tag families' 1girl and 1boy; empty, the family's words apply. Where the tags of the character already name a count, the slot stays empty.
- **The guide by the figure is not built.** The depth guide of slice 4 added a second model and a workflow of its own for a small gain over the proportion tags; the figure is drawn on the design sheet only.
- **Quick sheet** draws the whole sheet as one picture with the draft style, for a look without an edit model. It is saved as the sheet when no views are drawn.

### What the method test settled

The method of section 2 was run again for ten different adults in three styles, with drafts from a tag model and views from the edit model. The words and sentences of `manager/core/studioflow.py` and the build words of `manager/core/characterbuild.py` follow its results.

- **The character holds.** Every view shows the same person, also for characters that are no plain human. Where a draft differs from its tags, the views follow the text of the instruction.
- **White is the background.** The figure was found right in 20 of 20 views on white, 17 on grey and 18 on green. The front view is drawn again on white, because the background of a draft is not flat.
- **Ten steps are enough** for a view; twenty bring nothing that shows.
- **A face view names the whole head**, or the hair and a hat are cut off.
- **One sentence undresses to a base and one dresses it again.** The base needs no word when an outfit is drawn over it: nothing of it shows through.
- **Pictures follow some measures and not others.** The bust gives five steps and body fat four; muscle and glutes three; hips, arms, shoulders and a man's chest two. Words for the waistline, the length of the legs and the height change nothing: the figure on the design sheet shows them. Words for wide hips draw a man as a woman, so a man's hips add no word. The words for large glutes turn a figure around, so a draft has `from behind` in its negative text.
- **The design sheet works as a reference** as the reference sheet does: in eight scenes no diagram, swatch or text came into the picture.
- **A second edit model was tried and left out**: it drew the views with flaws and failed to change an outfit.
- **Time and memory**, on a card with 32 GB: four drafts take 6.5 s and a view 8 s once the models are loaded, 14 s and 42 s with loading. A view uses up to 29 GB when it may, and takes 9 to 10 s with 16 or 12 GB to work in.

