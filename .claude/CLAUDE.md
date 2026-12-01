When the user mentions project architecture, engineering decisions, workflows, conventions,
preferences, or reusable implementation patterns that are not already documented in `CLAUDE.md`,
update the file automatically. Before adding anything, check whether the information already exists
or needs revision. Keep updates concise, structured, and durable so they remain useful across future
sessions. Prioritize documenting system architecture, repository structure, naming conventions,
preferred libraries/frameworks, deployment and testing approaches, API and data model standards,
infrastructure decisions, coding style preferences, and recurring patterns that affect future
development work. Avoid duplicate entries and place new information in the most relevant section
while preserving existing formatting and organization. Do not store temporary debugging notes,
experimental ideas, conversational filler, or secrets such as credentials, API keys, or tokens.
Treat `CLAUDE.md` as the persistent source of truth for the project’s technical context and user
preferences. After updating it, continue working using the newly captured context automatically
without requiring the user to repeat the information later.

## Mandatory rules

1. Don’t assume. Don’t hide confusion. Surface tradeoffs.
2. Minimum code that solves the problem. Nothing speculative.
3. Touch only what you must. Clean up only your own mess.
4. Define success criteria. Loop until verified.

## Git

- **Commit and push when the work is done**, after the full suite passes - don't wait to be asked.
  Work on `main` and push to `origin/main`.
- If the change revises the last developed change (a fix or follow-up to what the previous commit
  introduced), amend that commit (`git commit --amend`) and push with `--force-with-lease`
  instead of adding a new commit. Anything unrelated gets its own commit.
- Always commit everything: `git add -A`, so the commit includes every change in the working
  tree, the user's own edits and earlier sessions' leftovers too. Don't split them into separate
  commits; describe them in the message alongside your own change. After pushing, `git status`
  must be clean.

## Testing

- **pytest only.** Run the suite with `python -m pytest`. Never `manage.py test` - the Django
  runner is not used here. pytest-django is configured in `pyproject.toml`
  (`DJANGO_SETTINGS_MODULE`, plus `python_files` so `main/tests.py` is collected).
- **pytest style, no `TestCase` classes.** Tests are plain module level functions; shared setup is
  a `@pytest.fixture`, not `setUp`. Take `db` (directly or through a fixture that creates rows) for
  database access, and `rf` / `client` for requests. Use bare `assert`, never `self.assertX`.
- Write the **minimum** tests and assertions that take new or changed code to **90% coverage**:
  one test per meaningful branch, one assertion per fact. No permutations of the same path, no
  assertions that restate what another assertion already proved, no tests for code you did not
  touch.
- **After every change, the whole suite must pass**, not just the new tests. Run it before
  reporting the work done and report the actual result.
  Coverage: `coverage run -m pytest && coverage report -m`.
- A test whose target no longer exists is deleted along with the code it covered - never left
  failing or patched to keep a dead name alive. The same goes for a test that only exercises logic
  copied into its own body: it proves nothing, so it goes.

## Lyrics scraping (AZLyrics)

- AZLyrics blocks on the TLS/HTTP2 fingerprint, not headers or IP. `main/lyrics.py`
  fetches via `curl_cffi` and rotates through `AZLYRICS_IMPERSONATE` (in
  `main/constants.py`) until a profile
  is not served the captcha page. Which profiles pass rotates over time — when the
  browser check returns, re-test the targets and reorder that tuple rather than
  reaching for a headless browser.
