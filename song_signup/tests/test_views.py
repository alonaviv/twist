from urllib.parse import urlparse, parse_qs
from constance.test import override_config
from django.forms import MultiWidget
from django.forms.models import model_to_dict
from django.http import HttpResponse
from django.test import TestCase, Client, TransactionTestCase
from django.urls import reverse
from django.core.files.storage import default_storage
from freezegun import freeze_time
from mock import patch
from django.core.files import File
import glob
import os
import filecmp
from song_signup.admin import SAVE_CUSTOM_LYRICS, CLEAR_CUSTOM_LYRICS
from song_signup.tasks import GeniusApiParser, GeniusExaParser, LyricsResult, get_lyrics_for_provider
from song_signup.views import _get_current_song, _sort_lyrics


from song_signup.models import (
    Singer, TicketOrder,
    CurrentGroupSong, GroupSongRequest,
    SongRequest, SongLyrics, TriviaQuestion, SING_SKU, ATTN_SKU
)
from song_signup.tests.utils_for_tests import (
    EVENT_SKU,
    PASSCODE,
    create_order,
    create_singers,
    get_song_basic_data,
    remove_keys,
    get_json,
    add_songs_to_singer,
    add_songs_to_singers,
    set_performed,
    get_song_str,
    get_singer_str,
    set_skipped,
    set_unskipped,
    add_partners,
    add_current_group_song,
    get_song,
    get_singer,
    get_audience,
    song_exists, login_singer, login_audience,
    remove_keys_list,
    get_audience_str,
    create_audience,
    select_trivia_answer,
    TEST_START_TIME,
    end_group_song,
    participate_in_raffle,
    unparticipate_in_raffle
)
from twist.utils import format_commas

evening_started = override_config(PASSCODE=PASSCODE, EVENT_SKU=EVENT_SKU)

SINGER_FIELDS = ['id', 'first_name', 'last_name', 'is_superuser']

class TestViews(TransactionTestCase):
    def _assert_user_error(self, response, msg=None, status=None):
        if not msg:
            msg = "An unexpected error occurred (you can blame Alon..) Refreshing the page might help"
        if not status:
            status = 400
        self.assertEqual(response.status_code, status)
        self.assertJSONEqual(response.content, {'error': msg})


