import logging
import mimetypes
import re

import httpx2
from curl_cffi.requests.exceptions import RequestException as CurlRequestException
from django.conf import settings
from django.core.cache import cache
from django.core.handlers.wsgi import WSGIRequest
from django.db.models import F, Max
from django.http import FileResponse, Http404, HttpResponse, StreamingHttpResponse
from django.shortcuts import get_object_or_404, render
from django.utils.cache import get_conditional_response, patch_cache_control
from django.utils.http import http_date
from django.views.decorators.cache import never_cache
from django_filters.views import FilterMixin
from django_tables2 import SingleTableView
from mutagen import MutagenError

from main.backgrounds import fetch_backgrounds, list_backgrounds
from main.constants import GENRE_CHOICES
from main.discography import get_missing_songs, get_review_artist
from main.filters import AlbumFilter, ArtistFilter, SongFilter
from main.forms import URLForm
from main.lyrics import BrowserCheckError, search_azlyrics
from main.models import Album, Artist, Similar, Song
from main.musicfiles import get_album_art, write_song_title
from main.plays import get_next_song, handle_genre_filter, set_genre, set_played
from main.ratings import get_match, set_match_result
from main.selectors import (
    BAD_ALBUM_MIN_SONG_PLAYS,
    BAD_ALBUM_MIN_SONG_RATINGS,
    get_albums_by_year_chart,
    get_albums_per_artist_chart,
    get_play_count_chart,
    get_songs_by_played_date_chart,
    get_top_percentile_songs,
    list_lowest_rated_albums,
    list_lowest_rated_artists,
)
from main.similars import (
    get_recommended_album,
    get_similars_progress,
    update_next_similar_song,
)
from main.tables import AlbumTable, ArtistTable, SongTable

logger = logging.getLogger(__name__)


def home_view(request: WSGIRequest):
    """Home view."""
    ctx = {}
    return render(request, 'main/home.html', ctx)


# the player's partials depend on the session's current song, so the browser must never reuse
# one: restoring a closed browser replayed the morning's cached `/next-song/?refresh=1`
@never_cache
def next_song_view(request: WSGIRequest):  # noqa: PLR0912 PLR0915
    """Return next song."""
    last_song_id = request.session.get('song_id')

    # every request comes from the player moving on (song ended, skip, demand,
    # filter) except the page load, which only restores the player - so the
    # song left over from before a refresh is not a play
    if request.GET.get('refresh'):
        logger.info(f'🔄 Page refreshed, not counting song {last_song_id} as played')
        last_song_id = None

    if last_song_id:
        try:
            song = Song.objects.get(id=last_song_id)
            set_played(song)
        except Song.DoesNotExist:
            logger.warning(f'Looked to play {last_song_id} but not found!')
            pass

    next_song = None

    # demands facet filters
    if request.GET.get('remove_facet'):
        cache.delete('filter_facet')
    if demand := request.GET.get('demand'):
        logger.info(f'Demand received: {demand}')
        dem_type, dem_id = demand.split('_')
        if dem_type == 'song':
            next_song = Song.objects.get(id=dem_id)
        else:
            facet_class = globals().get(dem_type.title())
            facet_ins = get_object_or_404(facet_class, id=dem_id)
            cache.set('filter_facet', {dem_type: facet_ins}, timeout=None)

    # filters of genres
    if request.GET.get('remove_genre'):
        cache.delete('filter_genres')
    if genre := request.GET.get('genre'):
        valid_genres = [genre[0] for genre in GENRE_CHOICES]
        if genre and genre not in valid_genres:
            return HttpResponse(f'Invalid genre selected: {genre}', status=400)
        handle_genre_filter(genre)

    # normal priority queue
    if not next_song:
        next_song = get_next_song()

    # skip songs whose file is gone (e.g. moved mid-reorganise) without validating: that
    # would delete them, with their stats, before a rescan finds them at the new path
    skipped = []
    while not next_song.file_exists():
        logger.warning(f'⚠️ Next song: file missing, skipping {next_song}: {next_song.rel_path}')
        skipped.append(next_song)
        next_song = get_next_song(exclude_ids=[song.id for song in skipped])

    # store for matches and history
    request.session['song_id'] = next_song.id

    # every play shows the artist's next photo; the template reads the count from before this
    Artist.objects.filter(id=next_song.artist_id).update(
        backgrounds_shown=F('backgrounds_shown') + 1
    )

    # Check if filter_facet is not None and has at least one item
    if filter_facet := cache.get('filter_facet'):
        filter_value = next(iter(filter_facet.values()))  # Get the first value
    else:
        filter_value = None
    # Check if filter_genre is not None and has at least one item
    if filter_genres := cache.get('filter_genres'):
        genre_values = ', '.join(filter_genres['genre__in'])
    else:
        genre_values = None

    ctx = {
        'song': next_song,
        'skipped': skipped,
        'filter_value': filter_value,
        'genre_values': genre_values,
    }
    response = render(request, 'main/partial_song_player.html', ctx)

    # Set the HX-Trigger header to load matches
    response['HX-Trigger'] = 'loadNextRating'
    return response


