"""ListenBrainz and MusicBrainz calls, returning plain data; logic built on them lives elsewhere.

Everything is looked up by MusicBrainz id, which Picard writes into every file's tags.
"""

import logging
import time

import httpx2
from django.conf import settings

logger = logging.getLogger(__name__)

LISTENBRAINZ_API = 'https://api.listenbrainz.org/1'
LISTENBRAINZ_LABS = 'https://labs.api.listenbrainz.org'
MUSICBRAINZ_API = 'https://musicbrainz.org/ws/2'
# the session based similarity listenbrainz.org uses itself; it gives up to 100 songs
SIMILAR_RECORDINGS_ALGORITHM = (
    'session_based_days_9000_session_300_contribution_5_threshold_15_limit_50_skip_30'
)
# musicbrainz often answers 503 "busy" with Retry-After: 1
MUSICBRAINZ_ATTEMPTS = 3
TIMEOUT = 30
# both ask for an agent naming the app and a contact
USER_AGENT = f'Speler/2.0 (https://github.com/Tjorriemorrie/speler2) httpx2/{httpx2.__version__}'
# both hosts drop fresh TLS handshakes at random (SSL UNEXPECTED_EOF, up to 7 in 10 from here),
# so connects are retried; the shared client also reuses open connections
CONNECT_RETRIES = 5
CLIENT = httpx2.Client(transport=httpx2.HTTPTransport(retries=CONNECT_RETRIES))


def _listenbrainz_headers() -> dict:
    """The agent, plus the user token: top recordings for an artist refuses calls without it."""
    headers = {'User-Agent': USER_AGENT}
    if settings.LISTENBRAINZ_TOKEN:
        headers['Authorization'] = f'Token {settings.LISTENBRAINZ_TOKEN}'
    return headers


def get_similar_recordings(recording_mbid: str) -> list[dict]:
    """Get the songs listened to in the same sessions as this one, most similar first.

    An unknown recording has none. A song without a recording id is left out: it has no listens
    to ask for, and the popularity call rejects the whole batch over one null id.
    """
    response = CLIENT.get(
        f'{LISTENBRAINZ_LABS}/similar-recordings/json',
        params={'recording_mbids': recording_mbid, 'algorithm': SIMILAR_RECORDINGS_ALGORITHM},
        headers={'User-Agent': USER_AGENT},
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    similar = [
        {
            'recording_mbid': item['recording_mbid'],
            'name': item['recording_name'],
            'artist': item['artist_credit_name'],
            'release_mbid': item['release_mbid'] or '',
            'score': item['score'],
        }
        for item in response.json()
        if item['recording_mbid']
    ]
    logger.info(f'🎵 Fetched similar recordings: mbid={recording_mbid}, count={len(similar)}')
    return similar


def get_recording_listens(recording_mbids: list[str]) -> dict[str, int]:
    """Get each recording's listen count; one without listens has 0."""
    if not recording_mbids:
        return {}
    response = CLIENT.post(
        f'{LISTENBRAINZ_API}/popularity/recording',
        json={'recording_mbids': recording_mbids},
        headers=_listenbrainz_headers(),
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    listens = {item['recording_mbid']: item['total_listen_count'] or 0 for item in response.json()}
    logger.info(f'🎵 Fetched recording listens: count={len(listens)}')
    return listens


def get_artist_top_recordings(artist_mbid: str) -> list[dict]:
    """Get the artist's most listened songs with the release each is on, best first."""
    response = CLIENT.get(
        f'{LISTENBRAINZ_API}/popularity/top-recordings-for-artist/{artist_mbid}',
        headers=_listenbrainz_headers(),
        timeout=TIMEOUT,
    )
    response.raise_for_status()
    top = [
        {
            'name': item['recording_name'],
            'listens': item['total_listen_count'] or 0,
            'release_name': item['release_name'] or '',
            'release_mbid': item['release_mbid'] or '',
        }
        for item in response.json()
    ]
    logger.info(f'🎵 Fetched artist top recordings: mbid={artist_mbid}, count={len(top)}')
    return top


def get_release(release_mbid: str) -> dict:
    """Get the release's name, ListenBrainz album url and tracks as (name, recording mbid)."""
    for attempt in range(1, MUSICBRAINZ_ATTEMPTS + 1):
        response = CLIENT.get(
            f'{MUSICBRAINZ_API}/release/{release_mbid}',
            params={'fmt': 'json', 'inc': 'recordings+release-groups'},
            headers={'User-Agent': USER_AGENT},
            timeout=TIMEOUT,
        )
        if response.status_code != httpx2.codes.SERVICE_UNAVAILABLE or (
            attempt == MUSICBRAINZ_ATTEMPTS
        ):
            break
        logger.info(f'🎵 MusicBrainz busy, retrying: mbid={release_mbid}, attempt={attempt}')
        time.sleep(int(response.headers.get('Retry-After', 1)))
    response.raise_for_status()
    data = response.json()
    tracks = [
        (track['title'], track['recording']['id'])
        for medium in data['media']
        for track in medium.get('tracks', [])
    ]
    logger.info(f'🎵 Fetched release: mbid={release_mbid}, tracks={len(tracks)}')
    return {
        'name': data['title'],
        'url': f'https://listenbrainz.org/album/{data["release-group"]["id"]}/',
        'tracks': tracks,
    }