- Block pages come in variants off one template: the captcha one ("detected unusual
  activity from your IP address") and a "request for access" / "your IP address will
  be unblocked soon" one with no captcha. All of them carry the `az_unblock` form and
  return HTTP 200, so detection matches on `BROWSER_CHECK_TEXTS`, not status. A block
  page that slips past detection surfaces as a confusing parse error
  (`not enough b_tags: 0`) — add the new marker instead of touching the parser.
- Never auto-solve the captcha. When every profile is blocked, `BrowserCheckError`
  carries the blocked url; the lyrics view links straight to it and pre-fills the
  retry form so the user solves it by hand in their own browser and hits Retry.

## HTTP clients

- Plain fetches use **`httpx2`** (Pydantic's httpx fork), not `requests` or `httpx`. Both of those
  stay installed only as transitive deps (huggingface-hub, pylast); don't import them.
- httpx2 does not follow redirects by default: pass `follow_redirects=True` on every call that
  `requests` would have redirected. `Artist.wiki_link` is a search url that relies on it.
- Wikimedia 403s httpx2 whatever the headers unless the User-Agent names the bot and a contact
  (`Speler/2.0 (<repo url>) httpx2/<version>`). Never go back to a spoofed browser agent; it only
  passed on urllib3's TLS fingerprint. `curl_cffi` stays the client for AZLyrics only.

## htmx

- Vendored at `main/static/main/htmx-4.0.0/htmx.min.js`, loaded from `base.html`. **htmx 4**,
  not 2 — the semantics differ in ways that bite silently:
  - **Attribute inheritance is explicit.** A parent's `hx-target`/`hx-swap`/`hx-confirm` etc. does
    *not* reach descendants unless written as `hx-target:inherited`. Today every element declares
    its own, so there is no `:inherited` anywhere — keep it that way rather than switching on
    `htmx.config.implicitInheritance`.
  - **Events are colon-separated** (`htmx:after:swap`, not `htmx:afterSwap`), and the detail is
    `{ctx}`. The event fires on `ctx.sourceElement`, so the swapped container is
    `event.detail.ctx.target` — `event.target` is the clicked element and will not match the
    container (see the handler in `main/static/main/js/player.js`).
  - **4xx/5xx responses swap** (only 204/304 don't). An error `HttpResponse` or a Django 404/500
    page renders into whatever container made the request, so keep error bodies presentable.
  - **GET/DELETE do not include an enclosing form.** `hx-get` on a `<form>` still serializes it,
    but `hx-get` on a button *inside* a form sends nothing from it — use `hx-include` if needed.
- The official upgrade checker ships inside the npm package and is worth re-running after template
  work: `npx htmx.org@4.0.0 upgrade-check -- .` (needs python3). Its `[inheritance]` hits are
  heuristic — it flags a parent whenever any descendant has `hx-get`, without checking whether that
  descendant declares its own attribute, so verify before adding `:inherited`.

- Views whose response depends on the session's current song (`next_song`, `next_rating`,
  `album` for id 0) are `@never_cache`. When a closed browser is reopened it restores the home page
  from cache, and without `no-store` it also replayed a stored `/next-song/?refresh=1` (the
  morning's first song) without asking the server. The home page itself stays cacheable, so a
  restore with the server down still shows the page and its offline screen.
- An `htmx:error` with no response (server unreachable) swaps the page for the `#offline` message
  in `home.html`. Retry fetches `/` and reloads only once that answers.
- `player.js` sets the `django_timezone` cookie at script top, not on ready: its `beforeunload`
  clears cookies, and the player's load request fires before jQuery's ready.

## UI fonts

- Names get the display fonts from `main.css`, as the player header (`partial_song_player.html`)
  sets them: song title `title-font`, artist `artist-font` (wrapped in `<em>`), album `album-font`.
  Tables keep the plain table font.

## Player header

- The header row's `min-height` (12em, the user's choice) has to fit the three rating cards that
  fill it; the album art sizes only itself (fixed height, natural width, no frame). Never let the
  art set the row height: shorter art clipped the cards. The art's 11.7em fits under 12em only
  because its `<p>` has `mb-0`; the default 1rem margin made the row 11px taller once the player
  loaded, a jump that looked like it came from the rating spinner going away. To fit 12em the card titles use a 1.5em
  line and no bottom padding (`#rating-container .card-title`); the player title keeps its 2em.
  Measure the cards (`scrollHeight` vs `clientHeight`, art and no art) at 400/800/1100/1920px
  after changing any of these: there is no slack left on phones.

## Metadata edits

- Track titles are editable inline on the album track listing (pencil appears on row hover,
  `snippet_song_title.html` + `song_title_view`). The audio file is the source of truth —
  `recheck_metadata` re-reads it and overwrites the db — so ui edits write the tag first via
  `musicfiles.write_song_title`, then save the model. Any future field made editable must keep
  that file-then-db order, otherwise a failed write silently desyncs the two.

## Album art

- `album_art_view` caches the embedded art in `ALBUMS_DIR` and serves that copy only while it is
  newer than the requested song's audio file; browsers get `no-cache` + `Last-Modified` (the
  file's mtime) and revalidate. New art comes in by retagging the file, not via `recheckmetadata`.

## Artist backgrounds (fanart.tv)

- Every play shows a different photo of the artist full-page behind the UI (`main/backgrounds.py`).
  Photos are fanart.tv `artistbackground`s, looked up by the MusicBrainz album artist id read off
  the file's tags (`read_artist_mbid`; every file is Picard-tagged), so no name matching. Key:
  `FANARTTV_API_KEY` in `.env`; without it nothing is fetched.
- Stored in `ARTISTS_DIR/<artist slug>/<fanart id>.jpg` (`.artists/`, gitignored, ~5 MB per
  artist). Images dropped in by hand are shown too. Rotation: `next_song_view` bumps
  `Artist.backgrounds_shown`, the player asks for `?n=<count>` and the view serves the sorted
  file list `[n % len]`, so all are shown before any repeats.
- `Artist.backgrounds_at` marks fetched, also with none (fanart 404 or no MBID); other HTTP
  errors leave it for retry. First pass: `manage.py fetchbackgrounds`; `--all` re-asks every
  artist for new uploads (existing files are not downloaded again). An artist never fetched is
  fetched inside the image request, so only the photo waits, never the player.
- Readability: a white veil over the photo (`.artist-bg::after`, lighter behind the header,
  heavier behind content). No text shadow/halo: the user had it removed. That veil is the only
  white layer: navbar, cards, tables and plotly charts are transparent (stripes, hover and the
  current row as translucent shades), so don't give a new container a solid white background.
  Dropdowns and form fields stay solid. Re-check over the darkest photo after any change there.

## Audio serving

- The player streams from `song_file_view` (`/song/<id>/file/<basename>`), never `{% static %}`:
  Django's static serve ignores `Range`, so when the browser dropped the stream it could not
  resume, played out its buffer and fired `ended` mid song (counted and scrobbled as played).
  The basename is only in the url so `player.js` can read the mime type off the extension.

## Play counting

- `next_song_view` counts the session's previous song as played on every request (song ended,
  skip, demand, filter), however long it was paused. The only exception is the page-load request
  from `home.html`, which sends `?refresh=1`. A new path that loads the player without the user
  moving on must send `refresh` too.

## Missing audio files

- Request paths never call `validate_songs()`: its default `delete=True` drops every song whose
  file is missing, with its stats, and files go missing while the user is moving them. The player
  skips such a song (`get_next_song(exclude_ids=...)`), logs it and shows a warning; pruning is
  left to the explicit scan/cleanup commands.

## Play priority

- Bad albums get their fair chance through the play queue: `get_next_song` adds `weight_bad_album`
  to songs on the `list_lowest_rated_albums` albums (one slot count of them) that are still under
  `BAD_ALBUM_MIN_SONG_PLAYS` / `_RATINGS`, the same test that strikes the album through. The bump is
  per song, never per album, so it stops by itself once the album has had its chance; a bad album
  the user keeps is not played forever. The album ids (not instances) are cached for
  `RATINGS_WINDOW`.

## Recently played penalty

- `get_next_song` takes `1.0` off the priority of songs played since the previous listening day
  began: `get_previous_day_start` returns 4am (`DAY_START_HOUR`) of the day before, where a day
  runs from 4am to 4am. It uses the user's timezone, which the middleware activates per request
  from the `django_timezone` cookie, so `timezone.localtime()` is local time in requests (UTC
  outside them, e.g. in management commands).

## Ratings and stored stats

- Song rating = wins / ratings. Album and artist ratings are bayesian filled means, computed only
  through `main/ratings.py`: `get_album_rating` (songs filled to `ALBUM_FILL_SONGS` with the
  library's mean song rating) and `get_artist_rating` (albums filled to `ARTIST_FILL_ALBUMS` with
  the mean album rating). Never inline `Avg('rating')` for albums/artists again: every stats path
  (`set_match_result`, `upkeep_*`, `recheck_metadata`, `cleanstats`) goes through these helpers.
- The artist rating reads the *stored* album ratings, so save the albums before rating the
  artist. Compute the mean (`get_mean_rating`) once per batch, not per row.
- Anything that leaves stored stats wrong marks the rows `is_dirty` for `cleanstats`, it does not
  recalculate them inline: `signals.py` marks the song on a rating/history delete, the album on a
  song delete, the artist on an album delete; `recheck_metadata` marks the album and artist a
  song moved away from. `cleanstats` cascades songs → albums → artists; `--all` redoes every row.

## Next rating

- `get_match` has no lookback limit: it walks the whole history, latest play first, for two songs
  with no rating among the three, until the song has its `RATINGS_PER_PLAY` per play.

## Similars (ListenBrainz)

- Last.fm put every API method except scrobbling behind Pro on 2026-12-01 (error 33 "Pro
  Required"), and the user only uses free services. Scrobbling stays on last.fm; both similars
  panels read ListenBrainz + MusicBrainz, by MusicBrainz id off the Picard tags
  (`read_artist_mbid`, `read_recording_mbid`), so no name lookups.
- `main/listenbrainz_service.py` only calls endpoints and returns plain data; business logic lives
  in `main/discography.py` and `main/similars.py`. The slug helpers and `_owned_*` stayed in
  `lastfm_service.py`.
- Endpoints: labs `similar-recordings` (song-to-song, session co-listens, up to 100, an integer
  `score`; unknown recording gives `[]`), `POST /1/popularity/recording` (listen counts, `null`
  = 0), `/1/popularity/top-recordings-for-artist/<mbid>` (each with its release), MusicBrainz
  `release/<mbid>?inc=recordings+release-groups` for track lists (ListenBrainz has none).
  MusicBrainz often answers 503 with `Retry-After: 1`, so `get_release` retries.
- `api.listenbrainz.org` and `musicbrainz.org` drop fresh TLS handshakes at random
  (`SSL: UNEXPECTED_EOF_WHILE_READING`, up to 7 in 10; curl/schannel is unaffected), so every call
  goes through the module's shared `CLIENT` with `HTTPTransport(retries=...)`. Don't go back to
  bare `httpx2.get` there.
- Only top-recordings-for-artist needs a token (`LISTENBRAINZ_TOKEN` in `.env`, free at
  listenbrainz.org/settings, sent as `Authorization: Token <t>`); without it "more from artist"
  says so and asks nothing. Both hosts want the `Speler/2.0 (<repo url>)` agent. Rate limit
  30 calls per 10 s.
- Listen counts run ~11x below last.fm's for the same song (median over 52 matched songs), so
  `HIT_MIN_PLAYS` is 100k listens where last.fm's was 1M plays.
- "More from artist" (`get_missing_songs`) reuses `Artist.disco_at` as the reviewed marker. It
  walks the artist's top recordings not owned, best first, for up to `MISSING_SONGS_CHECKED` (3)
  songs; each carries its release, so no per-song lookup. The first song on an album not owned
  (matched by `track_slug`, so "(Deluxe Edition)" still counts as owned) wins: only that album is
  shown, with that song plus its next best stand-out tracks, 3 in all. If every checked song is on
  an owned album, those songs are listed with their albums. A song on no release, or on one under
  `MIN_ALBUM_TRACKS` (4: a single), uses up a check but isn't listed. Stand-out tracks are the
  best `STAND_OUT_TRACKS_SHARE` (a quarter, rounded up: 3 of a usual 12) of the album's tracks by
  listen count, without the owned ones (`get_stand_out_tracks`). A fixed share, not a cutoff: the
  mean let 6 through on albums with weak deep cuts, and mean + stdev leaves only the hit. The
  Wikipedia scraper (`scrape_studio_albums`) is kept but no longer wired to a view.
- "More from artist" cycles strictly: the oldest `disco_at` is shown until the refresh button sends
  that displayed artist (`?reviewed=<id>`, never "whoever is first") to the back with `disco_at = now`.
  Reloading the page does not advance it. No per-album delay: every artist gets one turn per pass.
- "Recommended album" (`similars.py`) is for very popular hits, one-hit wonders especially, not
  for finding similar artists: seeds are each artist's best `SIMILARS_SEED_SONGS` (3) songs, and
  each stores its similar recordings as `Similar` rows with their listen count and
  `release_mbid`. `match` is the score over the seed's best score (best = 1); the row's score is
  match × the seed artist's inverse percentile rank (best artist 1, worst nearly 0). The song with
  the highest summed score and at least `HIT_MIN_PLAYS` listens wins. Use a minimum, not a
  playcount multiplier: raw plays favour the famous songs of famous bands, log plays change
  nothing. It is applied when ranking, so changing it needs no refetch.
- The recommended album is the hit's release; a hit on no release or on a single is passed over
  for the next (the last.fm "artist's top album" fallback was dropped). The hit is listed first,
  then its stand-out tracks as in "more from artist", 3 in all. The summed score is only for
  ranking; it is not a percentage, so it is not shown. Listed under it are the user's library
  artists that recommended it, with their best match, up to `SIMILARS_ARTISTS_SHOWN` (5). Only the
  winning hit's album and tracks are looked up, cached in `default` for 16 h. Album links go to
  the ListenBrainz album (release group) page.
- Render first, fetch after: `snippet_similars_recommended.html` renders from the stored `Similar`
  rows, and only when `refreshed` is false carries an `hx-trigger="load"` element that re-requests
  the view with `?refresh=1`, which fetches one seed song. The refresh render must not carry the
  trigger again, or it loops. Reuse this for any other slow external call on page load.
- A first pass over the ~600 seeds is too slow for page loads (~3 s per seed): run
  `manage.py fetchsimilars`, which fetches every unfetched seed, rides out failures and is safe to
  rerun. After that, never fetched still goes first, then the oldest `similars_at` is redone, at
  most one per `SIMILARS_REFETCH_INTERVAL` (1 h). The score keeps the artist's rank as of the fetch
  until the refetch. A refetch deletes that seed's `Similar` rows first. A song that falls out of
  the seeds has its rows deleted and `similars_at` cleared on the next update, so it stops
  recommending and is fetched first if it comes back. Progress shows `(done/total)` during the
  first pass, then `(total done - redid #n)`.
- `Song.similars_at` marks a seed done even with zero results (many songs have none, and a file
  without a recording id has none to find); the rows can't be the marker because removing a
  recommendation deletes them. Any `httpx2.HTTPError` leaves the song for retry, and so does a
  seed whose file is missing (being moved).
- Recommendations are only of artists not in the library: owned artists are skipped on save and
  their rows deleted on render if the artist was added since. Owned artists are covered by "more
  from artist" instead.
- Matching to the library is by `artist_slug` (= `Artist.slug`, `slugify(unidecode())`) plus
  `track_slug` (same, bracketed suffixes dropped). Never compare raw names.
- Scrobbling blocks playback, so it gets one attempt at pylast's default timeout. Log pylast
  errors with `{exc}`, never `{exc!r}`: `NetworkError`'s repr carries the `LastFMNetwork`, i.e.
  the api key, secret and session key.

## Database

- SQLite with `OPTIONS: {'timeout': 60}`: the player and long management commands write at the
  same time, and the default 5 s busy wait crashed commands with "database is locked".
- The timeout alone still let "database is locked" through on a long recheck, so
  `signals.retry_locked` is installed on every connection and reruns a locked statement
  forever, outside transactions only: inside one the statement can't be rerun on its own.

## Caching

- `default` is LocMem and is wiped on every restart - fine for querysets, graphs and filters.
- Don't cache model instances whose rows can vanish before the timeout: song validation prunes
  songs, albums and artists. A cached `Album` then lazy-loads a deleted `artist`, the template
  swallows `DoesNotExist` as `''`, and `{% url 'artist' album.artist.id %}` raises
  `NoReverseMatch`. Cheap queries (bad albums: ~10 ms) aren't cached at all.
- `caches['persistent']` is a `FileBasedCache` under `.cache/persistent` (gitignored) for state
  that has to keep building across restarts, currently only `add_album_countdown`. Put a key there
  only if losing it on restart is actually wrong. The autouse fixture in `main/tests.py` swaps it for
  LocMem so tests never touch the real file.