@never_cache
def next_rating_view(request: WSGIRequest):
    """Return next rating."""
    winner_id = request.GET.get('winner_id')
    song_id = request.session.get('song_id')
    match_ids = request.session.get('match_ids')
    skipped = []
    if winner_id and not match_ids:
        logger.warning(
            f'⚠️ Next rating: no match in session, ignoring winner: '
            f'song_id={song_id}, winner_id={winner_id}'
        )
    elif winner_id:
        missing_ids = set_match_result(int(winner_id), list(map(int, match_ids)))
        # the skipped songs are gone from the db, so name them from the session
        names = dict(zip(match_ids, request.session.get('match_names') or [], strict=False))
        skipped = [names.get(i, [f'song {i}', '']) for i in missing_ids]

    try:
        current_song = Song.objects.get(id=song_id)
    except Song.DoesNotExist as exc:
        logger.warning(
            f'⚠️ Next rating: song not found: song_id={song_id}, winner_id={winner_id}, '
            f'error={exc}'
        )
        return HttpResponse(f'<p>Song not found: {exc}</p>')

    match = get_match(current_song)
    request.session['match_ids'] = [s.id for s in match] if match else None
    request.session['match_names'] = [[s.name, s.artist.name] for s in match] if match else None

    ctx = {'match': match, 'skipped': skipped}
    response = render(request, 'main/partial_song_rating.html', ctx)

    if not match:
        # Set the HX-Trigger header to reload album view with ratings on it
        response['HX-Trigger'] = 'refreshAlbum'

    return response


def album_art_view(request, song_id):
    """Return album art from static directory if exists, otherwise extract from ID3.

    New art arrives by rewriting the audio file's tags, so the cached copy is only used while it
    is newer than the file, and browsers revalidate against the file's mtime.
    """
    song = get_object_or_404(Song, id=song_id)
    album = song.album

    # a missing file (moved, not yet scanned) keeps the cached copy
    try:
        file_mtime = int(song.file_path().stat().st_mtime)
    except FileNotFoundError:
        file_mtime = 0
    not_modified = get_conditional_response(request, last_modified=file_mtime or None)
    if not_modified:
        return not_modified

    # Define path to album art in the static directory
    album_art_path = settings.ALBUMS_DIR / f'{album.artist.slug}-{album.slug}-{album.id}.jpg'

    if album_art_path.exists() and album_art_path.stat().st_mtime >= file_mtime:
        data = album_art_path.read_bytes()
    else:
        # If album art does not exist or is outdated, extract from ID3 and save it
        tag = get_album_art(song)
        if not tag:
            raise Http404('Album art not found in ID3 tags')
        data = tag.data
        album_art_path.write_bytes(data)

    response = HttpResponse(data, content_type='image/jpeg')
    if file_mtime:
        response['Last-Modified'] = http_date(file_mtime)
    patch_cache_control(response, public=True, no_cache=True)
    return response


def artist_background_view(request, artist_id):
    """Return the artist's photo number `n`, cycling through all of them.

    An artist never asked about is fetched here, so only the photo waits on fanart.tv and
    never the player.
    """
    artist = get_object_or_404(Artist, id=artist_id)
    if artist.backgrounds_at is None and settings.FANARTTV_API_KEY:
        fetch_backgrounds(artist)
    backgrounds = list_backgrounds(artist)
    if not backgrounds:
        raise Http404('No background photos for this artist')
    n = int(request.GET.get('n', 0))
    return FileResponse(backgrounds[n % len(backgrounds)].open('rb'))


RANGE_RE = re.compile(r'bytes=(\d+)-(\d*)$')
AUDIO_CHUNK_SIZE = 64 * 1024


def _read_file_range(path, start: int, length: int):
    """Yield `length` bytes of the file from `start`."""
    with path.open('rb') as f:
        f.seek(start)
        while length > 0:
            chunk = f.read(min(AUDIO_CHUNK_SIZE, length))
            if not chunk:
                return
            length -= len(chunk)
            yield chunk


