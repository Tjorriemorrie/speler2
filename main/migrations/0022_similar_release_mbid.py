from django.db import migrations, models


def drop_lastfm_similars(apps, schema_editor):
    """Last.fm rows carry no release to look the album up by, so every seed is fetched anew."""
    apps.get_model('main', 'Similar').objects.all().delete()
    apps.get_model('main', 'Song').objects.update(similars_at=None)


class Migration(migrations.Migration):
    dependencies = [
        ('main', '0021_artist_backgrounds'),
    ]

    operations = [
        migrations.AddField(
            model_name='similar',
            name='release_mbid',
            field=models.CharField(blank=True, default='', max_length=36),
        ),
        migrations.RunPython(drop_lastfm_similars, migrations.RunPython.noop),
    ]