@evening_started
class TestLogin(TestViews):
    def test_singer_redirect(self):
        login_singer(self)
        response = self.client.get(reverse('login'))
        self.assertRedirects(response, reverse('home'))

    def test_audience_redirect(self):
        login_audience(self)
        response = self.client.get(reverse('login'))
        self.assertRedirects(response, reverse('home'))

    def test_not_logged_in(self):
        response = self.client.get(reverse('login'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'song_signup/login.html')

    def test_invalid_ticket_type(self):
        response = self.client.post(reverse('login'), {'ticket-type': 'unexpected_error',
                                                       'first-name': 'John', 'last-name': 'Doe', 'passcode': 'dev',
                                                       'order-id': '123456'
                                                        })
        self._assert_user_error(response, 'Invalid ticket type')

    def test_wrong_passcode_singer(self):
        response = self.client.post(reverse('login'), {
            'ticket-type': ['singer'],
            'first-name': ['John'],
            'last-name': ['Doe'],
            'passcode': ['wrong_passcode'],
            'order-id': ['123456']
        })
        self._assert_user_error(response, "Wrong passcode - Shani will reveal tonight's passcode at the event")

    def test_wrong_passcode_audience(self):
        response = self.client.post(reverse('login'), {
            'ticket-type': ['audience'],
            'first-name': ['John'],
            'last-name': ['Doe'],
            'passcode': ['wrong_passcode'],
            'order-id': '12345'
        })
        self._assert_user_error(response, "Wrong passcode - Shani will reveal tonight's passcode at the event")

    def test_no_order_id(self):
        response = self.client.post(reverse('login'), {
            'ticket-type': ['singer'],
            'first-name': ['Jane'],
            'last-name': ['Doe'],
            'passcode': [PASSCODE],
            'order-id': ['']
        })
        self.assertEqual(response.status_code, 400)
        self._assert_user_error(response, "We can't find a singer ticket with that order number. "
                                          "Maybe you have a typo? The number appears in the title of the tickets email")

    def test_wrong_order_id(self):
        response = self.client.post(reverse('login'), {
            'ticket-type': ['singer'],
            'first-name': ['Jane'],
            'last-name': ['Doe'],
            'passcode': [PASSCODE],
            'order-id': ['4312']
        })
        self.assertEqual(response.status_code, 400)
        self._assert_user_error(response, "We can't find a singer ticket with that order number. "
                                          "Maybe you have a typo? The number appears in the title of the tickets email")

    def test_wrong_order_id_audience(self):
        response = self.client.post(reverse('login'), {
            'ticket-type': ['audience'],
            'first-name': ['Jane'],
            'last-name': ['Doe'],
            'passcode': [PASSCODE],
            'order-id': ['4312']
        })
        self.assertEqual(response.status_code, 400)
        self._assert_user_error(response, "We can't find an audience ticket with that order number. "
                                          "Maybe you have a typo? The number appears in the title of the tickets email")

    def test_bad_order_id(self):
        response = self.client.post(reverse('login'), {
            'ticket-type': ['singer'],
            'first-name': ['Jane'],
            'last-name': ['Doe'],
            'passcode': [PASSCODE],
            'order-id': ['4312awlekj']
        })
        self.assertEqual(response.status_code, 400)
        self._assert_user_error(response, "We can't find a singer ticket with that order number. "
                                          "Maybe you have a typo? The number appears in the title of the tickets email")

    def test_singer_valid_login(self):
        order = create_order(num_tickets=1,ticket_type=SING_SKU, order_id=12345)
        response = self.client.post(reverse('login'), {
            'ticket-type': ['singer'],
            'first-name': ['Valid'],
            'last-name': ['Singer'],
            'passcode': [PASSCODE],
            'order-id': ['12345']
        })
        self.assertEqual(response.status_code, 200)
        new_singer = Singer.objects.get(username='valid_singer')
        self.assertIsNotNone(new_singer)
        self.assertTrue(new_singer.is_active)
        self.assertFalse(new_singer.no_image_upload)
        self.assertFalse(new_singer.is_staff)
        self.assertEqual(new_singer.ticket_order, order)

    def test_audience_valid_login(self):
        order = create_order(num_tickets=1, ticket_type=ATTN_SKU, order_id=12345)
        response = self.client.post(reverse('login'), {
            'ticket-type': ['audience'],
            'first-name': ['Valid'],
            'last-name': ['Audience'],
            'passcode': [PASSCODE],
            'order-id': ['12345']
        })
        self.assertEqual(response.status_code, 200)
        new_audience = Singer.objects.get(username='valid_audience')
        self.assertIsNotNone(new_audience)
        self.assertTrue(new_audience.is_active)
        self.assertTrue(new_audience.is_audience)
        self.assertEqual(new_audience.ticket_order, order)
        self.assertFalse(new_audience.is_staff)

    def test_singer_upload_image(self):
        test_img_path = 'song_signup/tests/test_img.png'
        order = create_order(num_tickets=1, ticket_type=SING_SKU, order_id=12345)
        with open(test_img_path, 'rb') as image:
            response = self.client.post(reverse('login'), {
                'ticket-type': ['singer'],
                'first-name': ['Valid'],
                'last-name': ['Singer'],
                'passcode': [PASSCODE],
                'order-id': ['12345'],
                'upload-image': image
            })

        self.assertEqual(response.status_code, 200)
        singer = Singer.objects.get(username='valid_singer')
        self.assertTrue(filecmp.cmp(test_img_path, singer.selfie.path))

    def test_singer_upload_selfie(self):
        test_img_path = 'song_signup/tests/test_img.png'
        order = create_order(num_tickets=1, ticket_type=SING_SKU, order_id=12345)
        with open(test_img_path, 'rb') as image:
            response = self.client.post(reverse('login'), {
                'ticket-type': ['singer'],
                'first-name': ['Valid'],
                'last-name': ['Singer'],
                'passcode': [PASSCODE],
                'order-id': ['12345'],
                'upload-selfie': image
            })

        self.assertEqual(response.status_code, 200)
        singer = Singer.objects.get(username='valid_singer')
        self.assertTrue(filecmp.cmp(test_img_path, singer.selfie.path))

    def test_existing_singer_upload_selfie(self):
        order = create_order(num_tickets=1, ticket_type=SING_SKU, order_id=12345)
        Singer.objects.create_user(
            username="valid_singer",
            first_name="Valid",
            last_name="Singer",
            is_staff=False,
            is_audience=False,
            ticket_order=order,
        )
        test_img_path = 'song_signup/tests/test_img.png'
        with open(test_img_path, 'rb') as image:
            response = self.client.post(reverse('login'), {
                'ticket-type': ['singer'],
                'first-name': ['Valid'],
                'last-name': ['Singer'],
                'passcode': [PASSCODE],
                'order-id': ['12345'],
                'logged-in': ['on'],
                'upload-selfie': image
            })

        self.assertEqual(response.status_code, 200)
        singer = Singer.objects.get(username='valid_singer')
        self.assertTrue(filecmp.cmp(test_img_path, singer.selfie.path))

    def test_existing_audience_upload_selfie(self):
        order = create_order(num_tickets=1, ticket_type=ATTN_SKU, order_id=12345)
        Singer.objects.create_user(
            username="valid_audience",
            first_name="Valid",
            last_name="Audience",
            is_staff=False,
            is_audience=True,
            ticket_order=order,
        )
        test_img_path = 'song_signup/tests/test_img.png'
        with open(test_img_path, 'rb') as image:
            response = self.client.post(reverse('login'), {
                'ticket-type': ['audience'],
                'first-name': ['Valid'],
                'last-name': ['Audience'],
                'passcode': [PASSCODE],
                'order-id': ['12345'],
                'logged-in': ['on'],
                'upload-selfie': image
            })

        self.assertEqual(response.status_code, 200)
        singer = Singer.objects.get(username='valid_audience')
        self.assertTrue(filecmp.cmp(test_img_path, singer.selfie.path))

    def test_audience_upload_image(self):
        test_img_path = 'song_signup/tests/test_img.png'
        order = create_order(num_tickets=1, ticket_type=ATTN_SKU, order_id=12345)
        with open(test_img_path, 'rb') as image:
            response = self.client.post(reverse('login'), {
                'ticket-type': ['audience'],
                'first-name': ['Valid'],
                'last-name': ['Audience'],
                'passcode': [PASSCODE],
                'order-id': ['12345'],
                'upload-image': image
            })

        self.assertEqual(response.status_code, 200)
        audience = Singer.objects.get(username='valid_audience')
        self.assertTrue(filecmp.cmp(test_img_path, audience.selfie.path))

    def test_audience_upload_selfie(self):
        test_img_path = 'song_signup/tests/test_img.png'
        order = create_order(num_tickets=1, ticket_type=ATTN_SKU, order_id=12345)
        with open(test_img_path, 'rb') as image:
            response = self.client.post(reverse('login'), {
                'ticket-type': ['audience'],
                'first-name': ['Valid'],
                'last-name': ['Audience'],
                'passcode': [PASSCODE],
                'order-id': ['12345'],
                'upload-selfie': image
            })

        self.assertEqual(response.status_code, 200)
        audience = Singer.objects.get(username='valid_audience')
        self.assertTrue(filecmp.cmp(test_img_path, audience.selfie.path))

    def test_party_login(self):
        order = create_order(num_tickets=2, ticket_type=ATTN_SKU, order_id=12345)
        order = create_order(num_tickets=2, ticket_type=SING_SKU, order_id=12345)
        # First audience
        response = self.client.post(reverse('login'), {
            'ticket-type': ['audience'],
            'first-name': ['Valid'],
            'last-name': ['Audience1'],
            'passcode': [PASSCODE],
            'order-id': ['12345']
        })
        self.assertEqual(response.status_code, 200)
        new_audience = Singer.objects.get(username='valid_audience1')
        self.client.logout()

        # First singer
        response = self.client.post(reverse('login'), {
            'ticket-type': ['singer'],
            'first-name': ['Valid'],
            'last-name': ['Singer1'],
            'passcode': [PASSCODE],
            'order-id': ['12345']
        })
        self.assertEqual(response.status_code, 200)
        new_audience = Singer.objects.get(username='valid_singer1')
        self.client.logout()

        # Second audience
        response = self.client.post(reverse('login'), {
            'ticket-type': ['audience'],
            'first-name': ['Valid'],
            'last-name': ['Audience2'],
            'passcode': [PASSCODE],
            'order-id': ['12345']
        })
        self.assertEqual(response.status_code, 200)
        new_audience = Singer.objects.get(username='valid_audience2')
        self.client.logout()

        # Second singer
        response = self.client.post(reverse('login'), {
            'ticket-type': ['singer'],
            'first-name': ['Valid'],
            'last-name': ['Singer2'],
            'passcode': [PASSCODE],
            'order-id': ['12345']
        })
        self.assertEqual(response.status_code, 200)
        new_audience = Singer.objects.get(username='valid_singer2')
        self.client.logout()

        # Singer depleted
        response = self.client.post(reverse('login'), {
            'ticket-type': ['singer'],
            'first-name': ['Jane'],
            'last-name': ['Doe'],
            'passcode': [PASSCODE],
            'order-id': ['12345']
        })
        self.assertEqual(response.status_code, 400)
        self._assert_user_error(response, "Sorry, looks like all ticket holders for this order number already "
                                          "logged in. Are you sure your ticket is of type 'singer'?")

        # Audience depleted
        response = self.client.post(reverse('login'), {
            'ticket-type': ['audience'],
            'first-name': ['Jane'],
            'last-name': ['Doe'],
            'passcode': [PASSCODE],
            'order-id': ['12345']
        })
        self.assertEqual(response.status_code, 400)
        self._assert_user_error(response, "Sorry, looks like all ticket holders for this order number already "
                                          "logged in. Are you sure your ticket is of type 'audience'?")

    def test_hebrew_singer_valid_login(self):
        create_order(num_tickets=1, ticket_type=SING_SKU, order_id=12345)
        response = self.client.post(reverse('login'), {
            'ticket-type': ['singer'],
            'first-name': ['זמר'],
            'last-name': ['בעברית'],
            'passcode': [PASSCODE],
            'order-id': ['12345'],
            'no-upload': ['on']
        })
        self.assertEqual(response.status_code, 200)
        new_singer = Singer.objects.get(username='זמר_בעברית')
        self.assertIsNotNone(new_singer)
        self.assertTrue(new_singer.is_active)
        self.assertTrue(new_singer.no_image_upload)

    def test_lowcase_singer_valid_login(self):
        create_order(num_tickets=1, ticket_type=SING_SKU, order_id=12345)
        response = self.client.post(reverse('login'), {
            'ticket-type': ['singer'],
            'first-name': ['lowcase'],
            'last-name': ['person'],
            'passcode': [PASSCODE],
            'order-id': ['12345']
        })
        self.assertEqual(response.status_code, 200)
        new_singer = Singer.objects.get(username='lowcase_person')
        self.assertIsNotNone(new_singer)
        self.assertTrue(new_singer.is_active)
        self.assertEqual((new_singer.first_name, new_singer.last_name), ('Lowcase', 'Person'))

    def test_additional_singer_valid_login(self):
        order = create_order(num_tickets=2, ticket_type=SING_SKU, order_id=12345)
        create_singers(1, order=order)

        response = self.client.post(reverse('login'), {
            'ticket-type': ['singer'],
            'first-name': ['Valid'],
            'last-name': ['Singer'],
            'passcode': [PASSCODE],
            'order-id': ['12345']
        })
        self.assertEqual(response.status_code, 200)

    def test_additional_audience_valid_login(self):
        order = create_order(num_tickets=2, ticket_type=ATTN_SKU, order_id=4321)
        create_singers(1, order=order)

        response = self.client.post(reverse('login'), {
            'ticket-type': ['audience'],
            'first-name': ['Second'],
            'last-name': ['Audience'],
            'passcode': [PASSCODE],
            'order-id': ['4321']
        })
        self.assertEqual(response.status_code, 200)

    def test_additional_wrong_ticket_type(self):
        order = create_order(num_tickets=2, ticket_type=ATTN_SKU, order_id=4321)
        create_singers(1, order=order)

        response = self.client.post(reverse('login'), {
            'ticket-type': ['singer'],
            'first-name': ['Second'],
            'last-name': ['Audience'],
            'passcode': [PASSCODE],
            'order-id': ['4321']
        })
        self._assert_user_error(response, "We can't find a singer ticket with that order number. "
                                          "Maybe you have a typo? The number appears in the title of the tickets email")

    def test_singer_depleted_ticket(self):
        order = create_order(num_tickets=2, ticket_type=SING_SKU, order_id=12345)
        create_singers(2, order=order)

        response = self.client.post(reverse('login'), {
            'ticket-type': ['singer'],
            'first-name': ['Valid'],
            'last-name': ['Singer'],
            'passcode': [PASSCODE],
            'order-id': ['12345']
        })
        self._assert_user_error(response, "Sorry, looks like all ticket holders for this order number already "
                                          "logged in. Are you sure your ticket is of type 'singer'?")

    def test_audience_depleted_ticket(self):
        order = create_order(num_tickets=2, ticket_type=ATTN_SKU, order_id=12345)
        create_singers(2, order=order)

        response = self.client.post(reverse('login'), {
            'ticket-type': ['audience'],
            'first-name': ['Additional'],
            'last-name': ['Audience'],
            'passcode': [PASSCODE],
            'order-id': ['12345']
        })
        self._assert_user_error(response, "Sorry, looks like all ticket holders for this order number already "
                                          "logged in. Are you sure your ticket is of type 'audience'?")

    def test_singer_logged_in_box(self):
        user = login_singer(self)
        user.is_active = False
        user.save()

        response = self.client.post(reverse('login'), {
            'ticket-type': ['singer'],
            'first-name': [user.first_name],
            'last-name': [user.last_name],
            'passcode': [PASSCODE],
            'order-id': [user.ticket_order.order_id],
            'logged-in': ['on']
        })
        self.assertEqual(response.status_code, 200)

        user.refresh_from_db()
        self.assertTrue(user.is_active)

    def test_singer_already_exists(self):
        user = login_singer(self)
        user.is_active = False
        user.save()

        response = self.client.post(reverse('login'), {
            'ticket-type': ['singer'],
            'first-name': [user.first_name],
            'last-name': [user.last_name],
            'passcode': [PASSCODE],
            'order-id': [user.ticket_order.order_id],
        })
        self._assert_user_error(response,
                "The name that you're trying to login with already exists. Did you already "
                "login with us tonight? If so, check the box below.")

    def test_audience_already_exists(self):
        user = login_audience(self)
        user.is_active = False
        user.save()

        response = self.client.post(reverse('login'), {
            'ticket-type': ['audience'],
            'first-name': [user.first_name],
            'last-name': [user.last_name],
            'passcode': [PASSCODE],
            'order-id': [user.ticket_order.order_id],
        })
        self._assert_user_error(response,
                                "The name that you're trying to login with already exists. Did you already "
                                "login with us tonight? If so, check the box below.")

    def test_audience_logged_in_box(self):
        user = login_audience(self)
        user.is_active = False
        user.save()

        response = self.client.post(reverse('login'), {
            'ticket-type': ['audience'],
            'first-name': [user.first_name],
            'last-name': [user.last_name],
            'passcode': [PASSCODE],
            'logged-in': ['on'],
            'order-id': [user.ticket_order.order_id],
        })
        self.assertEqual(response.status_code, 200)

        user.refresh_from_db()
        self.assertTrue(user.is_active)

    def test_new_singer_logged_in_box(self):
        response = self.client.post(reverse('login'), {
            'ticket-type': ['singer'],
            'first-name': ["doesn't"],
            'last-name': ['exist'],
            'passcode': [PASSCODE],
            'order-id': ['12345'],
            'logged-in': ['on']
        })
        self._assert_user_error(response, "The name that you logged in with previously does not match your current one")

    def test_new_audience_logged_in_box(self):
        response = self.client.post(reverse('login'), {
            'ticket-type': ['audience'],
            'first-name': ["doesn't"],
            'last-name': ['exist'],
            'passcode': [PASSCODE],
            'logged-in': ['on'],
            'order-id': '12345'
        })
        self._assert_user_error(response, "The name that you logged in with previously does not match your current one")

    def test_login_logout_login(self):
        create_order(num_tickets=1, ticket_type=SING_SKU, order_id=12345)
        self.client.post(reverse('login'), {
            'ticket-type': ['singer'],
            'first-name': ['Valid'],
            'last-name': ['Singer'],
            'passcode': [PASSCODE],
            'order-id': ['12345']
        })
        response = self.client.post(reverse('add_song_request'), {
            'song-name': ["defying gravity"],
            'musical': ['wicked'],
            'notes': ['']
        })
        singer = Singer.objects.get(first_name='Valid', last_name='Singer')
        all_songs = SongRequest.objects.filter(position__isnull=False).order_by('position')
        self.assertEqual([song.song_name for song in all_songs], ['Defying Gravity'])

        self.client.get(reverse('logout'))
        all_songs = SongRequest.objects.filter(position__isnull=False).order_by('position')
        self.assertEqual([song.song_name for song in all_songs], [])

        response = self.client.post(reverse('login'), {
            'ticket-type': ['singer'],
            'first-name': ['Valid'],
            'last-name': ['Singer'],
            'passcode': [PASSCODE],
            'order-id': ['12345'],
            'logged-in': ['on']
        })
        all_songs = SongRequest.objects.filter(position__isnull=False).order_by('position')
        self.assertEqual([song.song_name for song in all_songs], ['Defying Gravity'])

    @override_config(FREEBIE_TICKET='54321')
    def test_freebie_singers(self):
        client1 = Client()
        client2 = Client()

        response = client1.post(reverse('login'), {
            'ticket-type': 'singer',
            'first-name': 'Freebie',
            'last-name': 'singer',
            'passcode': PASSCODE,
            'order-id': '54321'
        })

        self.assertEqual(response.status_code, 200)
        new_singer = Singer.objects.get(username='freebie_singer')
        self.assertIsNotNone(new_singer)
        self.assertTrue(new_singer.is_active)

        response = client2.post(reverse('login'), {
            'ticket-type': 'singer',
            'first-name': 'Another Freebie',
            'last-name': 'singer',
            'passcode': PASSCODE,
            'order-id': '54321'
        })
        self.assertEqual(response.status_code, 200)
        another_new_singer = Singer.objects.get(username='another freebie_singer')
        self.assertIsNotNone(new_singer)
        self.assertTrue(another_new_singer.is_active)

        freebie_query = TicketOrder.objects.filter(is_freebie=True)
        self.assertEqual(freebie_query.count(), 1)
        self.assertTrue(freebie_query.first().is_freebie)

    def test_singer_change_video(self):
        create_order(num_tickets=1, ticket_type=SING_SKU, order_id=12345)
        response = self.client.post(reverse('login'), {
            'ticket-type': ['singer'],
            'first-name': ['Valid'],
            'last-name': ['Singer'],
            'passcode': [PASSCODE],
            'order-id': ['12345']
        })
        self.assertEqual(response.status_code, 200)
        new_singer = Singer.objects.get(username='valid_singer')
        self.assertIsNotNone(new_singer)
        self.assertTrue(new_singer.is_active)
        self.assertFalse(new_singer.no_image_upload)

        # Login again with still no video checkbox
        self.client.get(reverse('logout'))
        response = self.client.post(reverse('login'), {
            'ticket-type': ['singer'],
            'first-name': ['Valid'],
            'last-name': ['Singer'],
            'passcode': [PASSCODE],
            'order-id': ['12345'],
            'logged-in': ['on']
        })
        self.assertEqual(response.status_code, 200)
        new_singer = Singer.objects.get(username='valid_singer')
        self.assertIsNotNone(new_singer)
        self.assertTrue(new_singer.is_active)
        self.assertFalse(new_singer.no_image_upload)

        # Login again and add video checkbox
        self.client.get(reverse('logout'))
        response = self.client.post(reverse('login'), {
            'ticket-type': ['singer'],
            'first-name': ['Valid'],
            'last-name': ['Singer'],
            'passcode': [PASSCODE],
            'order-id': ['12345'],
            'no-upload': ['on'],
            'logged-in': ['on']
        })
        self.assertEqual(response.status_code, 200)
        new_singer = Singer.objects.get(username='valid_singer')
        self.assertIsNotNone(new_singer)
        self.assertTrue(new_singer.is_active)
        self.assertTrue(new_singer.no_image_upload)

    def test_audience_change_video(self):
        create_order(num_tickets=1, ticket_type=ATTN_SKU, order_id=4321)
        response = self.client.post(reverse('login'), {
            'ticket-type': ['audience'],
            'first-name': ['Valid'],
            'last-name': ['Audience'],
            'passcode': [PASSCODE],
            'order-id': ['4321']
        })
        self.assertEqual(response.status_code, 200)
        new_audience = Singer.objects.get(username='valid_audience')
        self.assertIsNotNone(new_audience)
        self.assertTrue(new_audience.is_active)
        self.assertFalse(new_audience.no_image_upload)

        # Login again and add video checkbox
        self.client.get(reverse('logout'))
        response = self.client.post(reverse('login'), {
            'ticket-type': ['audience'],
            'first-name': ['Valid'],
            'last-name': ['Audience'],
            'passcode': [PASSCODE],
            'order-id': ['4321'],
            'no-upload': ['on'],
            'logged-in': ['on']
        })
        self.assertEqual(response.status_code, 200)
        new_audience = Singer.objects.get(username='valid_audience')
        self.assertIsNotNone(new_audience)
        self.assertTrue(new_audience.is_active)
        self.assertTrue(new_audience.no_image_upload)


class TestJsonRes(TestViews):
    IGNORE_SONG_KEYS = ['id', 'wait_amount']

    def _remove_song_keys(self, json):
        return remove_keys(json, keys=self.IGNORE_SONG_KEYS)

    def test_spotlight_empty(self):
        response = self.client.get(reverse('spotlight_data'))
        self.assertEqual(response.status_code, 200)
        self.assertJSONEqual(response.content, {"current_song": None, "next_song": None})

    def test_spotlight(self):
        create_singers(2, num_songs=1)
        response = self.client.get(reverse('spotlight_data'))
        self.assertEqual(response.status_code, 200)

        res_json = get_json(response)
        expected_json = {
            "current_song": get_song_basic_data(1, 1),
            "next_song": get_song_basic_data(2, 1)
        }
        self.assertDictEqual(self._remove_song_keys(res_json), self._remove_song_keys(expected_json))

    def test_spotlight_single_song(self):
        create_singers(1, num_songs=1)
        response = self.client.get(reverse('spotlight_data'))
        self.assertEqual(response.status_code, 200)

        res_json = get_json(response)
        expected_json = {
            "current_song": get_song_basic_data(1, 1),
            "next_song": None
        }

        self.assertDictEqual(self._remove_song_keys(res_json), self._remove_song_keys(expected_json))

    def test_spotlight_song_skipped(self):
        create_singers(singer_ids=[1, 2, 3], num_songs=1)
        user = login_singer(self, user_id=3)

        set_skipped(1, 1)

        response = self.client.get(reverse('spotlight_data'))
        self.assertEqual(response.status_code, 200)

        res_json = get_json(response)
        expected_json = {
            "current_song": get_song_basic_data(2, 1),
            "next_song": get_song_basic_data(3, 1)
        }

        self.assertDictEqual(self._remove_song_keys(res_json), self._remove_song_keys(expected_json))

    def test_spotlight_group_song(self):
        create_singers(2, num_songs=1)
        user = login_singer(self, user_id=1)

        add_current_group_song('Hello', "Book of Mormon")

        response = self.client.get(reverse('spotlight_data'))
        self.assertEqual(response.status_code, 200)

        res_json = get_json(response)
        expected_json = {
            "current_song": {'name': 'Hello', 'singer': 'GROUP SONG'},
            "next_song": get_song_basic_data(1, 1)
        }
        self.assertDictEqual(self._remove_song_keys(res_json), self._remove_song_keys(expected_json))

        end_group_song()

        response = self.client.get(reverse('spotlight_data'))
        self.assertEqual(response.status_code, 200)

        res_json = get_json(response)
        expected_json = {
            "current_song": get_song_basic_data(1, 1),
            "next_song": get_song_basic_data(2, 1)
        }
        self.assertDictEqual(self._remove_song_keys(res_json), self._remove_song_keys(expected_json))

    def test_dashboard_empty(self):
        login_singer(self)
        response = self.client.get(reverse('dashboard_data'))
        self.assertEqual(response.status_code, 200)
        self.assertJSONEqual(response.content, {"user_next_song": None, "raffle_winner_already_sang": False})

    def test_dashboard_one_song(self):
        user = login_singer(self, user_id=1)
        add_songs_to_singer(1, 1)
        response = self.client.get(reverse('dashboard_data'))
        self.assertEqual(response.status_code, 200)

        res_json = get_json(response)
        expected_json = {'user_next_song': get_song_basic_data(1, 1), "raffle_winner_already_sang": False}
        self.assertDictEqual(self._remove_song_keys(res_json), self._remove_song_keys(expected_json))

    def test_dashboard_two_songs(self):
        user = login_singer(self, user_id=1)
        add_songs_to_singer(1, 2)
        response = self.client.get(reverse('dashboard_data'))
        self.assertEqual(response.status_code, 200)

        res_json = get_json(response)
        expected_json = {'user_next_song': get_song_basic_data(1, 1), "raffle_winner_already_sang": False}
        self.assertDictEqual(self._remove_song_keys(res_json), self._remove_song_keys(expected_json))

    def test_dashboard_one_performed(self):
        create_singers(singer_ids=[1, 2], num_songs=3)
        user = login_singer(self, user_id=3)
        add_songs_to_singer(3, 2)
        set_performed(3, 1)
        response = self.client.get(reverse('dashboard_data'))
        self.assertEqual(response.status_code, 200)

        res_json = get_json(response)
        expected_json = {'user_next_song': get_song_basic_data(3, 2), "raffle_winner_already_sang": False}
        self.assertDictEqual(self._remove_song_keys(res_json), self._remove_song_keys(expected_json))



class SongRequestSerializeTestCase(TestViews):
    IGNORE_SONG_KEYS = ['request_time']

    def _remove_song_keys(self, json):
        if isinstance(json, list):
            return remove_keys_list(json, keys=self.IGNORE_SONG_KEYS)
        else:
            return remove_keys(json, keys=self.IGNORE_SONG_KEYS)

    def _get_song_json(self, singer_id, song_id, partner_ids=None, audience_partner_ids=None):
        song = get_song(singer_id, song_id)
        singer = get_singer(singer_id)
        song_json = model_to_dict(song)
        song_json['singer'] = model_to_dict(singer, fields=SINGER_FIELDS)

        if partner_ids or audience_partner_ids:
            partner_ids = partner_ids or []
            audience_partner_ids = audience_partner_ids or []
            partners = []
            partners_strs = []

            for partner_id in partner_ids:
                partner = get_singer(partner_id)
                partners.append(model_to_dict(partner, fields=SINGER_FIELDS))
                partners_strs.append(f"{partner.first_name} {partner.last_name}")

            for partner_id in audience_partner_ids:
                partner = get_audience(partner_id)
                partners.append(model_to_dict(partner, fields=SINGER_FIELDS))
                partners_strs.append(f"{partner.first_name} {partner.last_name}")

            song_json['partners'] = partners
            song_json['partners_str'] = format_commas(partners_strs)
        else:
            song_json['partners_str'] = ''

        return song_json


class GetCurrentSongs(SongRequestSerializeTestCase):
    def test_no_songs(self):
        user = login_singer(self, user_id=1)

        response = self.client.get(reverse('get_current_songs'))
        self.assertEqual(response.status_code, 200)

        res_json = get_json(response)
        self.assertEqual(res_json, [])

    def test_current_songs(self):
        user = login_singer(self, user_id=1, num_songs=3)

        response = self.client.get(reverse('get_current_songs'))
        self.assertEqual(response.status_code, 200)

        res_json = get_json(response)

        expected_json = [
            self._get_song_json(1, 1),
            self._get_song_json(1, 2),
            self._get_song_json(1, 3)
        ]

        self.assertEqual(self._remove_song_keys(res_json), self._remove_song_keys(expected_json))

    def test_songs_w_partners(self):
        user = login_singer(self, user_id=1, num_songs=3)
        create_singers([2, 3, 4])
        create_audience([5, 6])
        add_partners(1, [2], 1, audience_partner_ids=[5])
        add_partners(1, [3, 4], 2, audience_partner_ids=[6])

        response = self.client.get(reverse('get_current_songs'))
        self.assertEqual(response.status_code, 200)

        res_json = get_json(response)

        expected_json = [
            self._get_song_json(1, 1, partner_ids=[2], audience_partner_ids=[5]),
            self._get_song_json(1, 2, partner_ids=[3, 4], audience_partner_ids=[6]),
            self._get_song_json(1, 3)
        ]

        self.assertEqual(self._remove_song_keys(res_json), self._remove_song_keys(expected_json))


class TestGetSong(SongRequestSerializeTestCase):
    def test_not_found(self):
        res = self.client.get(reverse('get_song', args=[9]))
        self.assertEqual(res.status_code, 400)

        res_json = get_json(res)
        self.assertEqual(res_json, {'error': 'Song with ID 9 does not exist'})

    def test_get_song(self):
        user = login_singer(self, user_id=1, num_songs=1)

        song_1 = get_song(1, 1)
        res = self.client.get(reverse('get_song', args=[song_1.id]))
        self.assertEqual(res.status_code, 200)

        res_json = get_json(res)
        expected_json = self._get_song_json(1, 1)

        self.assertEqual(self._remove_song_keys([res_json]), self._remove_song_keys([expected_json]))

    def test_w_partners(self):
        user = login_singer(self, user_id=1, num_songs=1)
        create_singers([2, 3])
        create_audience([4, 5])
        add_partners(1, [2, 3], 1, audience_partner_ids=[4, 5])

        song_1 = get_song(1, 1)
        response = self.client.get(reverse('get_song', args=[song_1.id]))
        self.assertEqual(response.status_code, 200)

        res_json = get_json(response)
        expected_json = self._get_song_json(1, 1, partner_ids=[2, 3], audience_partner_ids=[4, 5])

        self.assertDictEqual(self._remove_song_keys(res_json), self._remove_song_keys(expected_json))


class TestUpdateSong(SongRequestSerializeTestCase):
    IGNORE_SONG_KEYS = ['request_time', 'partners_str']

    def _get_expected_song_json(self, song_name, musical, singer, id, partners, note):
        song_json = model_to_dict(SongRequest(id=id or 1,
                                         song_name=song_name, musical=musical,
                                         singer=singer,
                                         priority=1,
                                         position=1,
                                         notes=note))
        song_json['singer'] = model_to_dict(singer, fields=SINGER_FIELDS)
        song_json['partners'] = [model_to_dict(partner, fields=SINGER_FIELDS) for partner in partners]
        return song_json

    def test_not_found(self):
        data = {
            'song_id': 9,
            'song_name': 'New Song Name',
            'musical': 'New Musical',
            'partners': ['4']
        }

        response = self.client.put(reverse('update_song'), data, content_type='application/json')
        self.assertEqual(response.status_code, 400)

        res_json = get_json(response)
        self.assertEqual(res_json, {'error': 'Song with ID 9 does not exist'})

    def test_empty_name(self):
        user = login_singer(self, user_id=1, num_songs=1)
        create_singers([2, 3])

        data = {
            'song_id': 1,
            'song_name': '',
            'musical': 'New Musical',
            'partners': ['2', '3']
        }

        response = self.client.put(reverse('update_song'), data, content_type='application/json')
        self.assertEqual(response.status_code, 400)

        res_json = get_json(response)
        self.assertEqual(res_json, {'error': 'Song name can not empty'})

    def test_empty_musical(self):
        user = login_singer(self, user_id=1, num_songs=1)

        data = {
            'song_id': 1,
            'song_name': 'New Song Name',
            'musical': '',
            'partners': ''
        }

        response = self.client.put(reverse('update_song'), data, content_type='application/json')
        self.assertEqual(response.status_code, 400)

        res_json = get_json(response)
        self.assertEqual(res_json, {'error': 'Musical name can not empty'})

    def test_update_success(self):
        user = login_singer(self, user_id=1, num_songs=1)
        song = user.songs.first()
        song.found_music = True
        song.default_lyrics = True
        song.custom_lyrics = "Custom words"
        song.save()

        singer2, singer3 = create_singers([2, 3])
        [audience4] = create_audience([4])

        data = {
            'song_id': song.id,
            'song_name': 'new Song name',
            'musical': 'New musical',
            'partners': [str(singer2.id), str(singer3.id), str(audience4.id)],
            'notes': "Adding notes"
        }

        response = self.client.put(reverse('update_song'), data, content_type='application/json')
        self.assertEqual(response.status_code, 200)

        res_json = get_json(response)
        expected_json = self._get_expected_song_json(song_name='New Song Name', musical='New Musical', singer=user,
                                                     id=song.id, partners=[singer2, singer3, audience4],
                                                     note="Adding notes")

        self.assertDictEqual(self._remove_song_keys(res_json), self._remove_song_keys(expected_json))

        song.refresh_from_db()
        self.assertEqual(song.notes, "Adding notes")
        self.assertFalse(song.found_music)
        self.assertFalse(song.default_lyrics)
        self.assertEqual(song.custom_lyrics, '')
        self.assertEqual(song.song_name, 'New Song Name')
        self.assertEqual(song.musical, 'New Musical')
        self.assertListEqual(list(song.partners.all()), [singer2, singer3, audience4])

    def test_update_to_taken_song(self):
        user = login_singer(self, user_id=1, num_songs=1)
        [other_singer] = create_singers([2])
        other_song = SongRequest.objects.create(song_name='Defying Gravity', musical='Wicked', singer=other_singer)
        song = user.songs.first()

        # Singer 1 edits their song into singer 2's song, typed in lowercase
        response = self.client.put(reverse('update_song'), {'song_id': song.id, 'song_name': 'defying gravity',
                                                            'musical': 'wicked', 'partners': []},
                                   content_type='application/json')
        # The edit goes through, and the response names singer 2 so the app can show the duplicate popup
        self.assertEqual(response.status_code, 200)
        self.assertEqual(get_json(response)['duplicate_of'], get_singer_str(2))
        # Singer 1's song is saved with the new name (title-cased on save) and marked as a duplicate of singer 2's
        song.refresh_from_db()
        self.assertEqual(song.song_name, 'Defying Gravity')
        self.assertEqual(song.duplicate_of, get_singer_str(2))
        # Singer 2's song is untouched: only the singer who came second is told
        other_song.refresh_from_db()
        self.assertEqual(other_song.duplicate_of, '')

    def sign_up_to_taken_song(self):
        # Singer 1 signs up with singer 2's song, so singer 1's song is marked as a duplicate of singer 2's
        [other_singer] = create_singers([2])
        SongRequest.objects.create(song_name='Defying Gravity', musical='Wicked', singer=other_singer)
        login_singer(self, user_id=1)
        response = self.client.post(reverse('add_song_request'), {'song-name': ['Defying Gravity'],
                                                                   'musical': ['Wicked']})
        song = SongRequest.objects.get(song_name='Defying Gravity', singer__username='user_1')
        self.assertEqual(get_json(response)['duplicate_of'], get_singer_str(2))
        return song

    def update(self, song, song_name, musical, notes=''):
        return self.client.put(reverse('update_song'), {'song_id': song.id, 'song_name': song_name,
                                                        'musical': musical, 'partners': [], 'notes': notes},
                               content_type='application/json')

    def test_duplicate_changed_to_free_song_clears_the_mark(self):
        song = self.sign_up_to_taken_song()
        response = self.update(song, 'Satisfied', 'Hamilton')
        self.assertEqual(get_json(response)['duplicate_of'], '')
        song.refresh_from_db()
        self.assertEqual(song.duplicate_of, '')

    def test_duplicate_changed_to_another_taken_song_switches_the_mark(self):
        song = self.sign_up_to_taken_song()
        [third_singer] = create_singers([3])
        SongRequest.objects.create(song_name='Satisfied', musical='Hamilton', singer=third_singer)
        response = self.update(song, 'Satisfied', 'Hamilton')
        self.assertEqual(get_json(response)['duplicate_of'], get_singer_str(3))
        song.refresh_from_db()
        self.assertEqual(song.duplicate_of, get_singer_str(3))

    def test_duplicate_editing_only_notes_keeps_the_mark(self):
        song = self.sign_up_to_taken_song()
        response = self.update(song, 'Defying Gravity', 'Wicked', notes='In C')
        self.assertEqual(get_json(response)['duplicate_of'], get_singer_str(2))
        song.refresh_from_db()
        self.assertEqual(song.duplicate_of, get_singer_str(2))
        self.assertEqual(song.notes, 'In C')

    def test_first_singer_editing_notes_is_not_marked(self):
        # Singer 1 signed up with their song first; singer 2 signed up with the same song afterwards, so singer 2's is
        # the duplicate
        user = login_singer(self, user_id=1, num_songs=1)
        [other_singer] = create_singers([2])
        song = user.songs.first()
        SongRequest.objects.create(song_name=song.song_name, musical=song.musical, singer=other_singer)

        # Singer 1 edits only their notes. The duplicate lookup runs only when the name or musical changes, so it
        # doesn't run here; if it did, it would find singer 2's copy and wrongly mark singer 1's song, which came first.
        response = self.update(song, song.song_name, song.musical, notes='In C')

        # Singer 1 isn't told about a duplicate, their song stays unmarked, and the notes are saved
        self.assertEqual(get_json(response)['duplicate_of'], '')
        song.refresh_from_db()
        self.assertEqual(song.duplicate_of, '')
        self.assertEqual(song.notes, 'In C')

    def test_append_partner(self):
        user = login_singer(self, user_id=1, num_songs=1)
        singer2, singer3, singer4 = create_singers([2, 3, 4])
        audience5, audience6 = create_audience([5, 6])

        song = user.songs.first()
        song.partners.set([singer2, singer3, audience5, audience6])
        self.assertListEqual(list(song.partners.all()), [singer2, singer3, audience5, audience6])

        data = {
            'song_id': song.id,
            'song_name': song.song_name,
            'musical': song.musical,
            'partners': [str(singer2.id), str(singer3.id), str(singer4.id), str(audience5.id), str(audience6.id)]
        }

        response = self.client.put(reverse('update_song'), data, content_type='application/json')
        self.assertEqual(response.status_code, 200)

        song.refresh_from_db()
        self.assertListEqual(list(song.partners.all()), [singer2, singer3, singer4, audience5, audience6])

    def test_replace_partners(self):
        user = login_singer(self, user_id=1, num_songs=1)
        singer2, singer3, singer4, singer5 = create_singers([2, 3, 4, 5])
        audience6, audience7 = create_audience([6, 7])

        song = user.songs.first()
        song.partners.set([singer2, singer3, audience6, audience7])
        self.assertListEqual(list(song.partners.all()), [singer2, singer3, audience6, audience7])

        data = {
            'song_id': song.id,
            'song_name': song.song_name,
            'musical': "New Musical",
            'partners': [str(singer4.id), str(singer5.id), str(audience6.id), str(audience7.id)]
        }

        response = self.client.put(reverse('update_song'), data, content_type='application/json')
        self.assertEqual(response.status_code, 200)

        song.refresh_from_db()
        self.assertEqual(song.musical, "New Musical")
        self.assertListEqual(list(song.partners.all()), [singer4, singer5, audience6, audience7])

    def test_duplicate_partner(self):
        user = login_singer(self, user_id=1, num_songs=2)
        singer2, singer3  = create_singers([2, 3])
        [audience4] = create_audience([4])

        song1 = get_song(1, 1)
        song2 = get_song(1, 2)

        song1.partners.set([singer2, audience4])

        # Try to add singer2 to as a partner to another song
        data = {
            'song_id': song2.id,
            'song_name': song2.song_name,
            'musical': song2.musical,
            'partners': [str(singer2.id), str(singer3.id)]
        }

        response = self.client.put(reverse('update_song'), data, content_type='application/json')
        self.assertEqual(response.status_code, 400)
        self.assertJSONEqual(response.content,
                             {'error': f"A person can be selected as partner once per night, "
                                       f"and {singer2} already used his/her slot."})

        song2.refresh_from_db()
        self.assertListEqual(list(song2.partners.all()), [])

        # Try to add audience4 to as a partner to another song
        data = {
            'song_id': song2.id,
            'song_name': song2.song_name,
            'musical': song2.musical,
            'partners': [str(audience4.id)]
        }

        response = self.client.put(reverse('update_song'), data, content_type='application/json')
        self.assertEqual(response.status_code, 400)
        self.assertJSONEqual(response.content,
                             {'error': f"A person can be selected as partner once per night, "
                                       f"and {audience4} already used his/her slot."})

        song2.refresh_from_db()
        self.assertListEqual(list(song2.partners.all()), [])

        # Remove singer2 from the first song and try again
        data = {
            'song_id': song1.id,
            'song_name': song1.song_name,
            'musical': song1.musical,
            'partners': []
        }
        response = self.client.put(reverse('update_song'), data, content_type='application/json')
        self.assertEqual(response.status_code, 200)
        song1.refresh_from_db()
        self.assertListEqual(list(song1.partners.all()), [])

        data = {
            'song_id': song2.id,
            'song_name': song2.song_name,
            'musical': song2.musical,
            'partners': [str(singer2.id), str(singer3.id)]
        }
        response = self.client.put(reverse('update_song'), data, content_type='application/json')
        self.assertEqual(response.status_code, 200)
        song2.refresh_from_db()
        self.assertListEqual(list(song2.partners.all()), [singer2, singer3])

    def test_empty_note(self):
        user = login_singer(self, user_id=1, num_songs=1)
        song = user.songs.first()

        data = {
            'song_id': song.id,
            'song_name': song.song_name,
            'musical': song.musical,
            'partners': []
        }

        response = self.client.put(reverse('update_song'), data, content_type='application/json')
        self.assertEqual(response.status_code, 200)

        res_json = get_json(response)
        expected_json = self._get_expected_song_json(song_name=song.song_name, musical=song.musical, singer=user,
                                                     id=song.id, partners=[],
                                                     note=None)

        self.assertDictEqual(self._remove_song_keys(res_json), self._remove_song_keys(expected_json))

        song.refresh_from_db()
        self.assertIsNone(song.notes)

    def test_replace_note(self):
        user = login_singer(self, user_id=1, num_songs=1)
        song = user.songs.first()
        song.notes = "Old note"
        song.save()

        data = {
            'song_id': song.id,
            'song_name': song.song_name,
            'musical': song.musical,
            'partners': [],
            'notes': "New note"
        }

        response = self.client.put(reverse('update_song'), data, content_type='application/json')
        self.assertEqual(response.status_code, 200)

        res_json = get_json(response)
        expected_json = self._get_expected_song_json(song_name=song.song_name, musical=song.musical, singer=user,
                                                     id=song.id, partners=[],
                                                     note="New note")

        self.assertDictEqual(self._remove_song_keys(res_json), self._remove_song_keys(expected_json))

        song.refresh_from_db()
        self.assertEqual(song.notes, "New note")

    def test_update_same_song(self):
        self._update_same_song()

    def test_update_same_song_and_musical(self):
        self._update_same_song(same_musical=True)

    def _update_same_song(self, same_musical=False):
        """
        Verify that found music and default lyrics don't change when the song is the same.
        """
        user = login_singer(self, user_id=1, num_songs=1)
        singer2, singer3 = create_singers([2, 3])
        song = get_song(1, 1)
        song.found_music = True
        song.default_lyrics = True
        song.custom_lyrics = "Custom words"
        song.partners.set([singer2, singer3])
        song.save()

        original_id = song.id
        original_song_name = song.song_name
        original_musical = song.musical
        original_partners = list(song.partners.all())

        data = {
            'song_id': song.id,
            'song_name': song.song_name,
            'musical': song.musical if same_musical else 'New Musical',
            'partners': [str(singer2.id), str(singer3.id)]
        }

        response = self.client.put(reverse('update_song'), data, content_type='application/json')
        self.assertEqual(response.status_code, 200)

        song.refresh_from_db()  # Reload from the database

        self.assertTrue(song.found_music)
        self.assertTrue(song.default_lyrics)
        self.assertEqual(song.custom_lyrics, "Custom words")
        self.assertEqual(song.id, original_id)
        self.assertEqual(song.song_name, original_song_name)
        self.assertEqual(song.musical, original_musical if same_musical else "New Musical")
        self.assertListEqual(list(song.partners.all()), original_partners)


class TestRestApi(TestViews):
    def test_drinking_words_empty(self):
        with override_config(DRINKING_WORDS=''):
            response = self.client.get(reverse('drinking_words'))
            self.assertEqual(response.status_code, 200)
            self.assertJSONEqual(response.content, {'drinking_words': []})

    def test_drinking_words_single(self):
        with override_config(DRINKING_WORDS='cheers'):
            response = self.client.get(reverse('drinking_words'))
            self.assertEqual(response.status_code, 200)
            self.assertJSONEqual(response.content, {'drinking_words': ['cheers']})

    def test_drinking_words_multiple(self):
        with override_config(DRINKING_WORDS='cheers;salud;prost'):
            response = self.client.get(reverse('drinking_words'))
            self.assertEqual(response.status_code, 200)
            self.assertJSONEqual(response.content, {'drinking_words': ['cheers', 'salud', 'prost']})

    def test_passcode(self):
        user = login_singer(self)
        user.is_staff = True  # Superuser is always staff
        user.save()

        with override_config(PASSCODE='protests'):
            response = self.client.get(reverse('passcode'))
            self.assertEqual(response.status_code, 200)
            self.assertJSONEqual(response.content, {'passcode': 'protests'})

    def test_passcode_no_superuser(self):
        user = login_singer(self)
        response = self.client.get(reverse('passcode'))
        self.assertEqual(response.status_code, 403)

    def test_get_lineup_empty(self):
        response = self.client.get(reverse('get_lineup'))
        self.assertEqual(response.status_code, 200)
        self.assertJSONEqual(response.content, {
            'current_song': {'position': None, 'song_name': '', 'musical': ''},
            'next_songs': []
        })

    def test_get_lineup_single_song(self):
        create_singers(1, num_songs=1)
        response = self.client.get(reverse('get_lineup'))
        self.assertEqual(response.status_code, 200)
        self.assertJSONEqual(response.content, {
            'current_song': {
                'position': 1, 'song_name': get_song_str(1, 1),
                'singers': get_singer_str(1), 'musical': 'Wicked'
            },
            'next_songs': []
        })

    def test_get_lineup_mutli_songs(self):
        # Starting position
        with freeze_time(auto_tick_seconds=5) as frozen_time:
            create_singers(4, num_songs=2, frozen_time=frozen_time)
            response = self.client.get(reverse('get_lineup'))
            self.assertEqual(response.status_code, 200)
            self.assertJSONEqual(response.content, {
                'current_song': {
                    'position': 1, 'song_name': get_song_str(1, 1),
                    'singers': get_singer_str(1), 'musical': 'Wicked'
                },
                'next_songs': [
                    {
                        'position': 2, 'song_name': get_song_str(2, 1),
                        'singers': get_singer_str(2), 'musical': 'Wicked'
                    },
                    {
                        'position': 3, 'song_name': get_song_str(3, 1),
                        'singers': get_singer_str(3), 'musical': 'Wicked'
                    },
                    {
                        'position': 4, 'song_name': get_song_str(4, 1),
                        'singers': get_singer_str(4), 'musical': 'Wicked'
                    }
                ]
            })
            # After first performed
            set_performed(1, 1, frozen_time=frozen_time)
            response = self.client.get(reverse('get_lineup'))
            self.assertEqual(response.status_code, 200)
            self.assertJSONEqual(response.content, {
                'current_song': {
                    'position': 1, 'song_name': get_song_str(2, 1),
                    'singers': get_singer_str(2), 'musical': 'Wicked'
                },
                'next_songs': [
                    {
                        'position': 2, 'song_name': get_song_str(3, 1),
                        'singers': get_singer_str(3), 'musical': 'Wicked'
                    },
                    {
                        'position': 3, 'song_name': get_song_str(4, 1),
                        'singers': get_singer_str(4), 'musical': 'Wicked'
                    },
                    {
                        'position': 4, 'song_name': get_song_str(1, 2),
                        'singers': get_singer_str(1), 'musical': 'Wicked'
                    },
                ]
            })

            # Song from end performed
            set_performed(1, 2, frozen_time=frozen_time)
            response = self.client.get(reverse('get_lineup'))
            self.assertEqual(response.status_code, 200)
            self.assertJSONEqual(response.content, {
                'current_song': {
                    'position': 1, 'song_name': get_song_str(2, 1),
                    'singers': get_singer_str(2), 'musical': 'Wicked'
                },
                'next_songs': [
                    {
                        'position': 2, 'song_name': get_song_str(3, 1),
                        'singers': get_singer_str(3), 'musical': 'Wicked'
                    },
                    {
                        'position': 3, 'song_name': get_song_str(4, 1),
                        'singers': get_singer_str(4), 'musical': 'Wicked'
                    },
                ]
            })

            # Start group song
            add_current_group_song('so long, farewell', 'the sound of music')
            response = self.client.get(reverse('get_lineup'))
            self.assertEqual(response.status_code, 200)
            self.assertJSONEqual(response.content, {
                'current_song': {
                    'song_name': "So Long, Farewell",
                    'singers': "Group Song", 'musical': 'The Sound of Music'
                },
                'next_songs': [
                    {
                        'position': 1, 'song_name': get_song_str(2, 1),
                        'singers': get_singer_str(2), 'musical': 'Wicked'
                    },
                    {
                        'position': 2, 'song_name': get_song_str(3, 1),
                        'singers': get_singer_str(3), 'musical': 'Wicked'
                    },
                    {
                        'position': 3, 'song_name': get_song_str(4, 1),
                        'singers': get_singer_str(4), 'musical': 'Wicked'
                    },
                ]
            })

            # End group song
            CurrentGroupSong.objects.all().delete()
            response = self.client.get(reverse('get_lineup'))
            self.assertEqual(response.status_code, 200)
            self.assertJSONEqual(response.content, {
                'current_song': {
                    'position': 1, 'song_name': get_song_str(2, 1),
                    'singers': get_singer_str(2), 'musical': 'Wicked'
                },
                'next_songs': [
                    {
                        'position': 2, 'song_name': get_song_str(3, 1),
                        'singers': get_singer_str(3), 'musical': 'Wicked'
                    },
                    {
                        'position': 3, 'song_name': get_song_str(4, 1),
                        'singers': get_singer_str(4), 'musical': 'Wicked'
                    },
                ]
            })

            # Song marked as skipped
            set_skipped(2, 1)
            response = self.client.get(reverse('get_lineup'))
            self.assertEqual(response.status_code, 200)
            self.assertJSONEqual(response.content, {
                'current_song': {
                    'position': 2, 'song_name': get_song_str(3, 1),
                    'singers': get_singer_str(3), 'musical': 'Wicked'
                },
                'next_songs': [
                    {
                        'position': 3, 'song_name': get_song_str(4, 1),
                        'singers': get_singer_str(4), 'musical': 'Wicked'
                    },
                ]
            })

            # Perform song while skipped
            set_performed(3, 1)
            response = self.client.get(reverse('get_lineup'))
            self.assertEqual(response.status_code, 200)
            self.assertJSONEqual(response.content, {
                'current_song': {
                    'position': 2, 'song_name': get_song_str(4, 1),
                    'singers': get_singer_str(4), 'musical': 'Wicked'
                },
                'next_songs': [
                    {
                        'position': 3, 'song_name': get_song_str(3, 2),
                        'singers': get_singer_str(3), 'musical': 'Wicked'
                    },
                ]
            })

            # Return skipped song
            set_unskipped(2, 1)
            response = self.client.get(reverse('get_lineup'))
            self.assertEqual(response.status_code, 200)
            self.assertJSONEqual(response.content, {
                'current_song': {
                    'position': 1, 'song_name': get_song_str(2, 1),
                    'singers': get_singer_str(2), 'musical': 'Wicked'
                },
                'next_songs': [
                    {
                        'position': 2, 'song_name': get_song_str(4, 1),
                        'singers': get_singer_str(4), 'musical': 'Wicked'
                    },
                    {
                        'position': 3, 'song_name': get_song_str(3, 2),
                        'singers': get_singer_str(3), 'musical': 'Wicked'
                    },
                ]
            })

    def test_get_lineup_duets(self):
        create_singers(2, num_songs=1)
        add_partners(1, 2, 1)
        response = self.client.get(reverse('get_lineup'))
        self.assertEqual(response.status_code, 200)
        self.assertJSONEqual(response.content, {
            'current_song': {
                'position': 1, 'song_name': get_song_str(1, 1),
                'singers': f"{get_singer_str(1)} and {get_singer_str(2)}"
                , 'musical': 'Wicked'
            },
            'next_songs': [
                {
                    'position': 2, 'song_name': get_song_str(2, 1),
                    'singers': get_singer_str(2), 'musical': 'Wicked'
                },
            ]
        })

    def test_get_lineup_duets_hebrew(self):
        create_singers(2, num_songs=1, hebrew=True)
        add_partners(1, 2, 1, hebrew=True)
        response = self.client.get(reverse('get_lineup'))
        self.assertEqual(response.status_code, 200)
        self.assertJSONEqual(response.content, {
            'current_song': {
                'position': 1, 'song_name': get_song_str(1, 1),
                'singers': f"{get_singer_str(1, hebrew=True)} and {get_singer_str(2, hebrew=True)}"
                , 'musical': 'Wicked'
            },
            'next_songs': [
                {
                    'position': 2, 'song_name': get_song_str(2, 1),
                    'singers': get_singer_str(2, hebrew=True), 'musical': 'Wicked'
                },
            ]
        })

class TestDecorators(TestCase):
    def test_bwt_required_w_singer(self):
        login_singer(self, 1)
        response = self.client.get(reverse('view_suggestions'))  # @bwt_login_required('login')
        self.assertEqual(response.status_code, 200)

    def test_bwt_required_w_audience(self):
        login_audience(self)
        response = self.client.get(reverse('view_suggestions'))  # @bwt_login_required('login')
        self.assertEqual(response.status_code, 200)

    def test_bwt_required_w_none(self):
        response = self.client.get(reverse('view_suggestions'))  # @bwt_login_required('login')
        self.assertRedirects(response, reverse('login'))

    def test_bwt_required_singer_only_w_singer(self):
        login_singer(self)
        response = self.client.get(reverse('manage_songs'))  # @bwt_login_required('login', singer_only=True)
        self.assertEqual(response.status_code, 200)

    def test_bwt_required_singer_only_w_none(self):
        response = self.client.get(reverse('manage_songs'))  # @bwt_login_required('login', singer_only=True)
        self.assertRedirects(response, reverse('login'))

    def test_bwt_required_singer_only_w_audience(self):
        login_audience(self)
        response = self.client.get(reverse('manage_songs'))  # @bwt_login_required('login', singer_only=True)
        self.assertRedirects(response, reverse('login'), fetch_redirect_response=False)

    def test_superuser_required_w_superuser(self):
        user = login_singer(self)
        user.is_superuser = True
        user.save()
        response = self.client.get(reverse('lyrics', kwargs={'song_pk': 1}))  # @bwt_superuser_required('login')
        self.assertEqual(response.status_code, 400)  # No song

    def test_superuser_required_wo_superuser(self):
        user = login_singer(self)
        response = self.client.get(reverse('lyrics', kwargs={'song_pk': 1}))  # @bwt_superuser_required('login')
        self.assertRedirects(response, reverse('login'), fetch_redirect_response=False)


class TestSuggestGroupSong(TestCase):
    @patch('song_signup.views.home', return_value=HttpResponse())
    def test_singer(self, home_mock):
        login_singer(self, user_id=1)
        response = self.client.post(reverse('suggest_group_song'), {
            'song-name': ["Brotherhood of man"],
            'musical': ['How to succeed in business without '
                        'really trying']
        })
        self.assertEqual(GroupSongRequest.objects.count(), 1)
        created_song = GroupSongRequest.objects.first()
        self.assertEqual(created_song.song_name, 'Brotherhood of Man')
        self.assertEqual(created_song.musical, 'How to Succeed in Business Without Really Trying')
        self.assertEqual(created_song.suggested_by, get_singer_str(1))

        parsed_url = urlparse(response.url)
        query_params = parse_qs(parsed_url.query)

        self.assertEqual(query_params['song'][0], 'Brotherhood of Man')
        self.assertEqual(query_params['is-group-song'][0], 'true')

    def test_audience(self):
        login_audience(self, user_id=1)
        response = self.client.post(reverse('suggest_group_song'), {
            'song-name': ["Brotherhood of man"],
            'musical': ['How to succeed in business without '
                        'really trying'],
        })
        self.assertEqual(GroupSongRequest.objects.count(), 1)
        created_song = GroupSongRequest.objects.first()
        self.assertEqual(created_song.suggested_by, get_audience_str(1))

    def test_get(self):
        login_audience(self)
        response = self.client.get(reverse('suggest_group_song'))
        self.assertTemplateUsed(response, 'song_signup/suggest_group_song.html')


class TestAddSongRequest(TransactionTestCase):
    def test_only_required_fields(self):
        singer = login_singer(self, user_id=1)
        response = self.client.post(reverse('add_song_request'), {
            'song-name': ["defying gravity"],
            'musical': ['wicked'],
            'notes': ['']
        })
        self.assertEqual(SongRequest.objects.count(), 1)
        created_song = SongRequest.objects.first()
        self.assertEqual(created_song.song_name, 'Defying Gravity')
        self.assertEqual(created_song.musical, 'Wicked')
        self.assertEqual(created_song.singer.id, singer.id)
        self.assertFalse(created_song.skipped)
        self.assertEqual(created_song.notes, '')
        self.assertEqual(created_song.partners.count(), 0)
        self.assertEqual(created_song.duplicate_of, '')
        self.assertJSONEqual(response.content, {'requested_song': 'Defying Gravity', 'song_id': created_song.id,
                                                'duplicate_of': '', 'partner_warning': ''})
        self.assertEqual(response.status_code, 200)

    def test_all_fields(self):
        user = login_singer(self, user_id=1)
        s2, s3, s4 = create_singers([2, 3, 4])
        response = self.client.post(reverse('add_song_request'), {
            'song-name': ["defying gravity"],
            'musical': ['wicked'],
            'notes': ["solo version"],
            'partners': [str(s2.id), str(s3.id), str(s4.id)]
        })
        self.assertEqual(SongRequest.objects.count(), 1)
        created_song = SongRequest.objects.first()
        self.assertEqual(created_song.song_name, 'Defying Gravity')
        self.assertEqual(created_song.musical, 'Wicked')
        self.assertEqual(created_song.singer.id, user.id)
        self.assertFalse(created_song.skipped)
        self.assertEqual(created_song.notes, 'solo version')
        self.assertEqual(set(created_song.partners.values_list('id', flat=True)), {s2.id, s3.id, s4.id})
        self.assertJSONEqual(response.content, {'requested_song': 'Defying Gravity', 'song_id': created_song.id,
                                                'duplicate_of': '', 'partner_warning': ''})
        self.assertEqual(response.status_code, 200)

    def test_existing_partner(self):
        user = login_singer(self, user_id=1)
        s2, s3, s4 = create_singers([2, 3, 4], num_songs=1)
        add_partners(3, ['4'], 1)
        response = self.client.post(reverse('add_song_request'), {
            'song-name': ["defying gravity"],
            'musical': ['wicked'],
            'partners': [str(s2.id), str(s3.id), str(s4.id)]
        })
        created_song = SongRequest.objects.get(song_name='Defying Gravity')
        self.assertEqual(response.status_code, 200)
        self.assertIsNotNone(created_song.position)
        self.assertEqual(set(created_song.partners.all()), {s2, s3})
        self.assertJSONEqual(response.content, {
            'requested_song': 'Defying Gravity', 'song_id': created_song.id, 'duplicate_of': '',
            'partner_warning': f"A person can be selected as partner once per night, and {s4} already used his/her slot."})

    def test_existing_partner_audience(self):
        user = login_singer(self, user_id=1)
        s2, s3, s4 = create_singers([2, 3, 4], num_songs=1)
        [a5] = create_audience([5])
        add_partners(3, [], 1, audience_partner_ids=['5'])
        response = self.client.post(reverse('add_song_request'), {
            'song-name': ["defying gravity"],
            'musical': ['wicked'],
            'partners': [str(s2.id), str(s3.id), str(s4.id), str(a5.id)]
        })
        created_song = SongRequest.objects.get(song_name='Defying Gravity')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(created_song.partners.all()), {s2, s3, s4})
        self.assertJSONEqual(response.content, {
            'requested_song': 'Defying Gravity', 'song_id': created_song.id, 'duplicate_of': '',
            'partner_warning': f"A person can be selected as partner once per night, and {a5} already used his/her slot."})

    def test_superuser_partner(self):
        user = login_singer(self, user_id=1)
        s2, s3, s4 = create_singers([2, 3, 4], num_songs=3)

        s4.is_superuser = True
        s4.save()

        add_partners(3, ['4'], 1)
        add_partners(3, ['4'], 2)
        add_partners(2, ['4'], 1)


        add_partners(3, ['4'], 1)
        response = self.client.post(reverse('add_song_request'), {
            'song-name': ["defying gravity"],
            'musical': ['wicked'],
            'partners': [str(s2.id), str(s3.id), str(s4.id)]
        })
        created_song = SongRequest.objects.get(song_name='Defying Gravity')
        self.assertEqual(response.status_code, 200)
        self.assertJSONEqual(response.content, {'requested_song': 'Defying Gravity', 'song_id': created_song.id,
                                                'duplicate_of': '', 'partner_warning': ''})

    def test_partner_not_found(self):
        user = login_singer(self, user_id=1)
        response = self.client.post(reverse('add_song_request'), {
            'song-name': ["defying gravity"],
            'musical': ['wicked'],
            'partners': ['2']
        })
        created_song = SongRequest.objects.get(song_name='Defying Gravity')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(created_song.partners.count(), 0)
        self.assertJSONEqual(response.content, {
            'requested_song': 'Defying Gravity', 'song_id': created_song.id, 'duplicate_of': '',
            'partner_warning': "Partner with id 2 does not exist. Show this to Alon - it seems like a bug.. :("})

    def test_duet_partner_signs_up_same_song(self):
        user = login_singer(self, user_id=1)
        singer2, singer3, singer4 = create_singers([2, 3, 4])
        existing_song = SongRequest.objects.create(song_name='Defying Gravity', musical='Wicked', singer=singer2,
                                                   notes='Duet partner signed up first')
        existing_song.partners.set([user, singer2, singer3])

        response = self.client.post(reverse('add_song_request'), {
            'song-name': ["defying gravity"],
            'musical': ['wicked'],
            'notes': ["solo version"],
        })
        own_song = SongRequest.objects.get(singer=user)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(own_song.duplicate_of, get_singer_str(2))
        self.assertIsNotNone(own_song.position)
        existing_song.refresh_from_db()
        self.assertEqual(existing_song.duplicate_of, '')
        self.assertJSONEqual(response.content, {'requested_song': 'Defying Gravity', 'song_id': own_song.id,
                                                'duplicate_of': get_singer_str(2), 'partner_warning': ''})

    def test_signed_up_twice(self):
        user = login_singer(self, user_id=1)
        dueter, *_ = create_singers([2, 3, 4])
        response = self.client.post(reverse('add_song_request'), {
            'song-name': ["Defying Gravity"],
            'musical': ['Wicked']
        })

        response = self.client.post(reverse('add_song_request'), {
            'song-name': ["defying gravity"],
            'musical': ['wicked'],
            'notes': ["solo version"],
            'duet-partner': ['2'],
            'additional-singers': ['3', '4']
        })
        self.assertEqual(response.status_code, 400)
        self.assertJSONEqual(response.content, {'error': f'You already signed up with this song tonight'})

    def test_duplicate_song(self):
        # Singer 2 signs up with "Defying Gravity"
        [singer2] = create_singers([2])
        singer2_song = SongRequest.objects.create(song_name='Defying Gravity', musical='Wicked', singer=singer2)

        # Then singer 1 signs up with the same song, typed in lowercase
        singer1 = login_singer(self, user_id=1)
        response = self.client.post(reverse('add_song_request'), {
            'song-name': ["defying gravity"],
            'musical': ['wicked'],
            'notes': ["solo version"]
        })

        # Singer 1's song is created anyway, so they get their place in line, and it is marked as a duplicate of
        # singer 2's
        self.assertEqual(response.status_code, 200)
        self.assertEqual(SongRequest.objects.count(), 2)
        singer1_song = SongRequest.objects.get(singer=singer1)
        self.assertEqual(singer1_song.duplicate_of, get_singer_str(2))
        self.assertIsNotNone(singer1_song.position)
        # Singer 2's song is untouched: only the singer who came second is told
        singer2_song.refresh_from_db()
        self.assertEqual(singer2_song.duplicate_of, '')
        # The response names singer 2, so the page can ask singer 1 whether to keep the song or pick another
        self.assertJSONEqual(response.content, {'requested_song': 'Defying Gravity', 'song_id': singer1_song.id,
                                                'duplicate_of': get_singer_str(2), 'partner_warning': ''})

