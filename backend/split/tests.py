from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from rest_framework.exceptions import APIException
from rest_framework.test import APITestCase

from users.tests import ForceVerifyEmailAPIClient

from .models import ExpenseGroup, GroupMember
from .services import split_equal


def make_user(email, first_name="Test"):
    return get_user_model().objects.create_user(
        first_name=first_name, last_name="User", email=email, password="pw-12345-abc")


class GroupMemberConstraintTest(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = make_user("dewi@gmail.com")
        cls.group = ExpenseGroup.objects.create(name="Trip", currency="EUR", created_by=cls.user)

    def assert_integrity_error(self, **kwargs):
        with self.assertRaises(IntegrityError), transaction.atomic():
            GroupMember.objects.create(group=self.group, **kwargs)

    def test_same_user_twice_in_group_fails(self):
        GroupMember.objects.create(group=self.group, user=self.user)
        self.assert_integrity_error(user=self.user)

    def test_ghost_without_display_name_fails(self):
        self.assert_integrity_error(user=None, display_name="")

    def test_duplicate_ghost_name_in_group_fails(self):
        GroupMember.objects.create(group=self.group, display_name="Mom")
        self.assert_integrity_error(display_name="Mom")

    def test_same_ghost_name_in_other_group_ok(self):
        other = ExpenseGroup.objects.create(name="Flat", currency="EUR", created_by=self.user)
        GroupMember.objects.create(group=self.group, display_name="Mom")
        GroupMember.objects.create(group=other, display_name="Mom")

    def test_ghost_flag(self):
        ghost = GroupMember.objects.create(group=self.group, display_name="Mom")
        real = GroupMember.objects.create(group=self.group, user=self.user)
        self.assertTrue(ghost.is_ghost)
        self.assertFalse(real.is_ghost)


class GroupViewTest(APITestCase):
    client_class = ForceVerifyEmailAPIClient
    list_url = reverse('split:group-listcreate')

    @classmethod
    def setUpTestData(cls):
        cls.user = make_user("dewi@gmail.com", "Dewi")
        cls.other = make_user("putra@gmail.com", "Putra")

    def setUp(self):
        self.client.force_authenticate(user=self.user)

    def test_create_group_adds_creator_as_member(self):
        response = self.client.post(self.list_url, {"name": "Trip", "currency": "EUR"})
        self.assertEqual(response.status_code, 201)
        group = ExpenseGroup.objects.get()
        self.assertEqual(group.created_by, self.user)
        member = group.members.get()
        self.assertEqual(member.user, self.user)
        self.assertEqual(member.status, GroupMember.Status.ACTIVE)
        self.assertEqual(len(response.data['members']), 1)

    def test_create_group_invalid_currency_fails(self):
        response = self.client.post(self.list_url, {"name": "Trip", "currency": "XXX"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(ExpenseGroup.objects.count(), 0)
        self.assertEqual(GroupMember.objects.count(), 0)

    def test_create_ignores_created_by_and_archived_at(self):
        self.client.post(self.list_url, {
            "name": "Trip", "currency": "EUR",
            "created_by": self.other.id, "archived_at": "2026-01-01T00:00:00Z"})
        group = ExpenseGroup.objects.get()
        self.assertEqual(group.created_by, self.user)
        self.assertIsNone(group.archived_at)

    def test_list_only_shows_own_groups(self):
        mine = ExpenseGroup.objects.create(name="Mine", currency="EUR", created_by=self.user)
        GroupMember.objects.create(group=mine, user=self.user)
        theirs = ExpenseGroup.objects.create(name="Theirs", currency="EUR", created_by=self.other)
        GroupMember.objects.create(group=theirs, user=self.other)

        response = self.client.get(self.list_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual([g['name'] for g in response.data['results']], ["Mine"])

    def test_list_excludes_group_after_leaving(self):
        group = ExpenseGroup.objects.create(name="Old", currency="EUR", created_by=self.user)
        GroupMember.objects.create(group=group, user=self.user, status=GroupMember.Status.LEFT)
        response = self.client.get(self.list_url)
        self.assertEqual(response.data['results'], [])

    def test_list_has_no_duplicates_with_multiple_members(self):
        group = ExpenseGroup.objects.create(name="Trip", currency="EUR", created_by=self.user)
        GroupMember.objects.create(group=group, user=self.user)
        GroupMember.objects.create(group=group, user=self.other)
        response = self.client.get(self.list_url)
        self.assertEqual(len(response.data['results']), 1)

    def test_retrieve_shows_members(self):
        group = ExpenseGroup.objects.create(name="Trip", currency="EUR", created_by=self.user)
        GroupMember.objects.create(group=group, user=self.user)
        GroupMember.objects.create(group=group, user=self.other)
        response = self.client.get(reverse('split:group-retrieve', kwargs={'id': group.id}))
        self.assertEqual(response.status_code, 200)
        self.assertEqual({m['name'] for m in response.data['members']}, {"Dewi User", "Putra User"})
        self.assertNotIn('view_token_hash', response.data['members'][0])

    def test_retrieve_non_member_gets_404(self):
        group = ExpenseGroup.objects.create(name="Theirs", currency="EUR", created_by=self.other)
        GroupMember.objects.create(group=group, user=self.other)
        response = self.client.get(reverse('split:group-retrieve', kwargs={'id': group.id}))
        self.assertEqual(response.status_code, 404)

    def test_unauthenticated_rejected(self):
        self.client.force_authenticate(user=None)
        self.assertEqual(self.client.get(self.list_url).status_code, 401)
        self.assertEqual(self.client.post(self.list_url, {"name": "x", "currency": "EUR"}).status_code, 401)

    def test_retrieve_unauthenticated_rejected(self):
        group = ExpenseGroup.objects.create(name="Trip", currency="EUR", created_by=self.user)
        GroupMember.objects.create(group=group, user=self.user)
        self.client.force_authenticate(user=None)
        response = self.client.get(reverse('split:group-retrieve', kwargs={'id': group.id}))
        self.assertEqual(response.status_code, 401)

    def test_retrieve_group_after_leaving_gets_404(self):
        group = ExpenseGroup.objects.create(name="Old", currency="EUR", created_by=self.user)
        GroupMember.objects.create(group=group, user=self.user, status=GroupMember.Status.LEFT)
        response = self.client.get(reverse('split:group-retrieve', kwargs={'id': group.id}))
        self.assertEqual(response.status_code, 404)

    def test_create_rolls_back_group_when_member_creation_fails(self):
        # assertLogs replaces django.request's AdminEmailHandler, whose traceback rendering
        # crashes on this Django/Python combo for any 5xx response
        with patch('split.views.GroupMember.objects.create', side_effect=APIException("boom")), \
                self.assertLogs('django.request', level='ERROR'):
            response = self.client.post(self.list_url, {"name": "Trip", "currency": "EUR"})
        self.assertEqual(response.status_code, 500)
        self.assertEqual(ExpenseGroup.objects.count(), 0)
        self.assertEqual(GroupMember.objects.count(), 0)


class GroupUnverifiedEmailTest(APITestCase):
    # plain APIClient on purpose: ForceVerifyEmailAPIClient would mark the user as verified
    list_url = reverse('split:group-listcreate')

    @classmethod
    def setUpTestData(cls):
        cls.user = make_user("dewi@gmail.com", "Dewi")
        cls.group = ExpenseGroup.objects.create(name="Trip", currency="EUR", created_by=cls.user)
        GroupMember.objects.create(group=cls.group, user=cls.user)

    def setUp(self):
        self.assertFalse(self.user.is_verified)
        self.client.force_authenticate(user=self.user)

    def test_list_rejected(self):
        self.assertEqual(self.client.get(self.list_url).status_code, 403)

    def test_create_rejected(self):
        response = self.client.post(self.list_url, {"name": "New", "currency": "EUR"})
        self.assertEqual(response.status_code, 403)
        self.assertEqual(ExpenseGroup.objects.count(), 1)

    def test_retrieve_rejected(self):
        response = self.client.get(reverse('split:group-retrieve', kwargs={'id': self.group.id}))
        self.assertEqual(response.status_code, 403)


class SplitEqualTest(SimpleTestCase):
    def test_even_split(self):
        self.assertEqual(split_equal(Decimal('100.00'), 4), [Decimal('25.00')] * 4)

    def test_single_person_gets_everything(self):
        self.assertEqual(split_equal(Decimal('3.00'), 1), [Decimal('3.00')])

    def test_remainder_of_one_cent_goes_to_first_person(self):
        self.assertEqual(
            split_equal(Decimal('100.00'), 3),
            [Decimal('33.34'), Decimal('33.33'), Decimal('33.33')])

    def test_remainder_of_two_cents_goes_to_first_two_people(self):
        self.assertEqual(
            split_equal(Decimal('10.01'), 3),
            [Decimal('3.34'), Decimal('3.34'), Decimal('3.33')])

    def test_amount_smaller_than_one_cent_per_person_gives_zero_shares(self):
        self.assertEqual(split_equal(Decimal('0.01'), 2), [Decimal('0.01'), Decimal('0')])

    def test_integer_amount_without_decimals(self):
        self.assertEqual(sum(split_equal(Decimal('10'), 3)), Decimal('10'))

    def test_trailing_zeros_beyond_two_places_accepted(self):
        self.assertEqual(
            split_equal(Decimal('10.000'), 3),
            [Decimal('3.34'), Decimal('3.33'), Decimal('3.33')])

    def test_large_idr_amount(self):
        shares = split_equal(Decimal('1000000000000.00'), 7)
        self.assertEqual(sum(shares), Decimal('1000000000000.00'))

    def test_shares_always_sum_to_amount(self):
        amounts = ['0.01', '0.02', '0.99', '1.00', '9.99', '10.01', '100.00', '123456.78']
        for amount in amounts:
            for n in range(1, 13):
                with self.subTest(amount=amount, n=n):
                    shares = split_equal(Decimal(amount), n)
                    self.assertEqual(len(shares), n)
                    self.assertEqual(sum(shares), Decimal(amount))
                    self.assertGreaterEqual(min(shares), 0)
                    # nobody pays more than one cent above anybody else
                    self.assertLessEqual(max(shares) - min(shares), Decimal('0.01'))

    def test_more_than_two_decimal_places_rejected(self):
        with self.assertRaisesMessage(ValueError, "two decimal places"):
            split_equal(Decimal('10.005'), 3)

    def test_zero_and_negative_amount_rejected(self):
        for amount in ['0', '-10.00']:
            with self.subTest(amount=amount), self.assertRaisesMessage(ValueError, "positive"):
                split_equal(Decimal(amount), 3)

    def test_nan_and_infinity_rejected(self):
        for amount in ['NaN', 'Infinity', '-Infinity']:
            with self.subTest(amount=amount), self.assertRaisesMessage(ValueError, "positive"):
                split_equal(Decimal(amount), 3)

    def test_fewer_than_one_person_rejected(self):
        for n in [0, -1]:
            with self.subTest(n=n), self.assertRaisesMessage(ValueError, "at least 1"):
                split_equal(Decimal('10.00'), n)