def song_file_view(request, song_id, name):
    """Stream the song's audio file, honouring Range requests.

    Django's static serving ignores Range, so a dropped connection could not be resumed: the
    browser played what it had buffered and fired `ended` mid song. `name` is only there to keep
    the file's extension in the url, which the player reads the mime type from.
    """
    song = get_object_or_404(Song, id=song_id)
    path = song.file_path()
    try:
        size = path.stat().st_size
    except FileNotFoundError as exc:
        raise Http404('Audio file not found') from exc
    content_type = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'

    match = RANGE_RE.match(request.headers.get('Range', ''))
    start, end = 0, size - 1
    if match:
        start = int(match[1])
        end = min(int(match[2] or end), end)
        if start > end:
            response = HttpResponse(status=416)
            response['Content-Range'] = f'bytes */{size}'
            return response

    response = StreamingHttpResponse(
        _read_file_range(path, start, end - start + 1),
        status=206 if match else 200,
        content_type=content_type,
    )
    response['Accept-Ranges'] = 'bytes'
    response['Content-Length'] = end - start + 1
    if match:
        response['Content-Range'] = f'bytes {start}-{end}/{size}'
    return response


@never_cache
def album_view(request, album_id):
    """Album view of song."""
    current_song_id = request.session.get('song_id')
    if album_id == 0:
        album = Album.objects.get(songs__id=current_song_id)
    else:
        album = get_object_or_404(Album, id=album_id)
    songs = album.songs.order_by('disc_number', 'track_number').all()
    albums_before = (
        album.artist.albums.filter(
            year__lte=album.year,
        )
        .exclude(id=album.id)
        .order_by('year')
        .all()
    )
    albums_after = album.artist.albums.filter(year__gt=album.year).order_by('year').all()
    return render(
        request,
        'main/partial_album.html',
        {
            'album': album,
            'songs': songs,
            'current_song_id': current_song_id,
            'albums_before': albums_before,
            'albums_after': albums_after,
        },
    )


def artist_view(request: WSGIRequest, artist_id: int) -> HttpResponse:
    """Get artist details."""
    artist = get_object_or_404(Artist, id=artist_id)
    albums = artist.albums.order_by('year').all()
    percentile = 0.15
    songs = get_top_percentile_songs(artist, percentile)
    ctx = {
        'artist': artist,
        'albums': albums,
        'songs': songs,
        'percentile': int(percentile * 100),
    }
    return render(request, 'main/partial_artist.html', ctx)


class SongListView(SingleTableView, FilterMixin):
    model = Song
    ordering = ['-played_at']
    filterset_class = SongFilter
    table_class = SongTable
    template_name = 'main/partial_listing.html'
    paginate_by = 50

    def get_queryset(self):
        """Get query."""
        queryset = super().get_queryset()
        self.filterset = self.filterset_class(self.request.GET, queryset=queryset)
        return self.filterset.qs

    def get_context_data(self, **kwargs):
        """Get context."""
        context = super().get_context_data(**kwargs)
        context['filtering'] = self.filterset
        context['facet'] = 'songs'
        return context


class AlbumListView(SingleTableView, FilterMixin):
    model = Album
    ordering = ['-rating']
    filterset_class = AlbumFilter
    table_class = AlbumTable
    template_name = 'main/partial_listing.html'
    paginate_by = 50

    def get_queryset(self):
        """Get query."""
        queryset = super().get_queryset()
        self.filterset = self.filterset_class(self.request.GET, queryset=queryset)
        return self.filterset.qs

    def get_context_data(self, **kwargs):
        """Get context."""
        context = super().get_context_data(**kwargs)
        context['filtering'] = self.filterset
        context['facet'] = 'albums'
        return context


class ArtistListView(SingleTableView, FilterMixin):
    model = Artist
    ordering = ['-rating']
    filterset_class = ArtistFilter
    table_class = ArtistTable
    template_name = 'main/partial_listing.html'
    paginate_by = 50

    def get_queryset(self):
        """Get query."""
        queryset = super().get_queryset()
        self.filterset = self.filterset_class(self.request.GET, queryset=queryset)
        return self.filterset.qs

    def get_context_data(self, **kwargs):
        """Get context."""
        context = super().get_context_data(**kwargs)
        context['filtering'] = self.filterset
        context['facet'] = 'artists'
        return context


def stats_view(request):
    """Show stats, e.g. ratings by year."""
    return render(request, 'main/partial_stats.html', {})