class TestAddSongRequestPlaces(TransactionTestCase):
    """
    The add endpoint creates the song as soon as the request arrives, so the singer's place never depends on what
    else happens: duplicates, rejected partners, or both.
    """
    def post_song(self, song_name, musical, partners=()):
        return self.client.post(reverse('add_song_request'), {
            'song-name': [song_name], 'musical': [musical], 'partners': [str(p.id) for p in partners]})

    def partner_slot_message(self, singer):
        return f"A person can be selected as partner once per night, and {singer} already used his/her slot."

    def test_every_rejected_partner_is_reported_and_the_rest_are_added(self):
        user = login_singer(self, user_id=1)
        s2, s3, s4, s5, s6 = create_singers([2, 3, 4, 5, 6], num_songs=1)
        add_partners(6, ['3', '5'], 1)  # Singer 6 takes singers 3 and 5 as partners, using up their partner slot

        response = self.post_song('Defying Gravity', 'Wicked', partners=[s3, s2, s5, s4])
        song = SongRequest.objects.get(singer=user)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(song.partners.all()), {s2, s4})
        self.assertIsNotNone(song.position)
        self.assertEqual(get_json(response)['partner_warning'],
                         f"{self.partner_slot_message(s3)} {self.partner_slot_message(s5)}")

    def test_duplicate_and_rejected_partner_together(self):
        user = login_singer(self, user_id=1)
        s2, s3, s4 = create_singers([2, 3, 4], num_songs=1)
        add_partners(2, ['3'], 1)
        SongRequest.objects.create(song_name='Defying Gravity', musical='Wicked', singer=s4)

        response = self.post_song('Defying Gravity', 'Wicked', partners=[s3])
        song = SongRequest.objects.get(singer=user)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(song.duplicate_of, get_singer_str(4))
        self.assertEqual(song.partners.count(), 0)
        self.assertIsNotNone(song.position)
        self.assertJSONEqual(response.content, {'requested_song': 'Defying Gravity', 'song_id': song.id,
                                                'duplicate_of': get_singer_str(4),
                                                'partner_warning': self.partner_slot_message(s3)})

    def test_duplicate_gets_its_own_place_behind_the_first(self):
        user = login_singer(self, user_id=1)
        [s2] = create_singers([2])
        first = SongRequest.objects.create(song_name='Defying Gravity', musical='Wicked', singer=s2)
        Singer.ordering.calculate_positions()

        self.post_song('Defying Gravity', 'Wicked')
        second = SongRequest.objects.get(singer=user)
        first.refresh_from_db()
        self.assertEqual((first.position, second.position), (1, 2))
        self.assertEqual(first.duplicate_of, '')
        self.assertEqual(second.duplicate_of, get_singer_str(2))

    def test_duplicate_ignores_case_and_spacing(self):
        login_singer(self, user_id=1)
        [s2] = create_singers([2])
        SongRequest.objects.create(song_name='Defying Gravity', musical='Wicked', singer=s2)

        response = self.post_song('DEFYING   gravity', '  wicked ')
        self.assertEqual(get_json(response)['requested_song'], 'Defying Gravity')
        self.assertEqual(get_json(response)['duplicate_of'], get_singer_str(2))

    def test_same_song_from_another_musical_is_not_a_duplicate(self):
        login_singer(self, user_id=1)
        [s2] = create_singers([2])
        SongRequest.objects.create(song_name='Defying Gravity', musical='Wicked', singer=s2)

        response = self.post_song('Defying Gravity', 'Wicked The Musical')
        self.assertEqual(get_json(response)['duplicate_of'], '')

    def test_duplicate_of_a_performed_song(self):
        # Singer 2 signs up with "Defying Gravity" and performs it
        [s2] = create_singers([2])
        SongRequest.objects.create(song_name='Defying Gravity', musical='Wicked', singer=s2,
                                   performance_time=TEST_START_TIME)

        # Then singer 1 signs up with the same song, and is still told singer 2 chose it
        login_singer(self, user_id=1)
        response = self.post_song('Defying Gravity', 'Wicked')
        self.assertEqual(get_json(response)['duplicate_of'], get_singer_str(2))

    def test_duplicate_names_the_singer_not_the_partners(self):
        login_singer(self, user_id=1)
        s2, s3 = create_singers([2, 3])
        existing = SongRequest.objects.create(song_name='Defying Gravity', musical='Wicked', singer=s2)
        existing.partners.set([s3])

        response = self.post_song('Defying Gravity', 'Wicked')
        self.assertEqual(get_json(response)['duplicate_of'], get_singer_str(2))

    def test_own_song_again_creates_nothing(self):
        login_singer(self, user_id=1)
        self.post_song('Defying Gravity', 'Wicked')
        response = self.post_song('defying gravity', 'wicked')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(SongRequest.objects.count(), 1)

    def test_raffle_winner_song_is_standby_even_as_a_duplicate(self):
        [winner] = create_audience([5])
        winner.raffle_winner = True
        winner.save()
        self.client.force_login(winner)
        [s2] = create_singers([2])
        SongRequest.objects.create(song_name='Defying Gravity', musical='Wicked', singer=s2)

        response = self.post_song('Defying Gravity', 'Wicked')
        song = SongRequest.objects.get(singer=winner)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(song.standby)
        self.assertEqual(song.duplicate_of, get_singer_str(2))

    def sign_up(self, singer_id, song_name, musical, partners=()):
        self.client.force_login(get_singer(singer_id))
        return self.post_song(song_name, musical, partners=[get_singer(p) for p in partners])

    def assert_lineup(self, expected_songs):
        # The whole lineup, each song as (singer id, song name), after positions are recalculated as the next signup
        # or performance would
        Singer.ordering.calculate_positions()
        songs = SongRequest.objects.filter(position__isnull=False).order_by('position')
        self.assertEqual([(song.singer.username, song.song_name) for song in songs],
                         [(f"user_{singer_id}", song_name) for singer_id, song_name in expected_songs])

    def test_duplicate_singer_keeps_their_place_after_picking_another_song(self):
        create_singers(5)
        with freeze_time(TEST_START_TIME) as frozen_time:
            # Singers 2 and 3 sign up
            self.sign_up(2, 'Defying Gravity', 'Wicked')
            frozen_time.tick()
            self.sign_up(3, 'Satisfied', 'Hamilton')
            frozen_time.tick()
            # Singer 1 signs up third, with singer 2's song: it is created anyway, as a duplicate
            response = self.sign_up(1, 'Defying Gravity', 'Wicked')
            self.assertEqual(get_json(response)['duplicate_of'], get_singer_str(2))
            frozen_time.tick()
            # Singers 4 and 5 sign up while singer 1 is still deciding
            self.sign_up(4, 'Popular', 'Wicked')
            frozen_time.tick()
            self.sign_up(5, 'Memory', 'Cats')
            frozen_time.tick()
            # Singer 1 picks another song from the popup
            self.client.force_login(get_singer(1))
            response = self.client.put(reverse('update_song'), {
                'song_id': get_json(response)['song_id'], 'song_name': 'Helpless', 'musical': 'Hamilton',
                'notes': '', 'partners': []}, content_type='application/json')
            self.assertEqual(response.status_code, 200)

        # Singer 1 is still third, ahead of singers 4 and 5 who signed up after them
        self.assert_lineup([(2, 'Defying Gravity'), (3, 'Satisfied'), (1, 'Helpless'), (4, 'Popular'),
                            (5, 'Memory')])

    def test_singer_with_a_rejected_partner_keeps_their_place_after_fixing_it(self):
        create_singers(7)
        with freeze_time(TEST_START_TIME) as frozen_time:
            # Singer 2 signs up with singer 6 as partner, using up singer 6's partner slot
            self.sign_up(2, 'Defying Gravity', 'Wicked', partners=[6])
            frozen_time.tick()
            self.sign_up(3, 'Satisfied', 'Hamilton')
            frozen_time.tick()
            # Singer 1 signs up third, also with singer 6: the song is created without them, with a warning
            response = self.sign_up(1, 'Helpless', 'Hamilton', partners=[6])
            self.assertNotEqual(get_json(response)['partner_warning'], '')
            frozen_time.tick()
            # Singers 4 and 5 sign up while singer 1 is still sorting out the partner
            self.sign_up(4, 'Popular', 'Wicked')
            frozen_time.tick()
            self.sign_up(5, 'Memory', 'Cats')
            frozen_time.tick()
            # Singer 1 edits the song, with singer 7 as partner instead
            self.client.force_login(get_singer(1))
            response = self.client.put(reverse('update_song'), {
                'song_id': get_json(response)['song_id'], 'song_name': 'Helpless', 'musical': 'Hamilton',
                'notes': '', 'partners': [get_singer(7).id]}, content_type='application/json')
            self.assertEqual(response.status_code, 200)

        # Singer 1 is still third, ahead of singers 4 and 5 who signed up after them
        self.assert_lineup([(2, 'Defying Gravity'), (3, 'Satisfied'), (1, 'Helpless'), (4, 'Popular'),
                            (5, 'Memory')])

    def test_audience_cannot_add_a_song(self):
        login_audience(self, user_id=5)
        response = self.post_song('Defying Gravity', 'Wicked')
        self.assertEqual(response.status_code, 302)
        self.assertEqual(SongRequest.objects.count(), 0)


