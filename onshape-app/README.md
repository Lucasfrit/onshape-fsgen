# fsgen Onshape app: insert a feature tree

An Onshape app (a panel in the Part Studio) that reads an fsgen feature bundle and builds the native feature tree
from it: sketches with constraints and dimensions, extrudes, mirrors, fillets and the rest, driven by `#variables`
in a Variable Studio. It is the same tree `fsgen studio push` builds, without fsgen needing API keys.

Why: Onshape counts API calls made with API keys and private OAuth apps against the user's annual allocation
(2500 a year on EDU), and a native tree costs about one call per feature. Calls made through an app that is
**public in the Onshape App Store** don't count
([API limits](https://onshape-public.github.io/docs/auth/limits/),
[App Store FAQ](https://www.onshape.com/en/app-integrations/faq)). Until the app is public, its calls count
like any private app's.

```
fsgen studio bundle part.fs --name "Bracket"     # offline, 0 calls -> out/bundle/part.json
# in Onshape: open the Part Studio, open the app's panel, choose part.json, Add features
```

The bundle format is `fsgen-feature-bundle/1`, described in `docs/REFERENCE.md` ("Feature bundles").

## How it works

- `public/` is the panel: `index.html`, `app.js` (UI, sign-in, API calls) and `inserter.js` (all the logic:
  validation, `{{fid:NAME}}` tokens, face sketches, the insert loop). `inserter.js` has no browser dependencies
  and is what the tests exercise. `help.html`, `privacy.html` and `terms.html` are the pages the store entry
  links to (with `[brackets]` left for the publisher), and `icon.svg` is the app's own icon.
- The panel speaks to designers, not to fsgen's command line: it calls the bundle a "part file", lists each
  feature with a tick as it is added, and shows a raw error only when something fails. It is kept plain: one green,
  thin rules, no cards or fold-outs; the file can be chosen or dropped anywhere on the panel.
  Light and dark follow the system setting; it is checked at 280 to 360 px. It doesn't read the user's
  profile (no name, no email), so it needs only the read and write document permissions.
- `worker/worker.js` is a Cloudflare Worker that serves the panel, does the OAuth sign-in (it holds the client
  secret) and forwards the panel's API calls to Onshape. It forwards only the seven endpoints the app uses
  (add/update feature, evaluate FeatureScript, mass properties, Variable Studio create/set/reference), stores
  nothing, and never sees cookies. The access token lives in the panel's tab and expires after an
  hour; the refresh token is used once at sign-in (see "Not done yet") and not kept.
- Insert order, as `push_trace` does it: Variable Studio (3 requests), then each feature (1 request). A sketch
  that does not solve is re-sent without its dimensions (1 more). A sketch on a part face first measures the face's
  x-axis (1 more) and picks the bundle's pre-turned variant; a face at an odd angle is turned by the app and sent
  without position dimensions, with a warning. The first feature in ERROR stops the run, stays in the tree, and its
  reason (`getFeatureError`) and script line are shown. The Part Studio's volume is read before (1 request) and
  after (1 request), and what was added is compared with fsgen's local build; when the Part Studio already had
  parts, the comparison is skipped rather than reported as a difference.
- A run stopped by an ended sign-in or removed access (401), missing edit rights (403) or a long rate limit
  (429 with `Retry-After` over 30 s) can be continued after fixing it: Continue adds only the features not yet
  added. Shorter 429s are waited out (`Retry-After`, else 1, 2, 4, 8, 16 s) with a message.

## Try it without an Onshape account

```
cd onshape-app
npm test                    # 26 tests: golden bundles from tests/bundles/, fake Onshape, worker
node test/dev-server.mjs    # the real worker against a fake Onshape on localhost:8787 / :8788
```

The dev server prints a panel URL with made-up document ids. "Sign in" goes through the fake OAuth flow, and
Add features builds the tree in the fake server's memory (`http://localhost:8788/_fake/state` shows it).
`http://localhost:8788/_fake/reset?volume=<mm³>&fail=<feature>&error=<text>&revokeAfter=<n>` starts a fresh
Part Studio and can make a feature fail or take the app's access away after n features.

## First test in Onshape with a local worker

`npx wrangler dev --port 8787` runs the worker on your own machine (no Cloudflare account, no `npm install`), with
the OAuth app's Redirect URL `http://localhost:8787/auth/callback`, the extension's Action URL on
`http://localhost:8787/…` and the client id and secrets in `onshape-app/.dev.vars` (git-ignored):

```
ONSHAPE_CLIENT_ID=…
ONSHAPE_CLIENT_SECRET=…   # copy all of it: it usually ends in "=" signs, and a cut-off secret gives a 401
STATE_SECRET=…            # openssl rand -hex 32
```

On localhost the panel signs in in a separate window: Chrome blocks Onshape's sign-in page from sending the panel's
frame back to a local address ("initiated by a public page to connect to devices or servers on your local
network"). The window hands the token to the panel, or the panel collects it from the worker by a one-time nonce
if the browser cut the link between them. Deployed on https, the sign-in stays inside the panel.

## Putting it in Onshape (done by the account owner)

1. **Developer license.** Ask Onshape for a free developer license
   ([Build an integration](https://www.onshape.com/en/app-integrations/build-an-integration), or
   onshape-developer-relations@ptc.com). App Store listing needs it.
2. **Register the OAuth app** under *My Account › Developer › OAuth applications*:
   - Redirect URL: `https://<worker>/auth/callback`, where `<worker>` is the address the worker gets in step 3
     (`fsgen-onshape-app.<your subdomain>.workers.dev`). For a local test, `http://localhost:8787/auth/callback`
     is accepted.
   - OAuth URL: leave it blank (Onshape only accepts an https address there).
   - Permissions: read and write documents (the app adds features and a Variable Studio). Nothing else.
   - The client secret is shown once and usually ends in "=" signs: copy all of it.
3. **Deploy the worker** (needs a Cloudflare account):
   ```
   cd onshape-app
   npx wrangler deploy --var ONSHAPE_CLIENT_ID:<client id from step 2>
   npx wrangler secret put ONSHAPE_CLIENT_SECRET
   npx wrangler secret put STATE_SECRET        # any long random string
   ```
4. **Add the extension** to the OAuth app:
   - Location: *Element right panel*, context: *Part Studio*.
   - Icon: required, as an SVG file.
   - Action URL:
     `https://<worker>/?documentId={$documentId}&workspaceId={$workspaceOrVersionId}&wvm={$workspaceOrVersion}&elementId={$elementId}`
5. **Test it privately** (calls count against your own allocation while the app is private): the panel only
   shows once you are subscribed, and subscribing needs a store entry. A private store entry with Team visibility
   "No Team" and one free plan was enough to subscribe on the owner's own account (Education plan, 2026-12-23).
   Then open a Part Studio, open the panel, sign in, add `test/bundles/plate.json`: 7 features, 12 requests
   (11 before the volume was also read first), 23244.385 mm³. Second live run, 2026-12-23 evening, with the new
   panel in Onshape's dark theme: same result, after the fresh-token fix below.
6. **Make it public**: store entry (drafts and the review checklist in [`store/STORE.md`](store/STORE.md)), get the Developer Agreement from Developer
   Relations (DocuSign), then *Request to make store entry public*. Review wants reviewer access, a short
   tutorial from sign-in onwards, and a reason for each permission
   ([launch checklist](https://onshape-public.github.io/docs/app-store/checklist)). Once it is public, its calls
   no longer count against anyone's allocation.

## Not done yet

- **Live test, 2026-12-23** (local worker, private store entry, Education account): `plate.json` built its 7
  features and a Variable Studio with 5 variables in 11 requests, all OK, and the volume matched fsgen's local
  build (23244.385 mm³ against 23244.3849 mm³). Popup sign-in worked on localhost. Not yet tried live: face
  sketches (whether evalFeatureScript returns the face's x-axis in the shape `simplify` expects) and the deployed,
  https worker with in-panel sign-in.
- Enterprise domains (`<company>.onshape.com`) are not handled: the worker talks to `cad.onshape.com`.
- After an hour, sign in again and press Continue. The refresh token is used once, right after sign-in: when
  the app already has access, Onshape can hand back an earlier access token that its API then rejects as
  `invalid_token` (seen 2026-12-23, even after removing and granting access again), so the worker trades the
  refresh token for a fresh access token straight away. It keeps no refresh token afterwards.
- Features already in the Part Studio are left alone; the bundle is added at the rollback bar.

## Where things come from

Everything here is built from Onshape's public API documentation and fsgen's own measurements
(`docs/FINDINGS.md`). Nothing was taken from Onshape's web client. This app belongs to fsgen, not to opencraft:
opencraft only writes a bundle or `.fs` file and never talks to Onshape itself.
