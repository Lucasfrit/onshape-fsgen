# App Store entry: draft texts and review checklist

Drafts for the Onshape App Store entry of the panel, plus each point of Onshape's
[testing guidelines](https://onshape-public.github.io/docs/app-store/testingguidelines) and
[quality considerations](https://onshape-public.github.io/docs/app-store/quality/) and where the app stands.
Items marked **(you)** need the publisher; `[brackets]` are left for the publisher to fill in.

## Listing texts

**Name:** fsgen Feature Tree Import

**Category:** `[pick the closest data-import / modeling category in the store form]`

**Application type:** Integrated Cloud (an Element right panel in Part Studios)

**Summary (one line):** Import parts made with fsgen as normal, editable Onshape features.

**Description:**

> fsgen is an open-source tool that describes a part as a short script and builds it on your computer. This app
> brings such a part into Onshape as a real feature tree: sketches with their dimensions and constraints,
> extrudes, revolves, fillets, chamfers, patterns and mirrors. Every feature can be edited afterwards, and sizes
> that came from the script's variables stay linked to a new Variable Studio, so you can change them later.
>
> Where the part file comes from: in fsgen you describe a part as a short script, written by hand or by an AI
> assistant from a plain description. fsgen builds and checks it on your computer, then
> `fsgen studio bundle` writes the part file. No file at hand? "Try a sample part" adds a small mounting plate.
>
> How it works: open a Part Studio, open the app from the right side panel, sign in with Onshape, choose the
> part file that fsgen wrote, and press Add features. The panel ticks off each feature as it is added and, at
> the end, checks that the volume in Onshape matches the file.
>
> The app only works in the Part Studio you open it in. It keeps no copy of your data and sends nothing to any
> AI model. It is free, and its source code is public.
>
> Website and source: https://github.com/Lucasfrit/onshape-fsgen `[or the publisher's own website]`

**Pricing:** Free.

**Support:** lucas@wybrandt.dk and https://github.com/Lucasfrit/onshape-fsgen/issues (the help page,
`/help.html`, links both).

**EULA:** `/terms.html` on the deployed app (English).

**Privacy and data use** (the listing must say this; full text in `/privacy.html`):

> Reads and changes only the Part Studio the panel is opened in: adds the features from your file, adds one
> Variable Studio to the same document when the file has variables, reads which way part faces point (to place
> sketches), feature error messages and part volume (to check the result). It doesn't read your profile (name,
> email). Stores nothing: the sign-in token stays in your browser tab and expires within an hour; the app's server
> only passes requests to Onshape and keeps no data or logs. No AI model processes or trains on your Onshape data.

**Permissions requested and why** (for the OAuth app form and the reviewer):

| Permission | Why |
| --- | --- |
| Read your documents (`OAuth2Read`) | find the face a sketch goes on, read why a feature failed, read part volume |
| Write to your documents (`OAuth2Write`) | add the features and the Variable Studio |

Not requested: profile information (`OAuth2ReadPII`), delete, share, purchase, or company/team administration.

**Images** (in `/mnt/project-files/fsgen/onshape-app-store/`):

- `hero-1280x640.png`: hero image draft. `[check the size the store form asks for, and that the corner overlay
  doesn't cover the panel; move it left if it does]`
- `3-done-light.png`, `4-done-dark.png`, `2-file-chosen-light.png`, `5-feature-fails-narrow-dark.png`,
  `8-access-removed-light.png`: the panel with test data (local test server, no Onshape account).
- `9-in-onshape.png` and `fsgen-onshape-demo.mp4` (48 s): the panel inside Onshape (dark theme), adding the
  sample plate, then clicking through the editable features. The user's name is blurred.

## Testing guidelines, point by point

### Store entry (Addendum A)

