from pathlib import Path

from django.conf import settings
from django.core.cache import cache
from django.db import models
from django.utils.http import urlencode
from unidecode import unidecode

from main import managers
from main.constants import BILLBOARD_CHOICES, GENRE_CHOICES, GENRE_HARD_ROCK


class Timestamp(models.Model):
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class Rank:
    @property
    def rank(self):
        """Get item rank as a percentile (1 = best, 99 = worst)."""
        from main.plays import RATINGS_WINDOW  # noqa: PLC0415  circular import

        cache_key = f'{self.__class__.__name__}_prank_{self.pk}'
        rank = cache.get(cache_key)

        if rank is None:
            total = self.__class__.objects.count()
            above = self.__class__.objects.filter(rating__gt=self.rating).count()
            percentile = (above / max(total - 1, 1)) * 98 + 1
            rank = min(round(percentile), 99)
            cache.set(cache_key, rank, timeout=RATINGS_WINDOW)

        return rank


class Artist(Timestamp, Rank):
    name = models.CharField(max_length=150, unique=True)
    slug = models.SlugField(unique=True)
    is_dirty = models.BooleanField(default=False)

    count_albums = models.IntegerField(default=0)
    count_songs = models.IntegerField(default=0)
    total_length = models.FloatField()
    count_played = models.IntegerField(default=0)
    played_at = models.DateTimeField(null=True, blank=True)
    avg_played_at = models.DateTimeField(null=True, blank=True)
    count_rated = models.IntegerField(default=0)
    rated_at = models.DateTimeField(null=True, blank=True)
    rating = models.FloatField(default=0)

    # classification
    genre = models.CharField(max_length=50, choices=GENRE_CHOICES, default=GENRE_HARD_ROCK)
    disco_at = models.DateTimeField(null=True, blank=True)

    # background photos: when fanart.tv was last asked (also when it had none), and how many
    # times one was shown, which picks the next in turn
    backgrounds_at = models.DateTimeField(null=True, blank=True)
    backgrounds_shown = models.IntegerField(default=0)

    def __str__(self):
        txt = f'<Artist-{self.id} {self.name}>'
        return unidecode(txt)

    @property
    def wiki_link(self) -> str:
        """Get wiki discography search link."""
        if self.slug == 'blink-182':
            return 'https://en.wikipedia.org/wiki/Blink-182'
        if self.slug == 'the-all-american-rejects':
            return 'https://en.wikipedia.org/wiki/The_All-American_Rejects'
        if self.slug == 'bush':
            return 'https://en.wikipedia.org/wiki/Bush_(British_band)'
        if self.slug == 'architects':
            return 'https://en.wikipedia.org/wiki/Architects_(British_band)'
        if self.slug == 'crossfade':
            return 'https://en.wikipedia.org/wiki/Crossfade_(American_band)'
        params = {
            'search': f'{self.name.replace("-", "_")}',
        }
        url = f'https://www.wikipedia.org/w/index.php?{urlencode(params)}'
        return url


class Album(Timestamp, Rank):
    artist = models.ForeignKey(Artist, on_delete=models.CASCADE, related_name='albums')
    is_dirty = models.BooleanField(default=False)
    name = models.CharField(max_length=150)
    slug = models.SlugField(unique=True)
    year = models.IntegerField()
    total_discs = models.IntegerField()
    total_tracks = models.IntegerField()

    # metadata
    count_songs = models.IntegerField(default=0)
    total_length = models.FloatField()
    count_played = models.IntegerField(default=0)
    played_at = models.DateTimeField(null=True, blank=True)
    avg_played_at = models.DateTimeField(null=True, blank=True)
    count_rated = models.IntegerField(default=0)
    rated_at = models.DateTimeField(null=True, blank=True)
    rating = models.FloatField(default=0)

    # classification
    genre = models.CharField(max_length=50, choices=GENRE_CHOICES, default=GENRE_HARD_ROCK)

    def __str__(self):
        txt = f'<Album-{self.id} {self.name} {self.artist.name}>'
        return unidecode(txt)


