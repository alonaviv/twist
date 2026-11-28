from django.core.management.base import BaseCommand, CommandError
from constance import config

from song_signup.models import (SongRequest, Singer, CurrentGroupSong, GroupSongRequest,
                                FilmingOptOut)


class Command(BaseCommand):
    help = ('Removes all non superusers and all song requests from the database. '
            "Celebrations stay; the admin shows the current event's. "
            'People who asked not to be filmed are recorded in FilmingOptOut first. '
            "Refuses to run if PEOPLES_CHOICE_EVENT_DATE isn't set.")

    def handle(self, *args, **options):
        event_date = getattr(config, 'PEOPLES_CHOICE_EVENT_DATE', '') or ''
        if not event_date:
            raise CommandError(
                "PEOPLES_CHOICE_EVENT_DATE is not set in config. Set it (e.g. '21.9.25') before resetting - "
                "it's needed to file tonight's filming opt-outs under the right event. Nothing was reset."
            )

        self._record_filming_opt_outs(event_date)

        SongRequest.objects.all().delete()
        Singer.objects.filter(is_superuser=False).delete()
        # Leave only our permanent group songs. If a group song was changed to one of our types (adding to the
        # permanent group, it does so without the original suggestor).
        CurrentGroupSong.objects.all().delete()
        GroupSongRequest.objects.filter(type='USER').delete()
        GroupSongRequest.objects.update(suggested_by='-', performance_time=None)

    def _record_filming_opt_outs(self, event_date):
        event_sku = getattr(config, 'EVENT_SKU', '') or ''

        num_recorded = 0
        for singer in Singer.objects.filter(is_superuser=False, no_image_upload=True).order_by('id'):
            performed_songs = singer.all_songs.filter(performance_time__isnull=False).order_by('performance_time')
            songs_performed = '; '.join(f"{song.song_name} ({song.musical})" for song in performed_songs)

            opt_out = FilmingOptOut(
                full_name=singer.get_full_name() or singer.username,
                is_audience=singer.is_audience,
                event_date=event_date,
                event_sku=event_sku,
                phone_number=singer.ticket_order.phone_number if singer.ticket_order else None,
                songs_performed=songs_performed,
            )
            if singer.selfie:
                # Point at the same stored file - no read, no write, so nothing here can fail.
                opt_out.photo = singer.selfie.name
            opt_out.save()
            num_recorded += 1

        self.stdout.write(f"Recorded {num_recorded} filming opt-out(s)")