class TestHelpers(TestCase):
    def test_get_current_song(self):
        # Regular setlist order
        create_singers(3)
        song1, song2, song3 = add_songs_to_singers(3, 1)
        curr, is_group_song = _get_current_song()
        self.assertEqual(curr, song1)
        self.assertFalse(is_group_song)

        set_performed(1, 1)
        curr, is_group_song = _get_current_song()
        self.assertEqual(curr, song2)
        self.assertFalse(is_group_song)

        # Spotlight song #3
        SongRequest.objects.set_spotlight(song3)
        curr, is_group_song = _get_current_song()
        self.assertEqual(curr, song3)
        self.assertFalse(is_group_song)

        # Start a group songs (gets precedence)
        current_group_song = add_current_group_song("group", "song")
        curr, is_group_song = _get_current_song()
        self.assertEqual(curr, current_group_song.group_song)
        self.assertTrue(is_group_song)

        # Stop group song - go back to spotlit song
        current_group_song.end_song()
        curr, is_group_song = _get_current_song()
        self.assertEqual(curr, song3)
        self.assertFalse(is_group_song)

        # Stop spotlight - go back to regular order
        SongRequest.objects.remove_spotlight()
        curr, is_group_song = _get_current_song()
        self.assertEqual(curr, song2)
        self.assertFalse(is_group_song)

    def test_sort_lyrics_custom_lyrics(self):
        create_singers(1)
        [song] = add_songs_to_singers(1, 1)
        # Two fetched lyrics, one of them chosen as the default
        not_chosen = SongLyrics.objects.create(song_name=song.song_name, artist_name=song.musical, lyrics="Fetched",
                                               song_request=song)
        chosen = SongLyrics.objects.create(song_name="Other", artist_name=song.musical, lyrics="Chosen",
                                           song_request=song, default=True)
        # Without custom lyrics: the fetched lyrics in the usual order, the chosen default first
        self.assertEqual(_sort_lyrics(song), [chosen, not_chosen])

        # With custom lyrics in the song's field: only an unsaved stand-in for them, marked default
        song.custom_lyrics = "Custom words"
        song.save()
        [custom] = _sort_lyrics(song)
        self.assertTrue(custom.is_custom)
        self.assertIsNone(custom.id)
        self.assertEqual(custom.lyrics, "Custom words")
        self.assertEqual(custom.song_name, song.song_name)
        self.assertEqual(custom.artist_name, song.musical)
        self.assertTrue(custom.default)

        # Emptying the field directly gives the same fetched lyrics as before. The admin's Clear also removes their
        # default, which TestCustomLyricsAdmin covers.
        song.custom_lyrics = ''
        song.save()
        self.assertEqual(_sort_lyrics(song), [chosen, not_chosen])

    def test_sort_lyrics_genius_first(self):
        create_singers(1)
        [song] = add_songs_to_singers(1, 1)
        exact = SongLyrics.objects.create(song_name=song.song_name, artist_name=song.musical, lyrics="Exact",
                                          url="https://www.allmusicals.com/lyrics/x.htm", song_request=song)
        genius_1 = SongLyrics.objects.create(song_name="Other", artist_name=song.musical, lyrics="Genius 1",
                                             url="https://genius.com/first-lyrics", song_request=song)
        genius_2 = SongLyrics.objects.create(song_name="Other", artist_name=song.musical, lyrics="Genius 2",
                                             url="https://genius.com/second-lyrics", song_request=song)
        no_url = SongLyrics.objects.create(song_name="Other", artist_name=song.musical, lyrics="No URL",
                                           song_request=song)
        # Genius's first result goes above the exact match, its other results keep their usual place
        self.assertEqual(_sort_lyrics(song), [genius_1, exact, genius_2, no_url])

        # A chosen default still comes first
        no_url.default = True
        no_url.save()
        self.assertEqual(_sort_lyrics(song), [no_url, genius_1, exact, genius_2])

    def test_sort_lyrics_two_genius_sources_same_songs(self):
        create_singers(1)
        [song] = add_songs_to_singers(1, 1)
        exact = SongLyrics.objects.create(song_name=song.song_name, artist_name=song.musical, lyrics="Exact",
                                          url="https://www.allmusicals.com/lyrics/x.htm", song_request=song)
        # Both Genius parsers find the same two Genius songs, and save them through the real task
        same_results = [LyricsResult(lyrics="Genius 1", title="Other", artist=song.musical,
                                     url="https://genius.com/first-lyrics"),
                        LyricsResult(lyrics="Genius 2", title="Other", artist=song.musical,
                                     url="https://genius.com/second-lyrics")]
        with patch.object(GeniusApiParser, 'get_lyrics', return_value=same_results), \
                patch.object(GeniusExaParser, 'get_lyrics', return_value=same_results):
            get_lyrics_for_provider('GeniusApiParser', song.id, None)
            get_lyrics_for_provider('GeniusExaParser', song.id, None)

        api_1, api_2, exa_1, exa_2 = song.lyrics.exclude(id=exact.id).order_by('id')
        self.assertEqual(api_1.url, exa_1.url)
        # The first Genius lyric saved goes on top, its copy from the other source sorts like any other lyric
        self.assertEqual(_sort_lyrics(song), [api_1, exact, api_2, exa_1, exa_2])

    def test_lyrics_pages_with_custom_lyrics(self):
        user = login_singer(self)
        user.is_superuser = True
        user.save()
        create_singers([2])
        [song] = add_songs_to_singers([2], 1)
        SongLyrics.objects.create(song_name=song.song_name, artist_name=song.musical, lyrics="Fetched words",
                                  song_request=song)
        song.custom_lyrics = "Custom words"
        song.save()

        response = self.client.get(reverse('lyrics', args=(song.id,)))
        self.assertContains(response, "Custom words")
        self.assertNotContains(response, "Fetched words")
        self.assertNotContains(response, "Make Default")
        self.assertContains(response, "These are custom lyrics")

        response = self.client.get(reverse('alternative_lyrics', args=(song.id,)))
        self.assertContains(response, "Custom lyrics")
        self.assertContains(response, "This song has custom lyrics, so the ones we found are hidden")
        self.assertNotContains(response, "lyrics_by_id")

        SongRequest.objects.set_spotlight(song)
        response = self.client.get(reverse('current_lyrics'))
        self.assertEqual(get_json(response)['lyrics'], "Custom words")

        group_song = add_current_group_song("group", "song").group_song
        GroupSongRequest.objects.filter(id=group_song.id).update(custom_lyrics="Group custom words")

        response = self.client.get(reverse('group_lyrics', args=(group_song.id,)))
        self.assertContains(response, "Group custom words")
        self.assertContains(response, "These are custom lyrics")

        response = self.client.get(reverse('alternative_group_lyrics', args=(group_song.id,)))
        self.assertContains(response, "Custom lyrics")
        self.assertContains(response, "This song has custom lyrics, so the ones we found are hidden")

        response = self.client.get(reverse('current_lyrics'))
        self.assertEqual(get_json(response)['lyrics'], "Group custom words")

    def test_lyrics_pages_without_custom_lyrics(self):
        user = login_singer(self)
        user.is_superuser = True
        user.save()
        create_singers([2])
        [song] = add_songs_to_singers([2], 1)
        fetched = SongLyrics.objects.create(song_name=song.song_name, artist_name=song.musical, lyrics="Fetched words",
                                            song_request=song)

        response = self.client.get(reverse('lyrics', args=(song.id,)))
        self.assertContains(response, "Fetched words")
        self.assertContains(response, "Make Default")
        self.assertNotContains(response, "custom lyrics")

        response = self.client.get(reverse('alternative_lyrics', args=(song.id,)))
        self.assertContains(response, reverse('lyrics_by_id', args=(fetched.id,)))
        self.assertNotContains(response, "custom lyrics")