class Song(Timestamp, Rank):
    album = models.ForeignKey(Album, on_delete=models.CASCADE, related_name='songs')
    artist = models.ForeignKey(Artist, on_delete=models.CASCADE, related_name='songs')
    is_dirty = models.BooleanField(default=False)
    rel_path = models.CharField(max_length=255, unique=True)
    slug = models.SlugField(unique=True)
    name = models.CharField(max_length=150)
    disc_number = models.IntegerField()
    track_number = models.IntegerField()
    track_length = models.FloatField()

    # plays
    count_played = models.IntegerField(default=0)
    played_at = models.DateTimeField(null=True)

    # ratings
    count_rated = models.IntegerField(default=0)
    rated_at = models.DateTimeField(null=True)
    rating = models.FloatField(default=0)

    # classification
    genre = models.CharField(max_length=50, choices=GENRE_CHOICES, default=GENRE_HARD_ROCK)

    # metadata last read from the file; recheckmetadata skips files not modified since
    checked_at = models.DateTimeField(null=True, blank=True)

    # when last.fm was last asked for its similar songs, also when there were none
    similars_at = models.DateTimeField(null=True, blank=True)

    # managers
    objects = managers.SongManager()

    def __str__(self):
        """Get str."""
        txt = f'<Song-{self.id} {self.name} ~{self.artist.name}>'
        return unidecode(txt)

    def file_path(self) -> Path:
        """Get audio file path."""
        return settings.MUSIC_DIR / self.rel_path

    def file_exists(self) -> bool:
        """Checks if audio file exists and can be played."""
        return (settings.MUSIC_DIR / self.rel_path).is_file()


class History(Timestamp):
    song = models.ForeignKey(Song, on_delete=models.CASCADE, related_name='histories')
    played_at = models.DateTimeField(null=True)

    class Meta:
        ordering = ['-played_at']
        verbose_name_plural = 'Histories'

    def __str__(self):
        """Get str."""
        txt = f'<History-{self.id} {self.played_at:%Y-%m-%d} {self.song.name}>'
        return unidecode(txt)


class Rating(Timestamp):
    winner = models.ForeignKey(Song, on_delete=models.CASCADE, related_name='rating_winners')
    loser = models.ForeignKey(Song, on_delete=models.CASCADE, related_name='rating_losers')
    rated_at = models.DateTimeField()

    def __str__(self):
        """Get rating."""
        txt = f'<Rating-{self.id} {self.winner.name} >>> {self.loser.name}>'
        return unidecode(txt)


class Billboard(Timestamp):
    chart = models.CharField(max_length=250, choices=BILLBOARD_CHOICES)
    chart_at = models.DateTimeField()
    pos = models.IntegerField()
    img_src = models.CharField(max_length=250)
    artist_name = models.CharField(max_length=250)
    artist_slug = models.SlugField()
    album_name = models.CharField(max_length=250)
    album_slug = models.SlugField()
    last_week = models.IntegerField(null=True)
    peak_pos = models.IntegerField()
    wks_on_chart = models.IntegerField()

    # meta
    scraped_at = models.DateTimeField()
    finished = models.BooleanField(default=False)

    class Meta:
        unique_together = ['chart', 'artist_slug', 'album_slug']
        ordering = ['chart_at', 'pos']

    def __str__(self):
        txt = f'<Billboard-{self.id} {self.chart} {self.artist_name} {self.album_name}>'
        return unidecode(txt)


class Similar(Timestamp):
    """A ListenBrainz similar song by a new artist, recommended by a library song."""

    song = models.ForeignKey(Song, on_delete=models.CASCADE, related_name='similars')
    artist_name = models.CharField(max_length=250)
    artist_slug = models.SlugField(max_length=250)
    track_name = models.CharField(max_length=250)
    track_slug = models.SlugField(max_length=250)
    release_mbid = models.CharField(max_length=36, blank=True, default='')
    match = models.FloatField()
    playcount = models.BigIntegerField()
    score = models.FloatField()
    scraped_at = models.DateTimeField()

    class Meta:
        unique_together = ['song', 'artist_slug', 'track_slug']

    def __str__(self):
        txt = f'<Similar-{self.id} {self.song.name} => {self.artist_name} {self.track_name}>'
        return unidecode(txt)
