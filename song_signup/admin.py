from django.contrib import admin, messages
from django.contrib.admin.widgets import AdminTextareaWidget
from django.db.models.fields import BLANK_CHOICE_DASH
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html
from django.utils.safestring import mark_safe
from django.core.exceptions import ValidationError
from constance import config

from .models import (SongLyrics, SongRequest, Singer, GroupSongRequest, TicketOrder,
                     CurrentGroupSong, TriviaQuestion, TriviaResponse, Celebration, FilmingOptOut, Reaction
)
from .forms import SongRequestForm
from .tasks import get_lyrics
from .views import _get_peoples_choice_song_in_coronation

def set_solo_performed(modeladmin, request, queryset):
    for song in queryset:
        song.performance_time = timezone.now()
        song.save()
        Singer.ordering.calculate_positions()


def set_solo_not_performed(modeladmin, request, queryset):
    for song in queryset:
        song.performance_time = None
        song.save()
        Singer.ordering.calculate_positions()


set_solo_performed.short_description = 'Mark song as performed'
set_solo_performed.allowed_permissions = ['change']
set_solo_not_performed.short_description = 'Mark song as not performed'
set_solo_not_performed.allowed_permissions = ['change']


def set_solo_skipped(modeladmin, request, queryset):
    for song in queryset:
        song.skipped = True
        song.save()


def set_solo_unskipped(modeladmin, request, queryset):
    for song in queryset:
        song.skipped = False
        song.save()


set_solo_skipped.short_description = 'Mark song as skipped'
set_solo_skipped.allowed_permissions = ['change']
set_solo_unskipped.short_description = 'Mark song as unskipped'
set_solo_unskipped.allowed_permissions = ['change']


def set_peoples_choice(modeladmin, request, queryset):
    queryset.update(is_peoples_choice=True)


def unset_peoples_choice(modeladmin, request, queryset):
    queryset.update(is_peoples_choice=False)


set_peoples_choice.short_description = "Mark as people's choice"
set_peoples_choice.allowed_permissions = ['change']
unset_peoples_choice.short_description = "Unmark people's choice"
unset_peoples_choice.allowed_permissions = ['change']

def spotlight(modeladmin, request, queryset):
    if queryset.count() != 1:
        messages.error(request, "You can only spotlight a single song")
        return

    song = queryset.first()
    SongRequest.objects.set_spotlight(song)

spotlight.short_description = "Spotlight this song"
spotlight.allowed_permissions = ['change']

def set_standby(modeladmin, request, queryset):
    for song in queryset:
        song.standby = True
        song.save()
    Singer.ordering.calculate_positions()

set_standby.short_description = "Move to standby"
set_standby.allowed_permissions = ['change']

def unset_standby(modeladmin, request, queryset):
    for song in queryset:
        song.standby = False
        song.save()
    Singer.ordering.calculate_positions()

unset_standby.short_description = "Undo standby"
unset_standby.allowed_permissions = ['change']


def swap_places(modeladmin, request, queryset):
    songs = list(queryset)
    if len(songs) != 2:
        messages.error(request, "Select exactly two songs to swap")
        return

    if any(song.position is None for song in songs):
        messages.error(request, "Only songs in the setlist can swap places")
        return

    if any(song.singer.last_performance_time for song in songs):
        messages.error(request, "Only singers who haven't sung yet can swap places")
        return

    Singer.ordering.swap_first_cycle_places(songs[0].singer, songs[1].singer)

swap_places.short_description = "Swap places"
swap_places.allowed_permissions = ['change']


def force_lyrics_refresh(modeladmin, request, queryset):
    for song in queryset:
        get_lyrics.delay(song_id=song.id)

force_lyrics_refresh.short_description = "Force lyrics refresh"
force_lyrics_refresh.allowed_permissions = ['change']

def force_group_lyrics_refresh(modeladmin, request, queryset):
    for song in queryset:
        get_lyrics.delay(group_song_id=song.id)

force_group_lyrics_refresh.short_description = "Force lyrics refresh"
force_group_lyrics_refresh.allowed_permissions = ['change']