class TestCustomLyricsAdmin(TestCase):
    """
    Custom lyrics in the solo song admin. TestGroupSongCustomLyricsAdmin runs the same tests on a group song.
    """
    lyrics_url_name = 'lyrics'

    def setUp(self):
        self.client.force_login(Singer.objects.create_superuser(username='admin', password='admin'))
        self.song = self.create_song()
        # Three fetched lyrics for the song, the second of them chosen as its default
        self.song.lyrics.create(song_name=self.song.song_name, artist_name=self.song.musical, lyrics="First words")
        self.song.lyrics.create(song_name="Other", artist_name=self.song.musical, lyrics="Chosen words", default=True)
        self.song.lyrics.create(song_name="Third", artist_name="Someone", lyrics="Third words",
                                url="https://example.com/third")
        self.song.default_lyrics = True
        self.song.save()

    def create_song(self):
        create_singers([1])
        [song] = add_songs_to_singers([1], 1)
        return song

    def fetched_lyrics(self):
        """
        Everything stored for each of the song's fetched lyrics, to check a save left them untouched.
        """
        return list(self.song.lyrics.order_by('id').values())

    @property
    def changelist_url(self):
        return reverse(f'admin:song_signup_{self.song._meta.model_name}_changelist')

    @property
    def song_list_url(self):
        """
        The admin song list, filtered to "All Songs". Its default "Setlist" view only lists songs that have a place in
        the line, and the songs these tests create have none, so they wouldn't appear there.
        """
        return self.changelist_url + '?already_performed=not_scheduled'

    @staticmethod
    def change_url(song):
        return reverse(f'admin:song_signup_{song._meta.model_name}_change', args=(song.id,))

    def post_edit_page(self, song, button, **changes):
        """
        Submit the song's admin edit page as it is, with the given fields changed, through the given submit button.
        """
        form = self.client.get(self.change_url(song)).context['adminform'].form
        data = {}
        for name, field in form.fields.items():
            value = changes.get(name, form[name].value())
            if isinstance(field.widget, MultiWidget):
                for i, part in enumerate(field.widget.decompress(value)):
                    data[f'{name}_{i}'] = '' if part is None else part
            elif isinstance(value, bool):
                if value:
                    data[name] = 'on'
            elif value is not None:
                data[name] = value
        data.update(button)
        return self.client.post(self.change_url(song), data)

    def test_edit_page_has_the_buttons(self):
        response = self.client.get(self.change_url(self.song))
        fields = list(response.context['adminform'].form.fields)
        self.assertEqual(fields[fields.index('performance_time') + 1], 'custom_lyrics')
        self.assertContains(response, f'name="_save" value="{SAVE_CUSTOM_LYRICS}"')
        self.assertContains(response, f'name="_continue" value="{CLEAR_CUSTOM_LYRICS}" '
                                      f'onclick="this.form.elements[\'custom_lyrics\'].value = \'\';"')

    def test_save_custom_lyrics(self):
        self.song.default_lyrics = False
        self.song.save()
        fetched_before = self.fetched_lyrics()

        response = self.post_edit_page(self.song, {'_save': SAVE_CUSTOM_LYRICS}, custom_lyrics="Custom words")
        self.assertRedirects(response, self.changelist_url)

        self.song.refresh_from_db()
        self.assertEqual(self.song.custom_lyrics, "Custom words")
        self.assertTrue(self.song.default_lyrics)
        # The fetched lyrics, their text and default mark included, are untouched while the custom lyrics override them
        self.assertEqual(self.fetched_lyrics(), fetched_before)

    def test_custom_lyrics_from_the_regular_save(self):
        self.song.default_lyrics = False
        self.song.save()

        fetched_before = self.fetched_lyrics()

        response = self.post_edit_page(self.song, {'_save': 'Save'}, custom_lyrics="Custom words")
        self.assertRedirects(response, self.changelist_url)
        self.song.refresh_from_db()
        self.assertEqual(self.song.custom_lyrics, "Custom words")
        self.assertTrue(self.song.default_lyrics)
        self.assertEqual(self.fetched_lyrics(), fetched_before)

    def test_clear_custom_lyrics(self):
        self.song.custom_lyrics = "Custom words"
        self.song.save()
        fetched_before = self.fetched_lyrics()

        # Clear empties the box in the browser before submitting
        response = self.post_edit_page(self.song, {'_continue': CLEAR_CUSTOM_LYRICS}, custom_lyrics='')
        self.assertRedirects(response, self.change_url(self.song))

        self.song.refresh_from_db()
        self.assertEqual(self.song.custom_lyrics, '')
        self.assertFalse(self.song.default_lyrics)
        # The fetched lyrics are all kept as they were, except that none is default any more
        self.assertEqual(self.fetched_lyrics(), [{**lyric, 'default': False} for lyric in fetched_before])

    def test_emptying_the_box_by_hand_clears(self):
        self.song.custom_lyrics = "Custom words"
        self.song.save()
        fetched_before = self.fetched_lyrics()

        response = self.post_edit_page(self.song, {'_save': 'Save'}, custom_lyrics='')
        self.assertRedirects(response, self.changelist_url)

        self.song.refresh_from_db()
        self.assertEqual(self.song.custom_lyrics, '')
        self.assertFalse(self.song.default_lyrics)
        # The same as Clear: the fetched lyrics are all kept as they were, except that none is default any more
        self.assertEqual(self.fetched_lyrics(), [{**lyric, 'default': False} for lyric in fetched_before])

    def test_saves_without_custom_lyrics_are_untouched(self):
        fetched_before = self.fetched_lyrics()

        # The edit page saved with an empty box keeps the fetched lyrics as they were, and the tick
        self.post_edit_page(self.song, {'_save': 'Save'}, found_music=True)
        self.song.refresh_from_db()
        self.assertTrue(self.song.default_lyrics)
        self.assertEqual(self.fetched_lyrics(), fetched_before)

        # Clear on an empty box changes nothing either
        self.post_edit_page(self.song, {'_continue': CLEAR_CUSTOM_LYRICS}, custom_lyrics='')
        self.song.refresh_from_db()
        self.assertTrue(self.song.default_lyrics)
        self.assertEqual(self.fetched_lyrics(), fetched_before)

    def set_list_tick(self, ticked):
        """
        Tick or untick the song's "Set Default Lyrics" in the song list and save the list, as Shani does there.
        """
        data = {'form-TOTAL_FORMS': '1', 'form-INITIAL_FORMS': '1', 'form-MIN_NUM_FORMS': '0',
                'form-MAX_NUM_FORMS': '1000', 'form-0-id': str(self.song.id), '_save': 'Save'}
        if ticked:
            data['form-0-default_lyrics'] = 'on'
        response = self.client.post(self.song_list_url, data)
        self.assertEqual(response.status_code, 302)

    def test_list_tick_and_untick(self):
        # The list's ticks save without the custom lyrics box, so they only ever change the tick itself
        for custom_lyrics in ("Custom words", ''):
            with self.subTest(custom_lyrics=custom_lyrics):
                self.song.custom_lyrics = custom_lyrics
                self.song.default_lyrics = True
                self.song.save()
                fetched_before = self.fetched_lyrics()

                self.set_list_tick(False)
                self.song.refresh_from_db()
                self.assertFalse(self.song.default_lyrics)
                self.assertEqual(self.song.custom_lyrics, custom_lyrics)
                self.assertEqual(self.fetched_lyrics(), fetched_before)

                self.set_list_tick(True)
                self.song.refresh_from_db()
                self.assertTrue(self.song.default_lyrics)
                self.assertEqual(self.song.custom_lyrics, custom_lyrics)
                self.assertEqual(self.fetched_lyrics(), fetched_before)

    def test_list_link_text(self):
        response = self.client.get(self.song_list_url)
        self.assertContains(response, f'<a href="{reverse(self.lyrics_url_name, args=(self.song.id,))}">Lyrics</a>', html=True)

        self.song.custom_lyrics = "Custom words"
        self.song.save()
        response = self.client.get(self.song_list_url)
        self.assertContains(response, f'<a href="{reverse(self.lyrics_url_name, args=(self.song.id,))}">Custom</a>', html=True)


