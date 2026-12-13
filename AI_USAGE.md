# AI Usage Declaration

**Project:** NailongPet — a desktop pet that surfaces the team's Canvas data, ships an in-app AI chat panel, keeps a weekly timetable, and indexes course materials.

**AI rate:** around 50%

---

## 1. Summary

The **people on this project set the direction and owned the verification**

We chose what the product does and what it refuses to do, we defined how each module behaves and what counts as "correct", and we verified every change by running it — compiled, launched, driven with real data, and reviewed before it was committed. When AI output was wrong, out of scope, or unmaintainable, we rejected it and asked for a different approach.

The AI's contribution was **implementation inside that direction**: generating test scaffolding, and writing documentation. It did not decide scope, semantics, thresholds, or releases, and it never ran `git` on our behalf.

---

## 2. How the work was divided

| Activity                                                                                                                                           | Who did it                   |
| -------------------------------------------------------------------------------------------------------------------------------------------------- | ---------------------------- |
| Product scope, module boundaries, weekly priorities                                                                                                | **Humans**                   |
| Behaviour specification: what each module must do, and what counts as done                                                                         | **Humans**                   |
| Data semantics: which Canvas assignment counts as "to hand in", what an overdue item means                                                         | **Humans** decide, AI assist |
| Thresholds and UX defaults: cache window, how many items the bubble lists, how long overdue items keep nagging, which tabs the detail window shows | **Humans** decide, AI assist |
| Privacy and credential handling: tokens in the OS keychain, runtime data outside the repository                                                    | **Humans** decide, AI assist |
| Drafting and refactoring code across modules, test scaffolding, documentation                                                                      | **AI**, inside the dialogue  |
| Compile / launch / screenshot / compare against real data                                                                                          | **Humans**                   |
| Review, commit, push, release                                                                                                                      | **Humans**                   |

---

## 3. Models used

| Item          | Value                                                                                                          |
| ------------- | -------------------------------------------------------------------------------------------------------------- |
| Client        | DeepSeek Harness (agentic coding client, dialogue-driven)                                                      |
| Model         | `deepseek-flash` — served through the university's OpenAI-compatible endpoint (`hpc-api.westlake.edu.cn/v1`)   |
| Parallel work | The same model route was used for every delegated subtask; no other vendor's model was used during development |

**Inside the product (the AI chat panel users talk to)**

| Item                          | Value                                                                                          |
| ----------------------------- | ---------------------------------------------------------------------------------------------- |
| Default configuration         | `deepseek-chat` via `https://api.deepseek.com`                                                 |
| Selectable presets in the app | DeepSeek (`deepseek-chat`, `deepseek-reasoner`), OpenAI (`gpt-4o-mini`), Zhipu (`glm-4-flash`) |
| Who configures it             | The user, in the app's settings; the model runs on the user's own API key                      |

---

## 4. Where the human direction shows up

1. **Six exclusion rules for "no submission needed"** (Canvas), with a deliberate order: a missing submission type counts as "still needs submitting" — a false reminder is cheaper than a missed deadline.

2. **Ignore rules live in the user's config, not in code**, because "this course grades in class" is a convention no API field expresses.

3. **Overdue items stop nagging after a week but stay visible in the detail window** — reminders should only push what can still be fixed.

4. **The bubble lists a handful of items and collapses the rest** — it sits over the pet and must not become a wall of text.

5. **Credentials are managed in the app and stored in the OS keychain**, not in a plain file, and runtime artefacts stay outside the repository.

6. **The in-app chat has a defined tool scope** (search materials, read the timetable) and a persona we wrote; it is not a general-purpose agent.

7. **The timetable treats the user's own data as the source of truth** — week numbers come from the term start date and total weeks the user configured, not from the calendar; showing weekends is a user setting.

8. **Materials search answers a question instead of dumping files** — hits carry course and kind, are ranked and capped, so the assistant can cite a few relevant files rather than a folder listing.

9. **Errors must read like a sentence, not a stack trace** — a course that fails is reported in one short line and never blocks the others; the detail window keeps the full message in its own row.

10. **The project ships to non-developers** — one-click launchers, an automatic dependency check, and a supported-interpreter range we widened after a real startup failure on a newer version.

11. **We removed what served the developer** — the raw-JSON tab, and the demo data that made an empty install look populated; a user should see their own data or an honest empty state.

---

## 5. How the humans verified AI-assist code

| Check                                                                          | What it proves                                                            |
| ------------------------------------------------------------------------------ | ------------------------------------------------------------------------- |
| Compile every module (`compileall`)                                            | the package is syntactically intact                                       |
| `python -m nailongpet.app --selftest` → exit 0 and a printed menu-routing line | the app starts and every menu entry is wired                              |
| `viewer --offline --shot <dir>` → four screenshots plus a status line          | the detail window really renders courses, assignments, calendar and files |
| Compare normalised rows against real Canvas payloads                           | field mapping and the submission rules behave as specified                |
| Review the diff before committing                                              | nothing enters beyond the agreed scope                                    |

When verification failed we changed the code, not the expectation. Examples of AI output we rejected and reworked:

- a credential self-test that read from the cache and reported a revoked token as valid;
- a bubble implementation that lost the click target for non-clickable rows;
- a porting script that overwrote a teammate's cross-platform font fix — restored from git, then given a guard.

---

## 6. Boundaries

- The AI did not choose features, thresholds, data semantics, or release timing.
- The AI did not run `git`, open pull requests, or publish anything.
- Generated chat output in the product is the model's, not ours; we scoped the tools and checked the behaviour.


