import logging
import math

from django.db.models import F
from django.utils import timezone

from main.lastfm_service import _owned_tracks, track_slug
from main.listenbrainz_service import get_artist_top_recordings, get_recording_listens, get_release
from main.models import Artist
from main.musicfiles import read_artist_mbid

logger = logging.getLogger(__name__)

# the best quarter of an album's tracks are its stand-outs (3 of a usual 12)
STAND_OUT_TRACKS_SHARE = 0.25
# the best missing songs whose album is looked up, and listed when all are on owned albums
MISSING_SONGS_CHECKED = 3
# fewer tracks is a single or an EP, not an album worth suggesting
MIN_ALBUM_TRACKS = 4


def _next_review_artist() -> Artist:
    """The artist reviewed longest ago, never reviewed first."""
    return Artist.objects.order_by(F('disco_at').asc(nulls_first=True), 'count_albums').first()


def get_review_artist(reviewed_id: str | None) -> Artist:
    """Get the artist to review, after sending the reviewed one to the back of the queue."""
    if reviewed_id:
        Artist.objects.filter(id=reviewed_id).update(disco_at=timezone.now())
        logger.info(f'🎵 Marked artist reviewed: artist_id={reviewed_id}')
    return _next_review_artist()


def get_stand_out_tracks(artist_name: str, album: dict, owned: set[str]) -> list[dict]:
    """Get the best quarter of the album's tracks by listens, best first, without owned slugs."""
    tracks = {}
    for track_name, recording_mbid in album['tracks']:
        tracks.setdefault(track_slug(track_name), (track_name, recording_mbid))
    shown = math.ceil(len(tracks) * STAND_OUT_TRACKS_SHARE)
    kept = [(name, mbid) for slug, (name, mbid) in tracks.items() if slug not in owned]
    listens = get_recording_listens([mbid for _, mbid in kept])
    kept = sorted(
        ({'name': name, 'playcount': listens.get(mbid, 0)} for name, mbid in kept),
        key=lambda track: track['playcount'],
        reverse=True,
    )[:shown]
    logger.info(
        f'🎵 Picked album tracks: artist={artist_name}, album={album["name"]}, '
        f'tracks={len(tracks)}, kept={len(kept)}'
    )
    return kept


def get_missing_songs(artist: Artist) -> dict:
    """Suggest the album of the first best missing song not owned, else those missing songs.

    The album comes with that song and the next best of its stand-out tracks not owned, up to
    MISSING_SONGS_CHECKED in all. When every checked song is on an owned album, those songs are
    listed with their albums instead. A song on no album or on one under MIN_ALBUM_TRACKS is
    checked but not listed.
    """
    song = next((s for s in artist.songs.all() if s.file_exists()), None)
    if not (mbid := read_artist_mbid(song) if song else None):
        logger.info(f'🎵 No MusicBrainz id in the tags, nothing to suggest: artist={artist.name}')
        return {'album': None, 'songs': []}
    owned_albums = {track_slug(album) for album in artist.albums.values_list('name', flat=True)}
    owned_tracks = {slug for _, slug in _owned_tracks({artist.slug})}

    songs = []
    checked = set()
    for top in get_artist_top_recordings(mbid):
        slug = track_slug(top['name'])
        if slug in owned_tracks or slug in checked:
            continue
        checked.add(slug)
        song = {'name': top['name'], 'playcount': top['listens']}
        if not top['release_mbid']:
            logger.info(f'🎵 Skipped song without album: artist={artist.name}, song={top["name"]}')
        elif track_slug(top['release_name']) in owned_albums:
            songs.append({**song, 'album': top['release_name']})
        elif len((album := get_release(top['release_mbid']))['tracks']) < MIN_ALBUM_TRACKS:
            logger.info(
                f'🎵 Skipped short album: artist={artist.name}, album={album["name"]}, '
                f'tracks={len(album["tracks"])}'
            )
        else:
            others = get_stand_out_tracks(artist.name, album, owned_tracks | {slug})
            tracks = [song, *others][:MISSING_SONGS_CHECKED]
            logger.info(f'🎵 Suggested new album: artist={artist.name}, album={album["name"]}')
            return {
                'album': {'name': album['name'], 'url': album['url'], 'tracks': tracks},
                'songs': [],
            }
        if len(checked) == MISSING_SONGS_CHECKED:
            break
    logger.info(f'🎵 Suggested songs on owned albums: artist={artist.name}, songs={len(songs)}')
    return {'album': None, 'songs': songs}