| Point | State |
| --- | --- |
| Category, application type | drafted above; pick in the form **(you)** |
| Accurate, thorough description | drafted above |
| Description links to the company website | GitHub repo for now; your own site if you have one **(you)** |
| Sign-in URL | not needed (Integrated Cloud) |
| Pricing accurate | Free; no trial, no paid plans |
| All content in English | yes |
| Support link or email that leads to real help | lucas@wybrandt.dk and GitHub issues |
| English EULA | `terms.html` (publisher Lucas Frithiof Wybrandt, Danish law) |
| Hero image | draft; size to check **(you)** |
| Screenshots, one with Onshape | done, plus a 48 s video |
| Data read/stored, handling, AI use disclosed | drafted above and in `privacy.html` |

### OAuth and behaviour (Addendum B)

| Point | State |
| --- | --- |
| Uses Onshape OAuth | yes |
| Descriptive name, accurate summary | yes |
| English | yes (the only language) |
| No avoidable console errors | none in the local runs (light, dark, 280–360 px). A removed grant shows one 401, which is the server's answer and can't be avoided. Check again once deployed |
| New-user option, no leaving the flow | sign-in is "Sign in with Onshape"; there is no separate account |
| Valid redirect URL | `https://<deployed host>/auth/callback` **(you, at deploy)** |
| Valid iframe (action) URL | `https://<deployed host>/?documentId={$documentId}&workspaceId={$workspaceOrVersionId}&wvm={$workspaceOrVersion}&elementId={$elementId}` **(you, at deploy)** |
| Permissions no broader than needed | read + write only (see table) |
| More than 20 documents, scale | doesn't list documents; works in the open Part Studio only |
| Version selection | a version opens with "This is a saved version, which can't be changed" and adds nothing |
| Workspace (branch) selection | uses the workspace the panel is opened in, whichever branch that is |
| Empty Part Studios, surfaces only, wires only | adds into any Part Studio; an empty one is the normal case. If the Part Studio already has parts, the shape check is skipped instead of reporting a false difference |
| Revoked grants | a 401 stops the run with "Your sign-in has ended, or the app's access was removed"; after signing in again, Continue adds only what is left (tested: 7 features, 1 Variable Studio, nothing twice) |
| Efficient API use | one request per feature, plus one per sketch on a part face, three for the variables and two volume reads; no profile or sign-in lookups. Plate: 12 requests for 7 features |
| HTTP 429 | waits for `Retry-After` (or 1, 2, 4, 8, 16 s) and shows "Onshape asked to slow down. Waiting…"; a wait over 30 s stops with a message and Continue |
| Webhooks instead of polling | no polling of Onshape (the only poll is the app's own sign-in window, on its own server) |
| Renders at panel sizes | checked at 280, 320 and 360 px, light and dark |

### Quality considerations

| Point | State |
| --- | --- |
| Minimum permissions | yes |
| No crash or freeze | every Onshape failure ends in a message; nothing is left half-done without saying so |
| Feedback after 2 s | progress bar and per-feature list from the first request |
| Visual quality | SVG icon, system fonts, 2x screenshots |
| Private data in internal storage | the token is in the tab's sessionStorage only |
| Data from outside verified | the part file is checked (format, names, references) before anything is sent |
| No personal data in logs | the worker logs nothing; Cloudflare request logs are off (`wrangler.toml`) |
| SSL everywhere | yes once deployed on https (Cloudflare Workers) |
| High-quality feature graphic, not an ad | hero draft |
| Fix reproducible bugs | support at lucas@wybrandt.dk |

## What only the publisher can do

1. ~~Publisher name, support email, country and dates~~: done (Lucas Frithiof Wybrandt, lucas@wybrandt.dk,
   Denmark, 23 December 2026).
2. Deploy the worker (`npm run deploy`, secrets with `wrangler secret put`) and point the OAuth app and the
   extension at the https address. Until then the links above are placeholders.
3. ~~Screenshot and video inside Onshape~~: done (`9-in-onshape.png`, `fsgen-onshape-demo.mp4`).
4. Fill in the store form, sign the Developer Agreement (DocuSign), and give the reviewers access (team
   visibility or a test document). The panel has "Try a sample part", so reviewers need no fsgen or file of their own.