class TestGroupSongCustomLyricsAdmin(TestCustomLyricsAdmin):
    """
    The custom lyrics admin tests on a group song. Every admin save of a group song also re-fetches its lyrics, which
    deletes and recreates them. That is turned off here, so no real fetch is queued and the tests can compare the
    fetched lyrics.
    """
    lyrics_url_name = 'group_lyrics'

    def setUp(self):
        get_lyrics = patch('song_signup.tasks.get_lyrics.delay')
        get_lyrics.start()
        self.addCleanup(get_lyrics.stop)
        super().setUp()

    def create_song(self):
        return GroupSongRequest.objects.create(song_name="Group", musical="Song")

    @property
    def song_list_url(self):
        # The group song list shows every group song by default
        return self.changelist_url


class TestAddSongView(TestViews):
    def setUp(self):
        self.shani = Singer.objects.create_user(username='shani_wahrman', first_name='Shani', last_name='Wahrman',
                                                is_audience=False, is_superuser=True)
        self.alon = Singer.objects.create_user(username='alon_aviv', first_name='Alon', last_name='Aviv', is_audience=False,
                                          is_superuser=True)
        self.user = login_singer(self, user_id=99)

    def test_add_song(self):
        [singer2] = create_singers([2], num_songs=2)
        audience3, audience4 = create_audience([3, 4])

        response = self.client.get(reverse('add_song'))
        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'song_signup/add_song.html')

        self.assertListEqual(response.context['possible_partners'],
                             [self.shani, self.alon, audience3, audience4, singer2])

        [singer5, singer6, singer7] = create_singers([5, 6, 7], num_songs=2)
        audience8, audience9 = create_audience([8, 9])
        singer6.is_active = False
        singer6.save()

        audience9.is_active = False
        audience9.save()


        response = self.client.get(reverse('add_song'))
        self.assertEqual(response.status_code, 200)
        self.assertListEqual(response.context['possible_partners'],
                             [self.shani,
                              self.alon,
                              audience3,
                              audience4,
                              audience8,
                              singer2,
                              singer5,
                              singer7
                              ])

    def test_audience_superuser_not_in_possible_partners(self):
        """Superusers marked as audience are admin-only (e.g. Lee) and should not appear as duet partners.
        Superusers who are performers (e.g. Shani, Alon) should still appear."""
        lee = Singer.objects.create_user(username='lee_ballan', first_name='Lee', last_name='Ballan',
                                         is_superuser=True, is_audience=True)
        response = self.client.get(reverse('add_song'))
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(lee, response.context['possible_partners'])
        self.assertIn(self.shani, response.context['possible_partners'])
        self.assertIn(self.alon, response.context['possible_partners'])

