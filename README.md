# speler2

**Your music. Your ratings. Your player.** A self-hosted, album-first music player that learns what
you love and plays more of it.

<img src="scrn1.png" width="900">

*Chevelle's The Clincher playing: the band's photo fills the page, lyrics on the left, the full
album with every song's rating, play count and rank on the right.*

## Why?

Because streaming services suck. You should own what you pay for. Paying for a service is a waste
of money, like insurance.

This is an album-based player, where the UI is optimized for browsing full albums.

## What makes it cool

- 🎸 **The artist is on stage, behind every song.** Each play shows a different photo of the artist
  (fanart.tv) across the whole page, cycling through all of them before any repeats.
- 🏆 **Songs fight for your ears.** Rate by picking a winner out of three recent songs, and the
  queue plays winners more often. No playlists to babysit.
- 💿 **Albums first.** The whole album sits on screen with ranks, ratings and plays, plus the
  artist's full discography by year, one click away.
- 🎤 **Lyrics appear for every song**, fetched automatically.
- 🔭 **Finds the music you're missing.** Hits from artists you don't have yet, and stand-out
  albums from the artists you do, from free ListenBrainz data.
- 📱 **Works on your phone** across your home network, with an app-like interface built on htmx.
- 🎵 **MP3 and FLAC**, with last.fm scrobbling if you want it.

<img src="scrn2.png" width="400">

## The rating game

<img src="scrn3.png" width="600">

While a song plays, the top right corner shows three songs you played recently: click the one you
like best. A song's rating is its win ratio in those matches. A match song removed from the library
before you click is skipped (and named in the rating box); the others are still rated.

This is a continuous player: it picks the next song by priority, from the songs' ratings and how
recently they were played, so songs you like come back more often. It avoids repeating an artist
within an hour (the log shows the wait and how many are still queued), and every song played since
4am yesterday drops down the queue.

Albums and artists use a bayesian average so one great single can't top the list: an album averages
its songs, filled up to 10 with the library's mean song rating; an artist averages its albums,
filled up to 3 with the mean album rating. There are no playlists, but you can filter by artist,
album or genre.

<img src="scrn4.png" width="600">

Low-rated albums are listed as removal candidates. An album is struck through until every song on it
has had a fair chance (2 plays and 10 ratings), and until then those songs jump the queue, so the
list sorts itself out quickly.

## Artist backgrounds

Set `FANARTTV_API_KEY` in `.env` (free at fanart.tv) and every play shows a different photo of the
artist behind the whole UI. Photos are looked up by the MusicBrainz artist id in your files' tags
(Picard tagged), so there's no name guessing. They're stored in `.artists/<artist>/`, and any image
you drop in there yourself is shown too.

Fetch them all once with `python manage.py fetchbackgrounds` (about 5 MB per artist). After that, a
new artist is fetched the first time it plays, without holding up the music. Run `--all` now and
then to pick up new uploads.

## Similars: discover what you're missing

<img src="scrn5.png" width="600">

Both panels use free ListenBrainz and MusicBrainz data, matched by the MusicBrainz ids in your tags.

- **Recommended album** finds big hits by artists you don't own, one-hit wonders especially. Your
  best 3 songs per artist are seeds; ListenBrainz says what people listen to in the same sessions,
  weighted by how highly you rate the seed's artist. The top hit with at least 100k listens wins and
  you get its album with its stand-out tracks, plus which of your artists led you there. Run
  `python manage.py fetchsimilars` once for the first pass; afterwards one seed is refreshed per
  hour, in the background of a page view.
- **More from artist** walks your artists one at a time and finds the album of theirs you're missing
  with the best songs on it, listing the stand-out tracks. Refresh moves on to the next artist. It
  needs `LISTENBRAINZ_TOKEN` in `.env` (free at listenbrainz.org/settings).

Set `LASTFM_API_KEY` and `LASTFM_SECRET` and the songs you play are scrobbled to last.fm.

## How to use

Clone the repo and do the normal Django setup. uv sets it up quickly:

```bash
uv sync
```

Copy `.env.dist` to `.env` and fill in your values, e.g. `MUSIC_DIR=C:\Users\jacoj\Dropbox\Jaco\Music`.
`USE_MP3` / `USE_FLAC` switch each format on or off. Then scan for music file changes:
`python manage.py parsemusic`.

Songs, albums and artists store their stats (counts, plays, ratings). Deleting a rating, play, song
or album, or `parsemusic recheck` moving a song, marks the rows it leaves behind dirty: recalculate
them with `python manage.py cleanstats`, or every row with `--all` (~40s for 9k songs).

Then run the server: `python manage.py runserver 0.0.0.0:8888` (my `.bashrc` has a `speel` function
that cds into the repo, activates `.venv` and runs exactly that). Listening on `0.0.0.0` makes it
reachable from your phone and other devices on your network.

## Tech

Django with htmx 4. The previous version used React, but htmx made that obsolete. Tests are pytest
(`python -m pytest`). Contribute: do whatever you want.

Plain fetches use `httpx2`, which only follows redirects when passed `follow_redirects=True`.
Wikipedia, ListenBrainz and MusicBrainz want a User-Agent that names the app and a contact
([robot policy](https://w.wiki/4wJS)). ListenBrainz and MusicBrainz also drop new TLS connections at
random, so their client retries connects. AZLyrics needs `curl_cffi` browser impersonation instead.