def prepare_group_song(modeladmin, request, queryset):
    if queryset.count() == 1:
        group_song = queryset.first()
        CurrentGroupSong.objects.all().delete()
        CurrentGroupSong.objects.create(group_song=group_song)


prepare_group_song.short_description = 'Prepare group song (Need to actually start it with button above)'
prepare_group_song.allowed_permissions = ['change']


def activate_question(modeladmin, request, queryset):
    if queryset.count() == 1:
        trivia_question = queryset.first()
        trivia_question.is_active = True
        trivia_question.save()

activate_question.short_description = 'Activate Trivia Question'
activate_question.allowed_permissions = ['change']

class NotYetPerformedFilter(admin.SimpleListFilter):
    title = 'Songs to Display'
    parameter_name = 'already_performed'

    def lookups(self, request, model_admin):
        return (
            ('standby', 'Standby'),
            ('not_scheduled', 'All Songs'),
        )

    def queryset(self, request, queryset):
        if self.value() == 'standby':
            return queryset.filter(standby=True)
        elif self.value() == 'not_scheduled':
            return queryset.all()
        else: # "Setlist"
            return queryset.filter(performance_time=None, position__isnull=False)

    def choices(self, changelist):
        """
        Change the default filter to be called "setlist"
        """
        yield {
            'selected': self.value() is None,
            'query_string': changelist.get_query_string(remove=[self.parameter_name]),
            'display': 'Setlist',
        }
        for lookup, title in self.lookup_choices:
            yield {
                'selected': self.value() == lookup,
                'query_string': changelist.get_query_string({self.parameter_name: lookup}),
                'display': title,
            }


SAVE_CUSTOM_LYRICS = "Save custom lyrics"
CLEAR_CUSTOM_LYRICS = "Clear custom lyrics"


class CustomLyricsWidget(AdminTextareaWidget):
    """
    The custom lyrics box, with buttons under it to save or clear the custom lyrics without scrolling down to the form's
    own Save. Save is the form's regular Save, so it is also what Enter in any field submits. Clear empties the box in
    the browser and submits as "save and continue editing", so the server sees it like the box emptied by hand.
    """
    def render(self, name, value, attrs=None, renderer=None):
        return format_html(
            '{}<div style="margin-top: 8px;">'
            '<input type="submit" name="_save" value="{}"> '
            '<input type="submit" name="_continue" value="{}" onclick="this.form.elements[\'{}\'].value = \'\';">'
            '</div>',
            super().render(name, value, attrs, renderer), SAVE_CUSTOM_LYRICS, CLEAR_CUSTOM_LYRICS, name
        )


class CustomLyricsAdminMixin:
    """
    Custom lyrics on a song's edit page. Saving them counts as choosing the song's default lyrics, so its "Set Default
    Lyrics" tick turns on. Clearing them leaves the song with no default: the tick turns off and none of the fetched
    lyrics stays default, since custom lyrics mean the fetched ones weren't good enough.
    Only a save that changes the custom lyrics box does any of this. Clicking a tick in the song list never does, since
    those ticks are saved without the box.
    """
    def get_fields(self, request, obj=None):
        # The custom lyrics box goes right under the performance time on the edit page
        fields = [field for field in super().get_fields(request, obj) if field != 'custom_lyrics']
        fields.insert(fields.index('performance_time') + 1, 'custom_lyrics')
        return fields

    def formfield_for_dbfield(self, db_field, request, **kwargs):
        if db_field.name == 'custom_lyrics':
            kwargs['widget'] = CustomLyricsWidget
        return super().formfield_for_dbfield(db_field, request, **kwargs)

    def save_model(self, request, obj, form, change):
        custom_lyrics_changed = 'custom_lyrics' in form.changed_data
        if custom_lyrics_changed:
            obj.default_lyrics = bool(obj.custom_lyrics)

        super().save_model(request, obj, form, change)

        if custom_lyrics_changed and not obj.custom_lyrics:
            # Custom lyrics were cleared: remove the default mark from all of the song's fetched lyrics
            obj.lyrics.update(default=False)


def lyrics_link(url, song):
    return format_html('<a href="{}">{}</a>', url, "Custom" if song.custom_lyrics else "Lyrics")