class TestTrivia(TestViews):
    def setUp(self):
        self.default_fonts = dict(
            question_font_size_mobile=25,
            question_font_size_live_lyrics=60,
            choices_font_size=20
        )
        self.question_data = dict(
            question="When was Disney founded?",
            choiceA="1948",
            choiceB="1923",
            choiceC="1918",
            choiceD="1939",
            answer=2,
        )
        self.question = TriviaQuestion.objects.create(**self.question_data)
        self.basic_expected_question = dict(**self.question_data,
            winner=None,
            answer_text="1923",
            image=None,
            **self.default_fonts
        )
class TestGetActiveQuestion(TestTrivia):
    def test_get_active_question(self):
        self.question.is_active = True
        self.question.save()

        expected_data = self.basic_expected_question
        response = self.client.get(reverse('get_active_question'))
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.data, expected_data)

    def test_no_active_question(self):
        response = self.client.get(reverse('get_active_question'))
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.data, {})

    @patch.object(TriviaQuestion, 'WINNER_DISPLAY_DELAY', 0)
    def test_winner(self):
        self.question.is_active = True
        self.question.save()

        # No winners yet
        select_trivia_answer(self.question, 1, user_id=1)
        select_trivia_answer(self.question, 1, user_id=2, is_audience=True)
        select_trivia_answer(self.question, 3, user_id=3, is_audience=True)
        select_trivia_answer(self.question, 4, user_id=4)

        expected_data = self.basic_expected_question
        response = self.client.get(reverse('get_active_question'))
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.data, expected_data)

        [winner] = create_singers(singer_ids=[5])
        select_trivia_answer(self.question, 2, user=winner)

        expected_data['winner'] = winner.get_full_name()
        response = self.client.get(reverse('get_active_question'))
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.data, expected_data)

    def test_question_image(self):
        [os.remove(file) for file in glob.glob('media/trivia-questions/test_img*')]

        self.question.is_active = True
        with open('song_signup/tests/test_img.png', 'rb') as img:
            self.question.image = File(img, name='test_img.png')
            self.question.save()

            expected_data = self.basic_expected_question
            expected_data['image'] = "/media/trivia-questions/test_img.png"

            response = self.client.get(reverse('get_active_question'))
            self.assertEqual(response.status_code, 200)
            self.assertDictEqual(response.data, expected_data)

    def test_several_winners(self):
        """
        Only the first person to select the answer is the winner
        """
        with freeze_time(time_to_freeze=TEST_START_TIME) as frozen_time:
            self.question.is_active = True
            self.question.save()

            winner1, winner2 = create_singers(singer_ids=[1, 2])
            winner3 = create_audience(audience_ids=[3])

            select_trivia_answer(self.question, 2, user=winner1)
            frozen_time.tick(2)
            select_trivia_answer(self.question, 2, user=winner1)
            frozen_time.tick(7)
            select_trivia_answer(self.question, 2, user=winner1)

            expected_data = self.basic_expected_question  # winner=None
            response = self.client.get(reverse('get_active_question'))
            self.assertEqual(response.status_code, 200)
            self.assertDictEqual(response.data, expected_data)

            frozen_time.tick(6)  # 15 seconds after the first winner selected the question

            expected_data['winner'] = winner1.get_full_name()
            response = self.client.get(reverse('get_active_question'))
            self.assertEqual(response.status_code, 200)
            self.assertDictEqual(response.data, expected_data)


    @patch.object(TriviaQuestion, 'WINNER_DISPLAY_DELAY', 0)
    def test_several_questions(self):
        singer1, singer2 = create_singers(singer_ids=[1, 2])
        audience3, audience4, audience5 = create_audience(audience_ids=[3, 4, 5])

        # First question
        self.question.is_active = True
        self.question.save()

        select_trivia_answer(self.question, 1, user=singer1)
        select_trivia_answer(self.question, 2, user=singer2)
        select_trivia_answer(self.question, 3, user=audience3)
        select_trivia_answer(self.question, 4, user=audience4)
        select_trivia_answer(self.question, 4, user=audience5)

        expected_data = self.basic_expected_question
        expected_data['winner'] = singer2.get_full_name()

        response = self.client.get(reverse('get_active_question'))
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.data, expected_data)

        # Second question
        self.question.is_active = False
        self.question.save()

        question_data2 = dict(
            question="Who's afraid of the big bad wolf?",
            choiceA="The pigs",
            choiceB="The cars",
            choiceC="The toys",
            choiceD="The feelings",
            answer=1,
            **self.default_fonts
        )
        question2 = TriviaQuestion.objects.create(**question_data2, is_active=True)
        select_trivia_answer(question2, 1, user=singer1)
        select_trivia_answer(question2, 2, user=singer2)
        select_trivia_answer(question2, 3, user=audience3)
        select_trivia_answer(question2, 4, user=audience4)
        select_trivia_answer(question2, 4, user=audience5)

        expected_data = dict(**question_data2,
                             winner=singer1.get_full_name(),
                             answer_text="The pigs",
                             image=None
                             )
        response = self.client.get(reverse('get_active_question'))
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.data, expected_data)

        # Third question
        question2.is_active = False
        question2.save()

        question_data3 = dict(
            question="Which of these characters is NOT voiced by the same actor?",
            choiceA="Winnie the Pooh",
            choiceB="Kaa",
            choiceC="The Chesier Cat",
            choiceD="The White Rabbit",
            answer=4,
            **self.default_fonts
        )
        question3 = TriviaQuestion.objects.create(**question_data3, is_active=True)
        select_trivia_answer(question3, 1, user=singer1)
        select_trivia_answer(question3, 2, user=singer2)
        select_trivia_answer(question3, 3, user=audience3)
        select_trivia_answer(question3, 3, user=audience4)
        select_trivia_answer(question3, 4, user=audience5)

        expected_data = dict(**question_data3,
                             winner=audience5.get_full_name(),
                             answer_text="The White Rabbit",
                             image=None
                             )
        response = self.client.get(reverse('get_active_question'))
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.data, expected_data)