def stats_graph_view(request, graph_name: str):
    """Get chart for stats view."""
    if graph_name == 'album_ratings_by_year':
        graph = get_albums_by_year_chart()
    elif graph_name == 'play_count':
        graph = get_play_count_chart()
    elif graph_name == 'albums_per_artist':
        graph = get_albums_per_artist_chart()
    elif graph_name == 'songs_by_date':
        graph = get_songs_by_played_date_chart()
    else:
        return HttpResponse(f'Unknown graph: {graph_name}')

    response = render(request, 'main/partial_stats_graph.html', {'graph': graph})
    patch_cache_control(response, public=True, max_age=3600)
    return response


def lyrics_view(request, song_id: int):
    """Show lyric."""
    song = get_object_or_404(Song, id=song_id)
    ctx = {'song': song}
    refresh = bool(request.GET.get('refresh'))
    instrument = bool(request.GET.get('instrument'))
    url = request.GET.get('url')

    try:
        lyrics = search_azlyrics(song, refresh, instrument, url)
    except BrowserCheckError as exc:
        # Only the user can clear the captcha: send them to the blocked page and let
        # them retry the same url once they have.
        ctx['error'] = str(exc)
        ctx['form'] = URLForm(song_id=song.id, initial={'url': exc.url})
        ctx['lookup_url'] = exc.url
        logger.warning(f'🎤 Lyrics blocked by browser check: song_id={song.id}, url={exc.url}')
        return render(request, 'main/partial_lyrics.html', ctx)
    except (CurlRequestException, ValueError) as exc:
        # Render the form with the exception message pre-filled in the input
        ctx['error'] = str(exc)
        form = URLForm(song_id=song.id)
        ctx['form'] = form
        match = re.search(r'url: (https?://[^\s]+)', str(exc))
        try:
            original_url = match.group(1)
            artist_name = original_url.split('/lyrics/')[1].split('/')[0]
            first_letter = artist_name[0].lower()
            lookup_url = f'https://www.azlyrics.com/{first_letter}/{artist_name}.html'
            ctx['lookup_url'] = lookup_url
        except AttributeError:
            ctx['lookup_url'] = 'https://www.azlyrics.com'
        logger.warning(
            f'🎤 Lyrics fetch failed: song_id={song.id}, refresh={refresh}, '
            f'instrument={instrument}, url={url}, error={exc}'
        )
        return render(request, 'main/partial_lyrics.html', ctx)

    ctx['lyrics'] = lyrics
    response = render(request, 'main/partial_lyrics.html', ctx)
    patch_cache_control(response, public=True, max_age=86400)
    logger.info(f'🎤 Rendered lyrics: song_id={song.id}, chars={len(lyrics)}')
    return response


def genre_view(request, facet: str, facet_id: int, genre: str):
    """Set genre of artist, album or song."""
    # Check if facet class exists, otherwise return a string message
    facet_class = globals().get(facet.title())
    if not facet_class:
        return render(request, 'main/snippet_genre.html', {'message': f'Invalid facet: {facet}'})

    # Get the facet instance or return a string message if not found
    try:
        facet_ins = facet_class.objects.get(id=facet_id)
    except facet_class.DoesNotExist:
        return render(
            request,
            'main/snippet_genre.html',
            {'message': f'{facet.title()} with ID {facet_id} not found.'},
        )

    # Validate the genre choice
    genre = genre.casefold()
    if genre not in [g[0] for g in GENRE_CHOICES]:
        return render(
            request, 'main/snippet_genre.html', {'message': f'Invalid genre choice: {genre}'}
        )

    # Set the genre and render success
    set_genre(facet_ins, genre)
    response = render(
        request,
        'main/snippet_genre.html',
        {
            'obj': facet_ins,
            'success': True,
        },
    )

    if refresh := request.GET.get('refresh'):
        # Set the HX-Trigger header to load matches
        response['HX-Trigger'] = f'refresh{refresh.title()}'

    return response


def song_title_view(request: WSGIRequest, song_id: int) -> HttpResponse:
    """Show or save an inline edit of the song title."""
    song = get_object_or_404(Song, id=song_id)
    ctx = {'song': song, 'value': song.name}

    if request.method != 'POST':
        ctx['editing'] = bool(request.GET.get('edit'))
        return render(request, 'main/snippet_song_title.html', ctx)

    name = request.POST.get('name', '').strip()
    ctx['value'] = name
    if not name:
        ctx['editing'] = True
        ctx['error'] = 'Title cannot be empty'
        return render(request, 'main/snippet_song_title.html', ctx)

    try:
        # write the file first: a failure there must not leave the db out of sync
        write_song_title(song, name)
    except (OSError, NotImplementedError, MutagenError) as exc:
        logger.exception(f'Could not write title to {song.rel_path}')
        ctx['editing'] = True
        ctx['error'] = str(exc)
        return render(request, 'main/snippet_song_title.html', ctx)

    song.name = name
    song.save()
    return render(request, 'main/snippet_song_title.html', ctx)