@admin.register(GroupSongRequest)
class GroupSongRequestAdmin(CustomLyricsAdminMixin, admin.ModelAdmin):
    list_display = (
        'display_id', 'lyrics', 'song_name', 'musical', 'suggested_by', 'type', 'default_lyrics', 'found_music',
        'get_request_time', 'get_performance_time'
    )
    list_filter = ('type',)
    list_editable = ('default_lyrics', 'found_music')
    actions = [prepare_group_song, force_group_lyrics_refresh]
    change_list_template = "admin/group_song_request_changelist.html"

    def display_id(self, obj):
        return obj.id
    display_id.short_description = "#"

    def changelist_view(self, request, extra_context=None):
        extra_context = extra_context or {}
        current_group_song = CurrentGroupSong.objects.first()
        if current_group_song:
            extra_context['group_song'] = current_group_song.group_song.song_name
            extra_context['is_active'] = current_group_song.is_active

        return super().changelist_view(request, extra_context=extra_context)

    def get_request_time(self, obj):
        return obj.request_time.astimezone(timezone.get_current_timezone()).strftime("%H:%M %p")

    get_request_time.short_description = 'Request Time'
    get_request_time.admin_order_field = 'request_time'

    def get_performance_time(self, obj):
        if obj.performance_time:
            return obj.performance_time.astimezone(timezone.get_current_timezone()).strftime("%H:%M %p")

        else:
            return None

    get_performance_time.short_description = 'Performance Time'
    get_performance_time.admin_order_field = 'performance_time'

    def lyrics(self, obj):
        return lyrics_link(reverse("group_lyrics", args=(obj.id,)), obj)

    lyrics.short_description = "Lyrics"

    ordering = ['request_time']

    class Media:
        js = ["js/admin-reload.js"]