class TestSelectTriviaAnswer(TestTrivia):
    def test_select_answer(self):
        self.question.is_active = True
        self.question.save()
        user = login_singer(self)

        response = self.client.post(reverse('select_trivia_answer'), data={'answer-id': 1})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data, {})
        self.assertEqual(user.trivia_responses.count(), 1)

        trivia_response = user.trivia_responses.first()
        self.assertEqual(trivia_response.question, self.question)
        self.assertEqual(trivia_response.user, user)
        self.assertEqual(trivia_response.choice, 1)
        self.assertFalse(trivia_response.is_correct)

    def test_select_correct_answer(self):
        self.question.is_active = True
        self.question.save()
        user = login_audience(self)

        response = self.client.post(reverse('select_trivia_answer'), data={'answer-id': 2})
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.data, {})

        trivia_response = user.trivia_responses.first()
        self.assertTrue(trivia_response.is_correct)

        response = self.client.post(reverse('select_trivia_answer'), data={'answer-id': 3})
        self._assert_user_error(response, "User already selected a question", status=409)

    def test_no_question(self):
        user = login_singer(self)

        response = self.client.post(reverse('select_trivia_answer'), data={'answer-id': 3})
        self._assert_user_error(response, "No active question")


class TestGetSelectedAnswer(TestTrivia):
    def test_get_answer(self):
        self.question.is_active = True
        self.question.save()
        user = login_audience(self)

        select_trivia_answer(self.question, 3, user=user)

        response = self.client.get(reverse('get_selected_answer'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data['choice'], 3)

    def test_no_answer(self):
        self.question.is_active = True
        self.question.save()
        user = login_audience(self)

        response = self.client.get(reverse('get_selected_answer'))
        self._assert_user_error(response, "User hasn't selected an answer for the active question", status=404)

    def test_no_question(self):
        self.question.is_active = True
        self.question.save()
        user = login_audience(self)

        select_trivia_answer(self.question, 3, user=user)
        self.question.is_active = False
        self.question.save()

        response = self.client.get(reverse('get_selected_answer'))
        self._assert_user_error(response, "User hasn't selected an answer for the active question", status=404)


class TestTriviaTemplates(TestTrivia):
    def test_deactivate_trivia(self):
        self.question.is_active = True
        self.question.save()
        user = login_singer(self)
        user.is_superuser = True
        user.save()

        response = self.client.get(reverse('deactivate_trivia'))
        self.assertRedirects(response, '/admin/song_signup/triviaquestion', target_status_code=301)

        self.question.refresh_from_db()
        self.assertFalse(self.question.is_active)

class TestRaffle(TestViews):
    def setUp(self):
        # Log in as superuser
        user = login_singer(self, user_id=999)
        user.is_superuser = True
        user.save()

    def _end_raffle_assert_winner(self, winner, winner_name):
        self.assertEqual(str(winner), winner_name)
        self.assertTrue(winner.is_audience)
        self.assertTrue(winner.raffle_winner)
        self.assertTrue(winner.active_raffle_winner)

        response = self.client.get(reverse('get_active_raffle_winner'))
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.data, dict(id=winner.id, full_name=winner.get_full_name()))

        res = self.client.get(reverse('end_raffle'))
        self.assertRedirects(res, '/admin/song_signup/songrequest', target_status_code=301)
        winner.refresh_from_db()
        self.assertFalse(winner.active_raffle_winner)

        response = self.client.get(reverse('get_active_raffle_winner'))
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.data, {})

    def _assert_no_participants(self):
        res = self.client.get(reverse('start_raffle'))
        self.assertRedirects(res, '/admin/song_signup/songrequest', target_status_code=301)
        self.assertEqual(self.client.session['raffle_winner'], 'NO RAFFLE PARTICIPANTS')

        winners = Singer.objects.filter(raffle_winner=True)
        self.assertFalse(winners.exists())

        response = self.client.get(reverse('get_active_raffle_winner'))
        self.assertEqual(response.status_code, 200)
        self.assertDictEqual(response.data, {})

    def test_raffle(self):
        participants = set(create_audience(3))
        participate_in_raffle(participants)
        create_singers(3)
        create_audience([4, 5, 6])
        winners = set()

        res = self.client.get(reverse('start_raffle'))
        self.assertRedirects(res, '/admin/song_signup/songrequest', target_status_code=301)
        winner1_name = self.client.session['raffle_winner']

        [winner1] = Singer.objects.filter(active_raffle_winner=True)
        self._end_raffle_assert_winner(winner1, winner1_name)
        winners.add(winner1)

        res = self.client.get(reverse('start_raffle'))
        self.assertRedirects(res, '/admin/song_signup/songrequest', target_status_code=301)
        winner2_name = self.client.session['raffle_winner']

        [winner2] = Singer.objects.filter(active_raffle_winner=True)
        self._end_raffle_assert_winner(winner2, winner2_name)
        winners.add(winner2)

        res = self.client.get(reverse('start_raffle'))
        self.assertRedirects(res, '/admin/song_signup/songrequest', target_status_code=301)
        winner3_name = self.client.session['raffle_winner']

        [winner3] = Singer.objects.filter(active_raffle_winner=True)
        self._end_raffle_assert_winner(winner3, winner3_name)
        winners.add(winner3)

        self.assertSetEqual(participants, winners)

    def test_no_participants(self):
        singers = create_singers(3)
        participate_in_raffle(singers) # Verify that singers can never be winners
        create_audience(3)

        self._assert_no_participants()

    def test_no_active_participants(self):
        singers = create_singers(3)
        participate_in_raffle(singers) # Verify that singers can never be winners
        audiences = create_audience(3)
        participate_in_raffle(audiences)

        for audience in audiences:
            audience.is_active = False
            audience.save()

        self._assert_no_participants()

    def test_get_raffle_participants_no_active_winner(self):
        """Test get_raffle_participants returns empty list when no active winner."""
        participants = create_audience(3)
        participate_in_raffle(participants)

        response = self.client.get(reverse('get_raffle_participants'))
        self.assertEqual(response.status_code, 200)
        self.assertIn('participants', response.data)
        self.assertEqual(len(response.data['participants']), 0)

    def test_get_raffle_participants_with_winner(self):
        """Test get_raffle_participants with an active winner - basic functionality."""
        participants = create_audience(3)
        participate_in_raffle(participants)

        # Start a raffle to create a winner
        self.client.get(reverse('start_raffle'))
        winner = Singer.objects.filter(active_raffle_winner=True).first()
        self.assertIsNotNone(winner)

        response = self.client.get(reverse('get_raffle_participants'))
        self.assertEqual(response.status_code, 200)
        self.assertIn('participants', response.data)

        participants_list = response.data['participants']
        self.assertEqual(len(participants_list), 6)

        # Verify all participants have required fields
        for p in participants_list:
            self.assertIn('id', p)
            self.assertIn('full_name', p)
            self.assertIn('is_winner', p)

        # Find all winner occurrences
        winner_items = [p for p in participants_list if p['id'] == winner.id]
        # Winner should appear twice (once in each cycle)
        self.assertEqual(len(winner_items), 2)

        # First occurrence should have is_winner=False, second should have is_winner=True
        first_winner_index = next(i for i, p in enumerate(participants_list) if p['id'] == winner.id)
        second_winner_index = next(i for i, p in enumerate(participants_list[first_winner_index + 1:], start=first_winner_index + 1) if p['id'] == winner.id)

        self.assertFalse(participants_list[first_winner_index]['is_winner'])
        self.assertTrue(participants_list[second_winner_index]['is_winner'])

    def test_get_raffle_participants_winner_in_both_cycles(self):
        """Test that winner appears in both cycles of the doubled list."""
        participants = create_audience(3)
        participate_in_raffle(participants)

        self.client.get(reverse('start_raffle'))
        winner = Singer.objects.filter(active_raffle_winner=True).first()

        response = self.client.get(reverse('get_raffle_participants'))
        participants_list = response.data['participants']

        # Winner should appear exactly twice
        winner_count = sum(1 for p in participants_list if p['id'] == winner.id)
        self.assertEqual(winner_count, 2)

        # Find both occurrences
        winner_indices = [i for i, p in enumerate(participants_list) if p['id'] == winner.id]
        self.assertEqual(len(winner_indices), 2)

        # First half and second half should each have one winner
        mid_point = len(participants_list) // 2
        first_half_winners = sum(1 for i in winner_indices if i < mid_point)
        second_half_winners = sum(1 for i in winner_indices if i >= mid_point)
        self.assertEqual(first_half_winners, 1)
        self.assertEqual(second_half_winners, 1)

    def test_get_raffle_participants_first_winner_is_false(self):
        """Test that first winner occurrence has is_winner=False."""
        participants = create_audience(2)
        participate_in_raffle(participants)

        self.client.get(reverse('start_raffle'))
        winner = Singer.objects.filter(active_raffle_winner=True).first()

        response = self.client.get(reverse('get_raffle_participants'))
        participants_list = response.data['participants']

        # Find first winner occurrence
        first_winner_index = next(i for i, p in enumerate(participants_list) if p['id'] == winner.id)
        self.assertFalse(participants_list[first_winner_index]['is_winner'],
                        "First winner occurrence should have is_winner=False")

    def test_get_raffle_participants_second_winner_is_true(self):
        """Test that second winner occurrence has is_winner=True."""
        participants = create_audience(2)
        participate_in_raffle(participants)

        self.client.get(reverse('start_raffle'))
        winner = Singer.objects.filter(active_raffle_winner=True).first()

        response = self.client.get(reverse('get_raffle_participants'))
        participants_list = response.data['participants']

        # Find both winner occurrences
        winner_indices = [i for i, p in enumerate(participants_list) if p['id'] == winner.id]
        self.assertEqual(len(winner_indices), 2)

        # Second occurrence should have is_winner=True
        self.assertTrue(participants_list[winner_indices[1]]['is_winner'],
                       "Second winner occurrence should have is_winner=True")

    def test_get_raffle_participants_list_is_doubled(self):
        """Test that the list is properly doubled."""
        participants = create_audience(3)
        participate_in_raffle(participants)

        self.client.get(reverse('start_raffle'))

        response = self.client.get(reverse('get_raffle_participants'))
        participants_list = response.data['participants']

        # Should have 6 items (3 participants doubled)
        self.assertEqual(len(participants_list), 6)

        # First half and second half should have same participant IDs (in same order after doubling)
        mid_point = len(participants_list) // 2
        first_half_ids = [p['id'] for p in participants_list[:mid_point]]
        second_half_ids = [p['id'] for p in participants_list[mid_point:]]

        self.assertEqual(first_half_ids, second_half_ids)

    def test_get_raffle_participants_only_winner(self):
        """Test edge case where winner is the only participant."""
        # Create one participant who will be the winner
        participant = create_audience(1)[0]
        participate_in_raffle([participant])

        self.client.get(reverse('start_raffle'))
        winner = Singer.objects.filter(active_raffle_winner=True).first()
        self.assertEqual(winner.id, participant.id)

        response = self.client.get(reverse('get_raffle_participants'))
        participants_list = response.data['participants']

        # Should have 2 items (1 participant doubled)
        self.assertEqual(len(participants_list), 2)

        # Both should be the winner
        self.assertEqual(participants_list[0]['id'], winner.id)
        self.assertEqual(participants_list[1]['id'], winner.id)

        # First should have is_winner=False, second should have is_winner=True
        self.assertFalse(participants_list[0]['is_winner'])
        self.assertTrue(participants_list[1]['is_winner'])

    def test_get_raffle_participants_excludes_previous_winners(self):
        """Test that previous winners (no longer active) are excluded."""
        participants = create_audience(3)
        participate_in_raffle(participants)

        # Start and end a raffle
        self.client.get(reverse('start_raffle'))
        first_winner = Singer.objects.filter(active_raffle_winner=True).first()
        self.client.get(reverse('end_raffle'))

        # First winner should no longer be active
        first_winner.refresh_from_db()
        self.assertTrue(first_winner.raffle_winner)
        self.assertFalse(first_winner.active_raffle_winner)

        # Start another raffle with remaining participants
        self.client.get(reverse('start_raffle'))
        second_winner = Singer.objects.filter(active_raffle_winner=True).first()

        response = self.client.get(reverse('get_raffle_participants'))
        participants_list = response.data['participants']

        # First winner should not be in the list
        participant_ids = [p['id'] for p in participants_list]
        self.assertNotIn(first_winner.id, participant_ids)

        # Second winner should be in the list
        self.assertIn(second_winner.id, participant_ids)

    def test_get_raffle_participants_excludes_inactive(self):
        """Test that inactive participants are excluded."""
        participants = create_audience(3)
        participate_in_raffle(participants)

        # Make one inactive
        participants[0].is_active = False
        participants[0].save()

        self.client.get(reverse('start_raffle'))

        response = self.client.get(reverse('get_raffle_participants'))
        participants_list = response.data['participants']

        participant_ids = [p['id'] for p in participants_list]
        # Inactive participant should not be in list
        self.assertNotIn(participants[0].id, participant_ids)

        self.assertEqual(len(participants_list), 6)

    def test_get_raffle_participants_randomization(self):
        """Test that the order is randomized on each call."""
        participants = create_audience(5)
        participate_in_raffle(participants)

        self.client.get(reverse('start_raffle'))

        # Get the list multiple times and collect orders
        orders = []
        for _ in range(10):
            response = self.client.get(reverse('get_raffle_participants'))
            participants_list = response.data['participants']
            # Get first half IDs (before doubling) - but since it's doubled, get first 3 items
            mid_point = len(participants_list) // 2
            first_half_ids = tuple([p['id'] for p in participants_list[:mid_point]])
            orders.append(first_half_ids)

        # Check if we got at least 2 different orders (very likely with randomization)
        unique_orders = set(orders)
        self.assertGreater(len(unique_orders), 1,
                          "Randomization should produce different orders across multiple calls")