def similars_view(request):
    """Get artist to review and new bands from ListenBrainz."""
    return render(request, 'main/partial_similars.html')


def similars_missing_albums_view(request):
    """Show a new album to get, else the best songs missing from owned albums, of the artist."""
    artist = get_review_artist(request.GET.get('reviewed'))
    ctx = {'artist': artist}

    # only plain dicts are cached, the artist row is read fresh on every render
    cache_key = f'artist_missing_songs_{artist.id}'
    if not settings.LISTENBRAINZ_TOKEN:
        ctx['error'] = 'Set LISTENBRAINZ_TOKEN in .env (free at listenbrainz.org/settings).'
        missing = {'album': None, 'songs': []}
    elif (missing := cache.get(cache_key)) is None:
        try:
            missing = get_missing_songs(artist)
            cache.set(cache_key, missing, timeout=3600 * 16)
        except httpx2.HTTPError as exc:
            logger.warning(
                f'⚠️ Fetching missing songs from ListenBrainz failed: artist={artist.name}, '
                f'error={exc}'
            )
            ctx['error'] = str(exc)
            missing = {'album': None, 'songs': []}
    ctx.update(missing)

    logger.info(
        f'🎵 Rendered artist missing songs: artist={artist.name}, '
        f'album={missing["album"] and missing["album"]["name"]}, songs={len(missing["songs"])}'
    )
    return render(request, 'main/snippet_similars_missing_albums.html', ctx)


def similars_recommended_view(request):
    """Show the recommended album as stored, then (on refresh) after fetching the next song's."""
    # the stored result renders straight away; its snippet then requests the refresh, so the
    # slow ListenBrainz call never holds up the page
    refresh = bool(request.GET.get('refresh'))
    if refresh:
        update_next_similar_song()
    # every fetch marks its seed song, even with zero results, so this moves on each update
    updated_at = Song.objects.aggregate(updated_at=Max('similars_at'))['updated_at']
    ctx = {
        'refreshed': refresh,
        'updated_at': updated_at,
        'progress': get_similars_progress(),
    }
    try:
        ctx['recommended'] = get_recommended_album()
    except httpx2.HTTPError as exc:
        logger.warning(f'⚠️ Fetching recommended album from ListenBrainz failed: error={exc}')
        ctx['error'] = str(exc)
        ctx['recommended'] = None

    logger.info(
        f'🎵 Rendered recommended album: refreshed={refresh}, found={bool(ctx["recommended"])}, '
        f'updated_at={updated_at}, progress={ctx["progress"]}'
    )
    return render(request, 'main/snippet_similars_recommended.html', ctx)


def similars_remove_artist(request, artist_slug):
    """Remove a recommended album by deleting all its artist's Similar records."""
    deleted, _ = Similar.objects.filter(artist_slug=artist_slug).delete()
    logger.info(f'🗑️ Removed recommended artist: artist_slug={artist_slug}, deleted={deleted}')
    return similars_recommended_view(request)


def similars_bad_albums(request):
    """List bad albums for removal."""
    # not cached: the query is cheap, and cached albums outlive their rows once removed from disk
    ctx = {
        'last_played': list_lowest_rated_albums(),
        'min_song_plays': BAD_ALBUM_MIN_SONG_PLAYS,
        'min_song_ratings': BAD_ALBUM_MIN_SONG_RATINGS,
    }

    response = render(request, 'main/snippet_similars_bad_albums.html', ctx)
    logger.info(f'📉 Rendered bad albums: albums_count={len(ctx["last_played"])}')
    return response


def similars_bad_artists(request):
    """List bad artists for removal."""
    ctx = {}
    refresh = request.GET.get('refresh')

    worst_artists_key = 'sim_worst_artists'
    if refresh == 'lp' or not (worst_artists := cache.get(worst_artists_key)):
        worst_artists = list_lowest_rated_artists(False)
        cache.set(worst_artists_key, worst_artists, timeout=3600 * 16)
    ctx['sim_worst_artists'] = worst_artists

    response = render(request, 'main/snippet_similars_bad_artists.html', ctx)
    return response