@admin.register(SongRequest)
class SongRequestAdmin(CustomLyricsAdminMixin, admin.ModelAdmin):
    list_display = (
        'display_position', 'get_skipped', 'get_swapped', 'get_peoples_choice_sash', 'lyrics', 'get_singer', 'get_song', 'get_musical', 'get_partners', 'get_notes', 'get_to_alon',
        'default_lyrics', 'found_music', 'allows_filming', 'get_performance_time', 'get_request_time', 'get_initial_signup',
        'get_swapped_with',
    )
    list_filter = (NotYetPerformedFilter,)
    list_editable = ('default_lyrics', 'found_music')
    actions = [set_solo_performed, set_solo_skipped, spotlight, swap_places, set_standby,
               set_solo_not_performed, set_solo_unskipped, unset_standby, set_peoples_choice, unset_peoples_choice,
               force_lyrics_refresh]
    ordering = ['position']
    change_list_template = "admin/song_request_changelist.html"
    list_per_page = 500
    form = SongRequestForm

    def get_action_choices(self, request, default_choices=BLANK_CHOICE_DASH):
        """
        A line between the actions and their undos. Its value is empty, like the default choice, so it runs nothing.
        """
        choices = super().get_action_choices(request, default_choices)
        undos_start = next(i for i, (name, _) in enumerate(choices) if name == 'set_solo_not_performed')
        choices.insert(undos_start, ('', '──────────'))
        return choices

    def get_skipped(self, obj):
        if obj.skipped:
            return mark_safe('<img src="/static/img/admin/forward.png" style="height: 16px;" />')
    get_skipped.short_description = 'S'

    def _swapped_with(self, obj):
        """
        Who this song's singer swapped with, for the swap columns. Only their first cycle song gets it, not their later
        songs.
        """
        singer = obj.singer
        if singer and singer.swapped_with and obj == singer.first_cycle_song:
            return singer.swapped_with

    def get_swapped(self, obj):
        swapped_with = self._swapped_with(obj)
        if swapped_with:
            return format_html('<img src="/static/img/admin/swap.png" title="Swapped with {}" style="height: 16px;" />',
                               swapped_with)
    get_swapped.short_description = 'W'

    def get_swapped_with(self, obj):
        return self._swapped_with(obj)
    get_swapped_with.short_description = 'Swapped With'

    def get_peoples_choice_sash(self, obj):
        if obj.is_peoples_choice:
            return mark_safe('<img src="/static/peoples_choice/img/sash.png" alt="People\'s Choice" style="height: 30px;" />')
        return ''
    get_peoples_choice_sash.short_description = 'P'

    def changelist_view(self, request, extra_context=None):
        extra_context = extra_context or {}
        extra_context['new_singers_num'] = Singer.ordering.new_singers_num() + Singer.ordering.new_raffle_winners_num()
        extra_context['singers_num'] = len(Singer.ordering.active_singers()) + len(Singer.ordering.active_raffle_winners())
        extra_context['raffle_participants'] = len(Singer.ordering.active_raffle_participants())
        extra_context['group_songs_performed'] = GroupSongRequest.objects.num_performed()
        extra_context['group_songs_quota'] = config.EXPECTED_NUM_SONGS - len(
            Singer.ordering.active_singers()) - len(Singer.ordering.active_raffle_winners()) - config.TARGET_REPEAT_SINGERS
        extra_context['solo_songs_quota'] = extra_context['singers_num'] + config.TARGET_REPEAT_SINGERS
        extra_context['solo_songs_performed'] = SongRequest.objects.num_performed()
        extra_context['total_songs_performed'] = extra_context['group_songs_performed'] + extra_context['solo_songs_performed']
        extra_context['total_songs_quota'] = config.EXPECTED_NUM_SONGS


        current_group_song = CurrentGroupSong.objects.first()
        if current_group_song:
            extra_context['group_song'] = current_group_song.group_song.song_name
            extra_context['is_active'] = current_group_song.is_active

        active_question = TriviaQuestion.objects.filter(is_active=True).first()
        if active_question:
            extra_context['trivia_question'] = active_question

        spotlight_song = SongRequest.objects.get_spotlight()
        if spotlight_song:
            extra_context['spotlight'] = spotlight_song

        extra_context['coronation_song'] = _get_peoples_choice_song_in_coronation()

        return super().changelist_view(request, extra_context=extra_context)

    def has_delete_permission(self, request, obj=None):
        return False

    def get_request_time(self, obj):
        return obj.request_time.astimezone(timezone.get_current_timezone()).strftime("%H:%M %p")

    get_request_time.short_description = 'Request Time'
    get_request_time.admin_order_field = 'request_time'

    def get_singer(self, obj):
        return format_html(
            '<div style="width: 100px; white-space: normal; word-wrap: break-word;">{}</div>',
            obj.singer
        )
    get_singer.short_description = 'Singer'

    def get_song(self, obj):
        return format_html(
            '<div style="width: 100px; white-space: normal; word-wrap: break-word;">{}</div>',
            obj.song_name
        )
    get_song.short_description = 'Song'

    def get_musical(self, obj):
        return format_html(
            '<div style="width: 70px; white-space: normal; word-wrap: break-word;">{}</div>',
            obj.musical
        )
    get_musical.short_description = 'Musical'

    def get_notes(self, obj):
        return format_html(
            '<div style="width: 120px; white-space: normal; word-wrap: break-word;">{}</div>',
            obj.notes or ''
        )
    get_notes.short_description = 'Notes'

    def get_to_alon(self, obj):
        return format_html(
            '<div style="width: 120px; white-space: normal; word-wrap: break-word;">{}</div>',
            obj.to_alon or ''
        )

    get_to_alon.short_description = 'To Alon'

    def get_partners(self, obj):
        partners = ", ".join([f"{singer.first_name} {singer.last_name}" for singer in obj.partners.all()])
        return format_html(
            '<div style="width: 100px; white-space: normal; word-wrap: break-word;">{}</div>',
            partners or ''
        )

    get_partners.short_description = 'Partners'

    def get_initial_signup(self, obj):
        if not obj.singer.is_superuser:
            return obj.singer.date_joined.astimezone(timezone.get_current_timezone()).strftime("%H:%M %p")

    get_initial_signup.short_description = 'Initial Signup'
    get_initial_signup.admin_order_field = 'singer__date_joined'

    def get_performance_time(self, obj):
        if obj.performance_time:
            return obj.performance_time.astimezone(timezone.get_current_timezone()).strftime("%H:%M %p")

        else:
            return None

    get_performance_time.short_description = 'Performance Time'
    get_performance_time.admin_order_field = 'performance_time'

    def allows_filming(self, obj):
        return not obj.singer.no_image_upload

    allows_filming.short_description = 'Filming?'
    allows_filming.admin_order_field = 'allows_filming'
    allows_filming.boolean = True


    def lyrics(self, obj):
        return lyrics_link(reverse("lyrics", args=(obj.id,)), obj)

    lyrics.short_description = "Lyrics"

    def default_lyrics(self, obj):
        return obj.has_default_lyrics

    default_lyrics.short_description = "Set Default Lyrics"
    default_lyrics.admin_order_field = "has_default_lyrics"

    def display_position(self, obj):
        return obj.position
    display_position.short_description = "#"

    class Media:
        js = ["js/admin-reload.js"]


@admin.register(Singer)
class SingerAdmin(admin.ModelAdmin):
    list_display = ['username', 'date_joined', 'is_active', 'no_image_upload', 'ticket_order',
                    'is_audience', 'selfie_preview', 'get_songs', 'raffle_winner', 'raffle_participant']
    list_filter = ['is_audience', 'no_image_upload']
    # Changed only by the Swap places action
    readonly_fields = ['line_time', 'swapped_with']

    def selfie_preview(self, obj):
        if obj.selfie:
            return mark_safe(f'<img src="{obj.selfie.url}" width="100" height="100" />')
    selfie_preview.short_description = 'Selfie'

    def get_songs(self, obj):
        return [str(song.song_name) for song in obj.all_songs]
    get_songs.short_description = 'Songs'


@admin.register(FilmingOptOut)
class FilmingOptOutAdmin(admin.ModelAdmin):
    """
    Everyone who ever checked "Don't post videos of me", with their photo, grouped by event.
    Filled automatically on every DB reset. Open this while editing videos.
    """
    list_display = ['photo_preview', 'full_name', 'ticket_type', 'get_songs_performed', 'event_date',
                    'phone_number']
    # photo_preview is its own link to the full image, and a link inside the row link would nest anchors -
    # so the name is what opens the record.
    list_display_links = ['full_name']
    list_filter = ['event_date', 'is_audience']
    search_fields = ['full_name', 'event_date', 'phone_number', 'songs_performed']
    list_per_page = 200
    readonly_fields = ['photo_preview']
    fields = ['full_name', 'is_audience', 'event_date', 'event_sku', 'phone_number', 'photo', 'photo_preview',
              'songs_performed']

    def get_songs_performed(self, obj):
        return obj.songs_performed or '-'
    get_songs_performed.short_description = 'Songs'

    def photo_preview(self, obj):
        if obj.photo:
            return mark_safe(f'<a href="{obj.photo.url}" target="_blank">'
                             f'<img src="{obj.photo.url}" style="height: 200px; width: auto;" /></a>')
        return '-'
    photo_preview.short_description = 'Photo'

    def ticket_type(self, obj):
        return 'Audience' if obj.is_audience else 'Singer'
    ticket_type.short_description = 'Ticket'
    ticket_type.admin_order_field = 'is_audience'


@admin.register(SongLyrics)
class LyricsAdmin(admin.ModelAdmin):
    list_display = ['song_name', 'artist_name', 'default', 'url', 'link', 'song_request', 'group_song_request']
    list_filter = ('default', 'song_name')
    list_per_page = 500

    def link(self, obj):
        return mark_safe(f'<a href="{reverse("lyrics_by_id", args=(obj.id,))}">Link</a>')

    link.short_description = "Link"


@admin.register(TicketOrder)
class OrdersAdmin(admin.ModelAdmin):
    list_display = ['order_id', 'event_name', 'event_sku', 'num_tickets', 'ticket_type', 'customer_name',
                    'get_logged_in', 'phone_number']
    list_filter = ['event_sku']

    def get_logged_in(self, obj):
        return ', '.join(obj.logged_in_customers)
    get_logged_in.short_description = "Logged In"


@admin.register(CurrentGroupSong)
class CurrentGroupSongAdmin(admin.ModelAdmin):
    list_display = ['get_song_name', 'get_musical', 'get_suggested_by', 'is_active']

    def get_song_name(self, obj):
        return obj.group_song.song_name

    get_song_name.short_description = "Song Name"

    def get_musical(self, obj):
        return obj.group_song.musical

    get_musical.short_description = "Musical"

    def get_suggested_by(self, obj):
        return obj.group_song.suggested_by

    get_suggested_by.short_description = "Suggested By"

    class Media:
        js = ["js/admin-reload.js"]


@admin.register(TriviaQuestion)
class TriviaQuestionAdmin(admin.ModelAdmin):
    list_display = ['id', 'get_question', 'image_preview', 'get_answer_text', 'get_answer', 'notes', 'get_winner']
    actions = [activate_question]
    change_list_template = "admin/trivia_question_changelist.html"

    def get_question(self, obj):
        return str(obj)
    get_question.short_description = "Question"

    def get_winner(self, obj):
        return obj.winner
    get_winner.short_description = "Winner"

    def get_answer(self, obj):
        return obj.get_answer_display()
    get_answer.short_description = "Answer #"

    def get_answer_text(self, obj):
        return obj.answer_text
    get_answer_text.short_description = "Answer"

    def image_preview(self, obj):
        if obj.image:
            return mark_safe(f'<img src="{obj.image.url}" width="50" height="50" />')
    image_preview.short_description = 'Image'

    def changelist_view(self, request, extra_context=None):
        extra_context = extra_context or {}
        active_question = TriviaQuestion.objects.filter(is_active=True).first()
        if active_question:
            extra_context['active_question'] = active_question
            extra_context['winner'] = active_question.winner

        return super().changelist_view(request, extra_context=extra_context)

    class Media:
        js = ["js/admin-reload.js"]

from django.contrib import admin
from .models import TriviaResponse

class IsCorrectFilter(admin.SimpleListFilter):
    title = 'Right answer?'
    parameter_name = 'is_correct'

    def lookups(self, request, model_admin):
        return (
            ('correct', 'Correct Answers'),
            ('incorrect', 'Wrong Answers'),
        )

    def queryset(self, request, queryset):
        value = self.value()
        correct = []
        incorrect = []

        for response in queryset.all():
            if response.is_correct:
                correct.append(response.id)
            else:
                incorrect.append(response.id)
        if value == 'correct':
            return queryset.filter(pk__in=correct)
        elif value == 'incorrect':
            return queryset.filter(pk__in=incorrect)

@admin.register(TriviaResponse)
class TriviaResponseAdmin(admin.ModelAdmin):
    list_display = ['user', 'question', 'choice', 'get_timestamp', 'is_correct']
    list_filter = ['question', IsCorrectFilter]

    def is_correct(self, obj):
        return obj.is_correct
    is_correct.short_description = "Right answer?"
    is_correct.boolean = True

    def get_timestamp(self, obj):
        return obj.timestamp.astimezone(timezone.get_current_timezone()).strftime("%H:%M:%-S.%f")

    get_timestamp.short_description = 'Timestamp'
    get_timestamp.admin_order_field = 'timestamp'


@admin.register(Celebration)
class CelebrationAdmin(admin.ModelAdmin):
    list_display = ['order_id', 'event_date', 'customer_name', 'phone_number', 'celebrating']

    def get_queryset(self, request):
        # Only the current event's celebrations; reset_db keeps every event's rows
        return super().get_queryset(request).filter(event_sku=config.EVENT_SKU)

    def get_changeform_initial_data(self, request):
        return {'order_id': 0, 'event_sku': config.EVENT_SKU, 'event_date': config.PEOPLES_CHOICE_EVENT_DATE,
                **super().get_changeform_initial_data(request)}


class TextsOnlyFilter(admin.SimpleListFilter):
    title = 'Type'
    parameter_name = 'type'

    def lookups(self, request, model_admin):
        return (('texts', 'Texts only'),)

    def queryset(self, request, queryset):
        if self.value() == 'texts':
            return queryset.exclude(text='')
        return queryset


@admin.register(Reaction)
class ReactionAdmin(admin.ModelAdmin):
    list_display = ['song', 'user', 'emoji', 'text', 'created_at', 'displayed_at']
    list_filter = [('song', admin.RelatedOnlyFieldListFilter), TextsOnlyFilter]
    ordering = ['-created_at']

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
